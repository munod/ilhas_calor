"""Sondagem TEMP do Galeão (estação sinótica WMO 83746) via REDEMET.

Decodifica as partes TTAA/TTBB do código TEMP (WMO FM 35) para obter:
- perfil vertical de temperatura/ponto de orvalho (superfície a 700 hPa);
- gradiente térmico Γ na camada superfície–850 hPa (regressão linear T × z);
- detecção de inversão térmica nos primeiros 600 m acima da estação.

É usado como diagnóstico no manifesto e, opcionalmente, no modo experimental
`--lapse-mode sounding`. A API exige REDEMET_API_KEY; o cache tem TTL próprio
(6 h por padrão), pois as sondagens são lançadas apenas às 00Z e 12Z.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import orjson

from ..config import SOUNDING_STATION, SOUNDING_STATION_NAME, Settings
from ..timeutil import LOCAL_TZ
from .http import make_client

logger = logging.getLogger(__name__)

REDEMET_TEMP_URL = "https://api-redemet.decea.mil.br/mensagens/temp"
REDEMET_DOC_URL = "https://ajuda.decea.mil.br/artigos/api-redemet-mensagem-temp"

# Níveis obrigatórios de TTAA (prefixo de 2 dígitos → pressão em hPa).
_MANDATORY_LEVELS: dict[str, float] = {
    "00": 1000.0,
    "92": 925.0,
    "85": 850.0,
    "70": 700.0,
    "50": 500.0,
    "40": 400.0,
    "30": 300.0,
    "25": 250.0,
    "20": 200.0,
    "15": 150.0,
    "10": 100.0,
}
_TERMINATORS = {"21212", "31313", "41414", "51515", "61616", "62626", "77999"}
_GROUP_RE = re.compile(r"^[0-9/]{5}$")


@dataclass
class SoundingResult:
    sounding: dict | None = None
    status: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _decode_temperature(group: str) -> float | None:
    """TTTa: temperatura em décimos; Ta ímpar indica valor negativo."""
    if len(group) < 3 or not group[:3].isdigit():
        return None
    raw = int(group[:3])
    value = raw / 10.0
    return -value if raw % 2 == 1 else value


def _decode_dewpoint(temperature_c: float | None, group: str) -> float | None:
    """DD: depressão do ponto de orvalho (≤50 em décimos; >50 em graus inteiros + 50)."""
    if temperature_c is None or len(group) < 5 or not group[3:5].isdigit():
        return None
    dd = int(group[3:5])
    depression = dd / 10.0 if dd <= 50 else float(dd - 50)
    return round(temperature_c - depression, 1)


def _decode_temp_group(group: str) -> tuple[float | None, float | None]:
    if not _GROUP_RE.match(group):
        return None, None
    temperature = _decode_temperature(group)
    return temperature, _decode_dewpoint(temperature, group)


def _height_from_group(pressure_hpa: float, hhh: str) -> float | None:
    """Converte o grupo de altura geopotencial (hhh) em metros (tabela WXP/WMO)."""
    if len(hhh) != 3 or not hhh.isdigit():
        return None
    value = int(hhh)
    if pressure_hpa == 1000:
        return float(value if value < 500 else 500 - value)
    if pressure_hpa == 925:
        return float(value)
    if pressure_hpa == 850:
        return float(value + 1000)
    if pressure_hpa == 700:
        return float(value + 3000 if value < 500 else value + 2000)
    if pressure_hpa in (500, 400):
        return float(value * 10)
    if pressure_hpa in (300, 250):
        return float(value * 10 + 10000 if value < 500 else value * 10)
    if pressure_hpa in (200, 150, 100):
        return float(value * 10 + 10000)
    return None


def _parse_ttaa(message: str, station_elevation_m: float) -> tuple[list[dict], dict | None]:
    """Retorna níveis obrigatórios e dados de superfície de uma mensagem TTAA."""
    tokens = [token for token in message.replace("=", " ").split() if token]
    if len(tokens) < 5 or tokens[0] != "TTAA":
        return [], None
    groups = [token for token in tokens[3:] if _GROUP_RE.match(token)]
    if not groups:
        return [], None
    levels: list[dict] = []
    surface: dict | None = None
    index = 0
    # Superfície: 99PPP, TTTaDD, dddff
    if groups[0].startswith("99") and len(groups[0]) == 5 and groups[0][2:].isdigit():
        ppp = int(groups[0][2:])
        surface_pressure = float(ppp + 1000 if ppp < 100 else ppp)
        if index + 1 < len(groups):
            temperature, dewpoint = _decode_temp_group(groups[index + 1])
            if temperature is not None:
                surface = {
                    "pressure_hpa": surface_pressure,
                    "height_m": float(station_elevation_m),
                    "temperature_c": temperature,
                    "dewpoint_c": dewpoint,
                    "kind": "surface",
                }
                levels.append(surface)
        index += 3  # 99PPP + TTTaDD + dddff
    while index + 1 < len(groups):
        level_group = groups[index]
        if level_group in _TERMINATORS or not level_group.isdigit():
            break
        prefix = level_group[:2]
        if prefix not in _MANDATORY_LEVELS:
            break
        pressure = _MANDATORY_LEVELS[prefix]
        height = _height_from_group(pressure, level_group[2:5])
        temperature, dewpoint = _decode_temp_group(groups[index + 1])
        if height is not None and temperature is not None:
            levels.append(
                {
                    "pressure_hpa": pressure,
                    "height_m": height,
                    "temperature_c": temperature,
                    "dewpoint_c": dewpoint,
                    "kind": "mandatory",
                }
            )
        index += 3  # nível + TTTaDD + dddff
    return levels, surface


def _parse_ttbb(message: str) -> list[dict]:
    """Níveis significativos (nnPPP TTTaDD) de uma mensagem TTBB, antes de 21212."""
    tokens = [token for token in message.replace("=", " ").split() if token]
    if len(tokens) < 4 or tokens[0] != "TTBB":
        return []
    groups = [token for token in tokens[3:] if _GROUP_RE.match(token)]
    levels: list[dict] = []
    index = 0
    while index + 1 < len(groups):
        level_group = groups[index]
        if level_group == "21212" or level_group in _TERMINATORS:
            break
        if not level_group.isdigit() or len(level_group) != 5:
            break
        ppp = int(level_group[2:])
        pressure = float(ppp + 1000 if ppp < 100 else ppp)
        temperature, dewpoint = _decode_temp_group(groups[index + 1])
        if temperature is not None:
            levels.append(
                {
                    "pressure_hpa": pressure,
                    "height_m": None,
                    "temperature_c": temperature,
                    "dewpoint_c": dewpoint,
                    "kind": "significant",
                }
            )
        index += 2
    return levels


def _interpolate_heights(significant: list[dict], anchors: list[dict]) -> list[dict]:
    """Atribui altura aos níveis significativos por interpolação em ln(pressão)."""
    valid_anchors = sorted(
        (level for level in anchors if level.get("height_m") is not None),
        key=lambda level: -float(level["pressure_hpa"]),
    )
    if len(valid_anchors) < 2:
        return []
    result: list[dict] = []
    for level in significant:
        pressure = float(level["pressure_hpa"])
        lower = upper = None
        for index in range(len(valid_anchors) - 1):
            high = valid_anchors[index]
            low = valid_anchors[index + 1]
            if float(low["pressure_hpa"]) <= pressure <= float(high["pressure_hpa"]):
                upper, lower = high, low
                break
        if upper is None or lower is None:
            # Fora da faixa dos níveis obrigatórios (ex.: acima de 700 hPa): ignora.
            continue
        p_hi, p_lo = float(upper["pressure_hpa"]), float(lower["pressure_hpa"])
        h_hi, h_lo = float(upper["height_m"]), float(lower["height_m"])
        if abs(p_hi - p_lo) < 1e-6 or p_hi <= 0 or p_lo <= 0 or pressure <= 0:
            continue
        fraction = (math.log(pressure) - math.log(p_lo)) / (math.log(p_hi) - math.log(p_lo))
        height = h_lo + (h_hi - h_lo) * fraction
        result.append({**level, "height_m": height})
    return result


def decode_temp_message(
    parts: dict[str, str],
    valid_at: datetime,
    *,
    station_elevation_m: float = 9.0,
) -> dict | None:
    """Decodifica as partes TTAA/TTBB de uma sondagem em um resumo utilizável."""
    ttaa = parts.get("A")
    if not ttaa:
        return None
    mandatory, surface = _parse_ttaa(ttaa, station_elevation_m)
    if not mandatory:
        return None
    ttbb = parts.get("B")
    significant_raw = _parse_ttbb(ttbb) if ttbb else []
    anchors = sorted(mandatory, key=lambda level: -float(level["pressure_hpa"]))
    significant = _interpolate_heights(significant_raw, anchors)

    # Perfil e cálculos restritos de superfície a 700 hPa.
    surface_pressure = float(surface["pressure_hpa"]) if surface else max(float(level["pressure_hpa"]) for level in mandatory)
    combined = [*mandatory, *significant]
    levels: list[dict] = []
    for level in sorted(combined, key=lambda item: (float(item["height_m"]), -float(item["pressure_hpa"]))):
        pressure = float(level["pressure_hpa"])
        if pressure < 700.0 - 0.5 or pressure > surface_pressure + 2.0:
            continue
        height = float(level["height_m"])
        if levels and abs(height - levels[-1]["height_m"]) < 5.0:
            continue
        levels.append(level)

    if surface is None or not levels:
        return None

    # Gradiente superfície–850 hPa por regressão linear T × altura.
    lower_layers = [level for level in levels if float(level["pressure_hpa"]) >= 850.0 - 0.5]
    lapse: float | None = None
    lapse_r2: float | None = None
    if len(lower_layers) >= 2:
        heights = [float(level["height_m"]) for level in lower_layers]
        temps = [float(level["temperature_c"]) for level in lower_layers]
        if max(heights) - min(heights) >= 150.0:
            n = len(heights)
            mean_z = sum(heights) / n
            mean_t = sum(temps) / n
            cov = sum((z - mean_z) * (t - mean_t) for z, t in zip(heights, temps, strict=True))
            var_z = sum((z - mean_z) ** 2 for z in heights)
            var_t = sum((t - mean_t) ** 2 for t in temps)
            if var_z > 0:
                slope = cov / var_z
                lapse = -slope * 1000.0
                if var_t > 0:
                    r = cov / math.sqrt(var_z * var_t)
                    lapse_r2 = r * r

    # Inversão nos primeiros 600 m acima da estação.
    surface_temp = float(surface["temperature_c"])
    inversion = False
    inversion_depth_m: float | None = None
    inversion_strength_c: float | None = None
    near_surface = [
        level
        for level in levels
        if 0.0 <= float(level["height_m"]) - station_elevation_m <= 600.0
    ]
    if near_surface:
        warmest = max(near_surface, key=lambda level: float(level["temperature_c"]))
        delta = float(warmest["temperature_c"]) - surface_temp
        depth = float(warmest["height_m"]) - station_elevation_m
        if delta > 0.2 and depth > 30.0:
            inversion = True
            inversion_depth_m = round(depth, 0)
            inversion_strength_c = round(delta, 1)

    profile = [
        {
            "pressure_hpa": round(float(level["pressure_hpa"]), 1),
            "height_m": round(float(level["height_m"]), 1),
            "height_agl_m": round(float(level["height_m"]) - station_elevation_m, 1),
            "temperature_c": round(float(level["temperature_c"]), 1),
            "dewpoint_c": None if level.get("dewpoint_c") is None else round(float(level["dewpoint_c"]), 1),
            "kind": level.get("kind", "mandatory"),
        }
        for level in levels
    ]
    top_level = levels[-1]
    return {
        "valid_at": _iso_z(valid_at),
        "station_elevation_m": station_elevation_m,
        "surface_pressure_hpa": round(float(surface["pressure_hpa"]), 1),
        "surface_temperature_c": round(surface_temp, 1),
        "lapse_c_per_km": None if lapse is None else round(lapse, 2),
        "lapse_layer": "superfície–850 hPa (regressão T × z)",
        "lapse_r2": None if lapse_r2 is None else round(lapse_r2, 3),
        "inversion": inversion,
        "inversion_depth_m": inversion_depth_m,
        "inversion_strength_c": inversion_strength_c,
        "profile_top_pressure_hpa": round(float(top_level["pressure_hpa"]), 1),
        "profile_top_height_m": round(float(top_level["height_m"]), 1),
        "levels": profile,
    }


def _load_station(reference_dir: Path) -> dict:
    path = reference_dir / "redemet_sounding.json"
    defaults = {
        "station": SOUNDING_STATION,
        "icao": "SBGL",
        "name": SOUNDING_STATION_NAME,
        "latitude": -22.8089,
        "longitude": -43.2436,
        "elevation_m": 9.0,
    }
    if path.exists():
        try:
            defaults.update(orjson.loads(path.read_bytes()))
        except orjson.JSONDecodeError:
            pass
    return defaults


def _cache_is_fresh(path: Path, ttl_minutes: int, now: datetime, force_refresh: bool) -> bool:
    if force_refresh or not path.exists():
        return False
    age_seconds = now.timestamp() - path.stat().st_mtime
    return 0 <= age_seconds < ttl_minutes * 60


def _select_sounding(
    payload: object,
    now: datetime,
    station_elevation_m: float,
) -> tuple[dict | None, str | None]:
    if not isinstance(payload, dict):
        return None, None
    data = payload.get("data")
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None, None
    by_time: dict[datetime, dict[str, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        validity = str(row.get("validade_inicial") or "").strip()
        part = str(row.get("id_parte") or "").strip().upper()
        message = str(row.get("mens") or "")
        if not validity or part not in {"A", "B", "C", "D"} or not message:
            continue
        try:
            valid_at = datetime.strptime(validity[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        except ValueError:
            continue
        by_time.setdefault(valid_at, {})[part] = message
    # Sondagens 00Z/12Z levam alguns minutos para chegar completas.
    eligible = [valid_at for valid_at in by_time if valid_at <= now - timedelta(minutes=15)]
    for valid_at in sorted(eligible, reverse=True):
        decoded = decode_temp_message(by_time[valid_at], valid_at, station_elevation_m=station_elevation_m)
        if decoded is not None:
            return decoded, _iso_z(valid_at)
    return None, None


def fetch_sounding(
    settings: Settings,
    *,
    offline: bool = False,
    force_refresh: bool = False,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> SoundingResult:
    now = now or datetime.now(tz=UTC)
    station = _load_station(settings.reference_dir)
    station_number = str(station["station"])
    station_elevation_m = float(station.get("elevation_m", 9.0))
    raw_path = settings.raw_dir / "redemet" / "temp" / "latest.json"
    key = settings.redemet_api_key.strip()
    errors: list[str] = []
    payload: object | None = None
    used_cache = offline

    base_status = {
        "id": "redemet_temp",
        "name": "REDEMET — Sondagem TEMP (Galeão 83746)",
    }
    if not key and not offline:
        return SoundingResult(
            status={
                **base_status,
                "ok": True,
                "mode": "sem_chave",
                "message": "REDEMET_API_KEY não configurado; sondagem TEMP indisponível.",
                "errors": [],
            }
        )

    if not offline and _cache_is_fresh(raw_path, settings.sounding_cache_minutes, now, force_refresh):
        if raw_path.exists():
            try:
                payload = orjson.loads(raw_path.read_bytes())
                used_cache = True
            except orjson.JSONDecodeError:
                payload = None
    elif not offline and key:
        own_client = client is None
        http = client or make_client(settings)
        today_utc = now.astimezone(UTC).date()
        yesterday_utc = today_utc - timedelta(days=1)
        try:
            response = http.get(
                REDEMET_TEMP_URL,
                params={
                    "api_key": key,
                    "estacao": station_number,
                    "data_ini": yesterday_utc.strftime("%Y%m%d") + "00",
                    "data_fim": today_utc.strftime("%Y%m%d") + "23",
                    "page_tam": 50,
                },
            )
            if response.status_code != 200:
                errors.append(f"REDEMET TEMP: HTTP {response.status_code}")
            else:
                try:
                    candidate = response.json()
                except ValueError:
                    errors.append("REDEMET TEMP: resposta não-JSON")
                else:
                    rows = ((candidate.get("data") or {}).get("data") if isinstance(candidate, dict) else None)
                    if isinstance(candidate, dict) and candidate.get("status") is True and isinstance(rows, list):
                        payload = candidate
                        raw_path.parent.mkdir(parents=True, exist_ok=True)
                        raw_path.write_bytes(orjson.dumps(candidate))
                    else:
                        errors.append("REDEMET TEMP: resposta sem dados de sondagem")
        except httpx.HTTPError as exc:
            errors.append(f"REDEMET TEMP: falha de rede ({type(exc).__name__})")
        finally:
            if own_client:
                http.close()

    if payload is None and raw_path.exists():
        try:
            stale = orjson.loads(raw_path.read_bytes())
            payload = stale
            used_cache = True
        except orjson.JSONDecodeError:
            payload = None

    if payload is None:
        return SoundingResult(
            status={
                **base_status,
                "ok": False,
                "mode": "indisponivel",
                "message": "Sem sondagem TEMP (chave ausente, inválida ou cache inexistente).",
                "errors": errors,
            },
            errors=errors,
        )

    decoded, valid_time_iso = _select_sounding(payload, now, station_elevation_m)
    if decoded is None:
        return SoundingResult(
            status={
                **base_status,
                "ok": False,
                "mode": "cache" if used_cache else "online",
                "message": "Nenhuma sondagem utilizável (≤ agora) no período retornado.",
                "errors": errors,
            },
            errors=errors,
        )

    decoded.update(
        {
            "station": station_number,
            "icao": station.get("icao", "SBGL"),
            "station_name": station.get("name", SOUNDING_STATION_NAME),
            "latitude": station.get("latitude"),
            "longitude": station.get("longitude"),
            "provider": "REDEMET",
            "source_url": REDEMET_DOC_URL,
        }
    )
    status = {
        **base_status,
        "ok": True,
        "mode": "cache" if used_cache else "online",
        "message": None,
        "errors": errors,
        "sounding_time": valid_time_iso,
        "sounding_time_local": datetime.fromisoformat(valid_time_iso.replace("Z", "+00:00")).astimezone(LOCAL_TZ).isoformat(timespec="seconds"),
        "inversion": decoded["inversion"],
        "lapse_c_per_km": decoded["lapse_c_per_km"],
    }
    return SoundingResult(sounding=decoded, status=status, errors=errors)
