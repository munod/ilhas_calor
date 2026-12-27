"""METAR/SPECI e boletins de aeródromo via REDEMET (oficial) ou NOAA Aviation Weather.

Prioridade:
1. REDEMET, quando REDEMET_API_KEY está definido (API oficial exige chave);
2. Aviation Weather Center da NOAA como fallback público sem chave para METAR/SPECI.

Além do METAR (temperatura, ponto de orvalho, pressão, vento, visibilidade e tempo
significativo), a API oficial REDEMET oferece `/aerodromos/status/localidades/{ICAOS}`,
que retorna, em uma única chamada, o METAR, o TAF vigente (com TX/TN) e avisos de
aeródromo de cada localidade. TAF e avisos só existem quando a REDEMET responde.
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

from ..config import Settings
from ..models import Observation
from ..timeutil import LOCAL_TZ
from .http import make_client
from .stations import load_metar_registry

logger = logging.getLogger(__name__)

REDEMET_METAR_URL = "https://api-redemet.decea.mil.br/mensagens/metar/{icaos}"
REDEMET_STATUS_URL = "https://api-redemet.decea.mil.br/aerodromos/status/localidades/{icaos}"
NOAA_METAR_URL = "https://aviationweather.gov/api/data/metar"
REDEMET_PROVIDER = "REDEMET"
NOAA_PROVIDER = "Aviation Weather Center (NOAA)"

_METAR_TIME_RE = re.compile(r"\b([A-Z]{4})\s+(\d{2})(\d{2})(\d{2})Z\b")
_TEMP_RE = re.compile(r"(?:^|\s)(M?\d{2})/(M?\d{2})(?=\s|$)")
_WIND_RE = re.compile(r"\b(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?KT\b")
_QNH_RE = re.compile(r"\bQ(\d{3,4})\b")
_VIS_RE = re.compile(r"^(?:CAVOK|P?(\d{4}))$")
_CLOUD_RE = re.compile(r"^(?:FEW|SCT|BKN|OVC|VV|SKC|CLR|NSC|NCD)\d{0,3}(?:CB|TCU)?$|^VV///$")
_WX_TOKEN_RE = re.compile(
    r"^(?:\+|-|VC)?(?:MI|PR|BC|DR|BL|SH|TS|FZ|RE)*(?:DZ|RA|SN|SG|IC|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|PY|PO|SQ|FC|SS|DS|SH|TS)+$"
)
_TAF_HEADER_RE = re.compile(
    r"\bTAF\s+(?:(?:AMD|COR)\s+)?([A-Z]{4})\s+(\d{2})(\d{2})(\d{2})Z\s+(\d{2})(\d{2})/(\d{2})(\d{2})\b"
)
_TAF_TEMP_RE = re.compile(r"\b(TX|TN)(M?\d{2})/(\d{2})(\d{2})Z\b")


@dataclass(frozen=True)
class MetarReport:
    icao: str
    observed_at: datetime  # UTC
    temperature_c: float | None
    raw: str
    kind: str = "METAR"
    dewpoint_c: float | None = None
    pressure_hpa: float | None = None
    wind_dir_deg: int | None = None
    wind_speed_kt: float | None = None
    visibility_m: int | None = None
    weather: str | None = None


@dataclass(frozen=True)
class TafForecast:
    valid_from: datetime
    valid_to: datetime
    max_c: float | None = None
    max_at: datetime | None = None
    min_c: float | None = None
    min_at: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "valid_from": _iso_z(self.valid_from),
            "valid_to": _iso_z(self.valid_to),
            "max_c": self.max_c,
            "max_at": _iso_z(self.max_at) if self.max_at else None,
            "min_c": self.min_c,
            "min_at": _iso_z(self.min_at) if self.min_at else None,
        }


@dataclass(frozen=True)
class AerodromeBulletin:
    icao: str
    name: str
    latitude: float | None
    longitude: float | None
    category: str | None
    weather: str | None
    metar_raw: str | None
    taf_raw: str | None
    taf: TafForecast | None
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "icao": self.icao,
            "name": self.name,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "category": self.category,
            "weather": self.weather,
            "taf": self.taf.to_dict() if self.taf else None,
            "warnings": list(self.warnings),
        }


@dataclass
class MetarFetchResult:
    observations: list[Observation] = field(default_factory=list)
    statuses: list[dict] = field(default_factory=list)
    provider: str | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class BulletinFetchResult:
    aerodromes: dict[str, AerodromeBulletin] = field(default_factory=dict)
    status: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_signed_int(token: str) -> int | None:
    text = token.strip()
    if not text:
        return None
    if text.startswith("M"):
        text = "-" + text[1:]
    try:
        return int(text)
    except ValueError:
        return None


def _month_candidates(day: int, hour: int, minute: int, anchor_utc: datetime, offsets: tuple[int, ...]) -> list[datetime]:
    if not (1 <= day <= 31 and 0 <= minute <= 59) or hour < 0:
        return []
    anchor = anchor_utc.astimezone(UTC)
    # Horas 24 (meia-noite do dia seguinte) são comuns em validade e TX/TN de TAF.
    carry_day = 1 if hour >= 24 else 0
    normalized_hour = hour - 24 if carry_day else hour
    if normalized_hour > 23:
        return []
    candidates: list[datetime] = []
    for month_offset in offsets:
        month_index = anchor.year * 12 + (anchor.month - 1) + month_offset
        year, month = divmod(month_index, 12)
        month += 1
        try:
            candidate = datetime(year, month, day, normalized_hour, minute, tzinfo=UTC)
        except ValueError:
            continue
        candidates.append(candidate + timedelta(days=carry_day))
    return candidates


def _resolve_utc(day: int, hour: int, minute: int, anchor_utc: datetime) -> datetime | None:
    candidates = _month_candidates(day, hour, minute, anchor_utc, (-1, 0, 1))
    if not candidates:
        return None
    anchor = anchor_utc.astimezone(UTC)
    return min(candidates, key=lambda item: abs((item - anchor).total_seconds()))


def _resolve_in_window(
    day: int,
    hour: int,
    minute: int,
    anchor_utc: datetime,
    start: datetime,
    end: datetime,
) -> datetime | None:
    candidates = _month_candidates(day, hour, minute, anchor_utc, (-1, 0, 1, 2))
    inside = [candidate for candidate in candidates if start - timedelta(hours=2) <= candidate <= end + timedelta(hours=2)]
    if not inside:
        return None
    return min(inside, key=lambda item: abs((item - start).total_seconds()))


def relative_humidity_from_dewpoint(temperature_c: float, dewpoint_c: float) -> float | None:
    """Umidade relativa (%) pela fórmula de Magnus-Tetens, a partir de T e Td."""
    try:
        value = 100.0 * math.exp(
            (17.625 * dewpoint_c / (243.04 + dewpoint_c)) - (17.625 * temperature_c / (243.04 + temperature_c))
        )
    except (ValueError, OverflowError, ZeroDivisionError):
        return None
    return round(min(max(value, 0.0), 100.0), 1)


def parse_metar_raw(raw: str, anchor_utc: datetime) -> MetarReport | None:
    """Extrai estação, instante UTC, temperatura, umidade, pressão, vento e tempo do METAR."""
    text = " ".join((raw or "").replace("=", " ").split())
    if not text:
        return None
    kind = "SPECI" if re.search(r"\bSPECI\b", text) else "METAR"
    time_match = _METAR_TIME_RE.search(text)
    if time_match is None:
        return None
    icao = time_match.group(1)
    observed_at = _resolve_utc(int(time_match.group(2)), int(time_match.group(3)), int(time_match.group(4)), anchor_utc)
    if observed_at is None:
        return None
    tail = text[time_match.end() :]

    temperature = None
    dewpoint = None
    temp_match = _TEMP_RE.search(tail)
    if temp_match is not None:
        temp_value = _parse_signed_int(temp_match.group(1))
        dew_value = _parse_signed_int(temp_match.group(2))
        if temp_value is not None:
            temperature = float(temp_value)
        if dew_value is not None and (temperature is None or dew_value <= temperature):
            # Em METAR, Td é sempre <= T; valores acima de T são inválidos.
            dewpoint = float(dew_value)

    wind_dir: int | None = None
    wind_speed_kt: float | None = None
    wind_match = _WIND_RE.search(tail)
    if wind_match is not None:
        if wind_match.group(1) != "VRB":
            wind_dir = int(wind_match.group(1))
        wind_speed_kt = float(int(wind_match.group(2)))

    after_wind = tail[wind_match.end() :] if wind_match is not None else tail
    visibility_m: int | None = None
    for token in after_wind.split()[:4]:
        vis_match = _VIS_RE.match(token)
        if vis_match is not None:
            visibility_m = 10000 if token == "CAVOK" else int(vis_match.group(1))
            break
        if token.startswith("R") or token in {"AUTO", "COR", "NSC", "NCD"}:
            continue
        if _WX_TOKEN_RE.match(token) and visibility_m is None:
            # Condição de tempo antes da visibilidade não é comum em METAR brasileiro;
            # segue procurando um token de visibilidade explícito.
            continue
        break

    weather_tokens: list[str] = []
    head = tail[: temp_match.start()] if temp_match is not None else tail
    for token in head.split():
        if _WIND_RE.fullmatch(token) or _VIS_RE.match(token) or _CLOUD_RE.match(token):
            continue
        if token in {"AUTO", "COR", "NOSIG", "RMK", "NIL", "="} or token.startswith("R") and "/" in token:
            continue
        if _WX_TOKEN_RE.match(token):
            weather_tokens.append(token)

    pressure_match = _QNH_RE.search(tail)
    pressure_hpa = float(int(pressure_match.group(1))) if pressure_match is not None else None

    return MetarReport(
        icao=icao,
        observed_at=observed_at,
        temperature_c=temperature,
        raw=text,
        kind=kind,
        dewpoint_c=dewpoint,
        pressure_hpa=pressure_hpa,
        wind_dir_deg=wind_dir,
        wind_speed_kt=wind_speed_kt,
        visibility_m=visibility_m,
        weather=" ".join(weather_tokens) if weather_tokens else None,
    )


def parse_taf(raw: str, anchor_utc: datetime) -> TafForecast | None:
    """Interpreta validade e temperaturas máxima/mínima previstas (TX/TN) de um TAF."""
    text = " ".join((raw or "").replace("=", " ").split())
    header = _TAF_HEADER_RE.search(text)
    if header is None:
        return None
    issue_day, issue_hour, issue_minute = int(header.group(2)), int(header.group(3)), int(header.group(4))
    candidates = _month_candidates(issue_day, issue_hour, issue_minute, anchor_utc, (-1, 0, 1))
    if not candidates:
        return None
    issue = min(candidates, key=lambda item: abs((item - anchor_utc).total_seconds()))

    start_day, start_hour = int(header.group(5)), int(header.group(6))
    start_candidates = _month_candidates(start_day, start_hour, 0, issue, (-1, 0, 1))
    if not start_candidates:
        return None
    valid_from = min(start_candidates, key=lambda item: abs((item - issue).total_seconds()))

    end_day, end_hour = int(header.group(7)), int(header.group(8))
    end_candidates = _month_candidates(
        end_day, end_hour, 0, valid_from + timedelta(hours=12), (-1, 0, 1, 2)
    )
    valid_to_candidates = [candidate for candidate in end_candidates if valid_from < candidate <= valid_from + timedelta(hours=60)]
    if not valid_to_candidates:
        return None
    valid_to = min(valid_to_candidates)

    maxima: list[tuple[float, datetime]] = []
    minima: list[tuple[float, datetime]] = []
    for match in _TAF_TEMP_RE.finditer(text):
        value = _parse_signed_int(match.group(2))
        if value is None:
            continue
        moment = _resolve_in_window(
            int(match.group(3)), int(match.group(4)), 0, valid_from + timedelta(hours=12), valid_from, valid_to
        )
        if moment is None:
            continue
        (maxima if match.group(1) == "TX" else minima).append((float(value), moment))

    max_c = max_at = min_c = min_at = None
    if maxima:
        max_c, max_at = max(maxima, key=lambda item: (item[0], -item[1].timestamp()))
    if minima:
        min_c, min_at = min(minima, key=lambda item: (item[0], item[1].timestamp()))
    return TafForecast(valid_from=valid_from, valid_to=valid_to, max_c=max_c, max_at=max_at, min_c=min_c, min_at=min_at)


def split_status_text(text: str, icao: str) -> tuple[str | None, str | None, tuple[str, ...]]:
    """Separa METAR, TAF e avisos do texto agregado de `/aerodromos/status`."""
    raw_text = text or ""
    metar_match = re.search(rf"\b(?:METAR|SPECI)\s+{re.escape(icao)}\s+\d{{6}}Z.*?=", raw_text, re.S)
    taf_match = re.search(
        rf"\bTAF\s+(?:(?:AMD|COR)\s+)?{re.escape(icao)}\s+\d{{6}}Z\s+\d{{4}}/\d{{4}}.*?"
        rf"(?:=|(?=\n\s*\n)|(?=Não há aviso)|\Z)",
        raw_text,
        re.S,
    )
    spans = [match.span() for match in (metar_match, taf_match) if match is not None]

    def outside(index: int) -> bool:
        return not any(start <= index < end for start, end in spans)

    remaining_chars = [
        ch if outside(index) or ch == "\n" else ("\n" if ch == "\n" else " ")
        for index, ch in enumerate(raw_text)
    ]
    remaining = "".join(remaining_chars)
    warnings: list[str] = []
    for line in remaining.splitlines():
        cleaned = " ".join(line.split()).strip(" =")
        if not cleaned:
            continue
        if "não há aviso" in cleaned.lower() or cleaned.lower() in {"aviso", "avisos"}:
            continue
        warnings.append(cleaned)
    metar_raw = " ".join(metar_match.group(0).split()) if metar_match else None
    taf_raw = " ".join(taf_match.group(0).split()) if taf_match else None
    return metar_raw, taf_raw, tuple(warnings)


def parse_status_payload(payload: object, anchor_utc: datetime) -> dict[str, AerodromeBulletin]:
    """Interpreta a resposta de `/aerodromos/status/localidades/{ICAOS}`.

    Cada linha retornada é [ICAO, nome, lat, lon, cor, texto], onde o texto contém
    METAR + TAF + aviso(s) de aeródromo.
    """
    if not isinstance(payload, dict):
        return {}
    rows = payload.get("data")
    if not isinstance(rows, list):
        return {}
    bulletins: dict[str, AerodromeBulletin] = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        icao = str(row[0]).strip().upper()
        name = str(row[1]).strip()
        try:
            latitude = float(row[2])
            longitude = float(row[3])
        except (TypeError, ValueError):
            latitude = longitude = None
        category = str(row[4]).strip() if row[4] is not None else None
        text = str(row[5] or "")
        metar_raw, taf_raw, warnings = split_status_text(text, icao)
        taf = parse_taf(taf_raw, anchor_utc) if taf_raw else None
        weather = None
        if metar_raw:
            parsed_metar = parse_metar_raw(metar_raw, anchor_utc)
            weather = parsed_metar.weather if parsed_metar else None
        bulletins[icao] = AerodromeBulletin(
            icao=icao,
            name=name,
            latitude=latitude,
            longitude=longitude,
            category=category,
            weather=weather,
            metar_raw=metar_raw,
            taf_raw=taf_raw,
            taf=taf,
            warnings=warnings,
        )
    return bulletins


def parse_noaa_payload(payload: object, allowed_icaos: set[str]) -> list[MetarReport]:
    if not isinstance(payload, list):
        return []
    reports: list[MetarReport] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        icao = str(item.get("icaoId") or "").strip().upper()
        if icao not in allowed_icaos:
            continue
        raw = str(item.get("rawOb") or "")
        obs_time = item.get("obsTime")
        try:
            observed_at = datetime.fromtimestamp(int(obs_time), tz=UTC)
        except (TypeError, ValueError, OSError):
            parsed = parse_metar_raw(raw, datetime.now(tz=UTC))
            if parsed is None:
                continue
            observed_at = parsed.observed_at
        parsed = parse_metar_raw(raw, observed_at)
        temperature = item.get("temp")
        if not isinstance(temperature, (int, float)):
            temperature = parsed.temperature_c if parsed else None
        reports.append(
            MetarReport(
                icao=icao,
                observed_at=observed_at,
                temperature_c=None if temperature is None else float(temperature),
                raw=raw,
                kind=(parsed.kind if parsed else "SPECI" if str(item.get("metarType") or "").upper() == "SPECI" else "METAR"),
                dewpoint_c=parsed.dewpoint_c if parsed else None,
                pressure_hpa=parsed.pressure_hpa if parsed else None,
                wind_dir_deg=parsed.wind_dir_deg if parsed else None,
                wind_speed_kt=parsed.wind_speed_kt if parsed else None,
                visibility_m=parsed.visibility_m if parsed else None,
                weather=parsed.weather if parsed else None,
            )
        )
    reports.sort(key=lambda report: (report.icao, report.observed_at))
    return reports


def parse_redemet_payload(payload: object, allowed_icaos: set[str]) -> list[MetarReport]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    reports: list[MetarReport] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        icao = str(row.get("id_localidade") or "").strip().upper()
        if icao not in allowed_icaos:
            continue
        message = str(row.get("mens") or "")
        anchor = datetime.now(tz=UTC)
        validity = str(row.get("validade_inicial") or "").strip()
        if validity:
            try:
                anchor = datetime.strptime(validity[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
            except ValueError:
                pass
        parsed = parse_metar_raw(message, anchor)
        if parsed is None or parsed.icao != icao:
            continue
        reports.append(parsed)
    reports.sort(key=lambda report: (report.icao, report.observed_at))
    return reports


def _cache_is_fresh(path: Path, ttl_minutes: int, now: datetime, force_refresh: bool) -> bool:
    if force_refresh or not path.exists():
        return False
    age_seconds = now.timestamp() - path.stat().st_mtime
    return 0 <= age_seconds < ttl_minutes * 60


def _read_cache(path: Path) -> object | None:
    if not path.exists():
        return None
    try:
        return orjson.loads(path.read_bytes())
    except orjson.JSONDecodeError:
        return None


def _write_cache(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(orjson.dumps(payload))


def _redemet_window(now: datetime, hours: int) -> tuple[str, str]:
    end = now.astimezone(UTC)
    start = end - timedelta(hours=max(1, hours))
    return start.strftime("%Y%m%d%H"), (end + timedelta(hours=1)).strftime("%Y%m%d%H")


def _fetch_redemet(
    settings: Settings,
    now: datetime,
    *,
    offline: bool,
    force_refresh: bool,
    client: httpx.Client | None,
    registry_icaos: set[str],
) -> tuple[list[MetarReport], dict]:
    raw_path = settings.raw_dir / "metar" / "redemet" / "latest.json"
    errors: list[str] = []
    payload: object | None = None
    used_cache = offline
    key = settings.redemet_api_key.strip()

    if not key and not offline:
        return [], {
            "id": "redemet",
            "name": "REDEMET (METAR/SPECI)",
            "ok": True,
            "mode": "sem_chave",
            "stations_with_temperature": 0,
            "observations": 0,
            "message": "REDEMET_API_KEY não configurado; usando o fallback público de METAR quando disponível.",
            "errors": [],
        }

    if not offline and (key or raw_path.exists()):
        if _cache_is_fresh(raw_path, settings.cache_ttl_minutes, now, force_refresh):
            payload = _read_cache(raw_path)
            used_cache = True
        elif key:
            own_client = client is None
            http = client or make_client(settings)
            start, end = _redemet_window(now, settings.metar_hours)
            try:
                response = http.get(
                    REDEMET_METAR_URL.format(icaos=",".join(sorted(registry_icaos))),
                    params={"api_key": key, "data_ini": start, "data_fim": end, "page_tam": 200},
                )
                if response.status_code != 200:
                    errors.append(f"REDEMET: HTTP {response.status_code}")
                else:
                    try:
                        candidate = response.json()
                    except ValueError:
                        errors.append("REDEMET: resposta não-JSON")
                    else:
                        if isinstance(candidate, dict) and candidate.get("status") is True:
                            payload = candidate
                            _write_cache(raw_path, candidate)
                        else:
                            errors.append("REDEMET: resposta sem status de sucesso")
            except httpx.HTTPError as exc:
                # A URL contém a api_key; nunca registrar a mensagem original.
                errors.append(f"REDEMET: falha de rede ({type(exc).__name__})")
            finally:
                if own_client:
                    http.close()

    if payload is None and raw_path.exists():
        stale = _read_cache(raw_path)
        if stale is not None:
            payload = stale
            used_cache = True

    if payload is None:
        return [], {
            "id": "redemet",
            "name": "REDEMET (METAR/SPECI)",
            "ok": False,
            "mode": "indisponivel",
            "stations_with_temperature": 0,
            "observations": 0,
            "message": "Sem dados da REDEMET (chave ausente, inválida ou cache local inexistente).",
            "errors": errors,
        }

    reports = parse_redemet_payload(payload, registry_icaos)
    valid_temps = [report for report in reports if report.temperature_c is not None]
    status = {
        "id": "redemet",
        "name": "REDEMET (METAR/SPECI)",
        "ok": bool(valid_temps),
        "mode": "cache" if used_cache else "online",
        "stations_with_temperature": len({report.icao for report in valid_temps}),
        "observations": len(valid_temps),
        "message": None if valid_temps else "REDEMET respondeu sem METAR com temperatura.",
        "errors": errors,
    }
    return reports, status


def _fetch_noaa(
    settings: Settings,
    now: datetime,
    *,
    offline: bool,
    force_refresh: bool,
    client: httpx.Client | None,
    registry_icaos: set[str],
) -> tuple[list[MetarReport], dict]:
    raw_path = settings.raw_dir / "metar" / "noaa" / "latest.json"
    errors: list[str] = []
    payload: object | None = None
    used_cache = offline

    if not offline and _cache_is_fresh(raw_path, settings.cache_ttl_minutes, now, force_refresh):
        payload = _read_cache(raw_path)
        used_cache = True
    elif not offline and settings.metar_noaa_enabled:
        own_client = client is None
        http = client or make_client(settings)
        try:
            response = http.get(
                NOAA_METAR_URL,
                params={
                    "ids": ",".join(sorted(registry_icaos)),
                    "format": "json",
                    "hours": settings.metar_hours,
                },
            )
            if response.status_code != 200:
                errors.append(f"Aviation Weather Center: HTTP {response.status_code}")
            else:
                try:
                    candidate = response.json()
                except ValueError:
                    errors.append("Aviation Weather Center: resposta não-JSON")
                else:
                    if isinstance(candidate, list):
                        payload = candidate
                        _write_cache(raw_path, candidate)
                    else:
                        errors.append("Aviation Weather Center: formato inesperado")
        except httpx.HTTPError as exc:
            errors.append(f"Aviation Weather Center: falha de rede ({type(exc).__name__})")
        finally:
            if own_client:
                http.close()

    if payload is None and raw_path.exists():
        stale = _read_cache(raw_path)
        if stale is not None:
            payload = stale
            used_cache = True

    if payload is None:
        return [], {
            "id": "metar_noaa",
            "name": "Aviation Weather Center (NOAA) — METAR",
            "ok": not settings.metar_noaa_enabled or not errors,
            "mode": "desativado" if not settings.metar_noaa_enabled and not offline else "indisponivel",
            "stations_with_temperature": 0,
            "observations": 0,
            "message": "METAR/SPECI público indisponível (sem cache local).",
            "errors": errors,
        }

    reports = parse_noaa_payload(payload, registry_icaos)
    valid_temps = [report for report in reports if report.temperature_c is not None]
    status = {
        "id": "metar_noaa",
        "name": "Aviation Weather Center (NOAA) — METAR",
        "ok": True,
        "mode": "cache" if used_cache else "online",
        "stations_with_temperature": len({report.icao for report in valid_temps}),
        "observations": len(valid_temps),
        "message": None if valid_temps else "Fonte respondeu sem METAR com temperatura.",
        "errors": errors,
    }
    return reports, status


def _reports_to_observations(
    reports: list[MetarReport],
    provider: str,
    settings: Settings,
) -> list[Observation]:
    registry = load_metar_registry(settings.reference_dir)
    observations: list[Observation] = []
    for report in reports:
        if report.temperature_c is None:
            continue
        station = registry.get(report.icao)
        if station is None:
            continue
        humidity = None
        if report.dewpoint_c is not None:
            humidity = relative_humidity_from_dewpoint(report.temperature_c, report.dewpoint_c)
        wind_kmh = None if report.wind_speed_kt is None else round(report.wind_speed_kt * 1.852, 1)
        observations.append(
            Observation(
                station=station,
                observed_at=report.observed_at.astimezone(LOCAL_TZ),
                temperature_c=report.temperature_c,
                humidity_pct=humidity,
                humidity_estimated=humidity is not None,
                is_demo=False,
                provider=provider,
                dewpoint_c=report.dewpoint_c,
                pressure_hpa=report.pressure_hpa,
                wind_dir_deg=report.wind_dir_deg,
                wind_speed_kmh=wind_kmh,
                visibility_m=report.visibility_m,
                weather=report.weather,
            )
        )
    observations.sort(key=lambda obs: (obs.observed_at, obs.station.id))
    return observations


def fetch_metar_observations(
    settings: Settings,
    *,
    offline: bool = False,
    force_refresh: bool = False,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> MetarFetchResult:
    now = now or datetime.now(tz=UTC)
    registry = load_metar_registry(settings.reference_dir)
    registry_icaos = set(registry.keys())

    redemet_reports, redemet_status = _fetch_redemet(
        settings,
        now,
        offline=offline,
        force_refresh=force_refresh,
        client=client,
        registry_icaos=registry_icaos,
    )
    if redemet_reports:
        observations = _reports_to_observations(redemet_reports, REDEMET_PROVIDER, settings)
        if observations:
            redemet_status["message"] = None
            noaa_status = {
                "id": "metar_noaa",
                "name": "Aviation Weather Center (NOAA) — METAR",
                "ok": True,
                "mode": "nao_usado",
                "stations_with_temperature": 0,
                "observations": 0,
                "message": "REDEMET foi usado como fonte de METAR nesta geração.",
                "errors": [],
            }
            statuses = [redemet_status, noaa_status]
            return MetarFetchResult(
                observations=observations,
                statuses=statuses,
                provider=REDEMET_PROVIDER,
                errors=list(redemet_status.get("errors", [])),
            )

    noaa_reports, noaa_status = _fetch_noaa(
        settings,
        now,
        offline=offline,
        force_refresh=force_refresh,
        client=client,
        registry_icaos=registry_icaos,
    )
    if noaa_reports:
        observations = _reports_to_observations(noaa_reports, NOAA_PROVIDER, settings)
        if observations:
            noaa_status["message"] = None
            statuses = [redemet_status, noaa_status]
            return MetarFetchResult(
                observations=observations,
                statuses=statuses,
                provider=NOAA_PROVIDER,
                errors=list(redemet_status.get("errors", [])) + list(noaa_status.get("errors", [])),
            )

    return MetarFetchResult(
        observations=[],
        statuses=[redemet_status, noaa_status],
        provider=None,
        errors=list(redemet_status.get("errors", [])) + list(noaa_status.get("errors", [])),
    )


def fetch_aerodrome_bulletins(
    settings: Settings,
    *,
    offline: bool = False,
    force_refresh: bool = False,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> BulletinFetchResult:
    """Busca TAF/avisos/categoria via `/aerodromos/status/localidades/{ICAOS}` (REDEMET).

    Requer REDEMET_API_KEY; sem chave (ou em falha sem cache) retorna status sem dados.
    O cache bruto fica em data/raw/redemet/status/latest.json com o TTL de METAR.
    """
    now = now or datetime.now(tz=UTC)
    registry_icaos = set(load_metar_registry(settings.reference_dir).keys())
    raw_path = settings.raw_dir / "redemet" / "status" / "latest.json"
    key = settings.redemet_api_key.strip()
    errors: list[str] = []
    payload: object | None = None
    used_cache = offline

    base_status = {
        "id": "redemet_taf",
        "name": "REDEMET — Aeródromos Status / TAF",
    }

    if not key and not offline:
        return BulletinFetchResult(
            status={
                **base_status,
                "ok": True,
                "mode": "sem_chave",
                "message": "REDEMET_API_KEY não configurado; TAF e avisos de aeródromo indisponíveis.",
                "errors": [],
            }
        )

    if not offline and _cache_is_fresh(raw_path, settings.cache_ttl_minutes, now, force_refresh):
        payload = _read_cache(raw_path)
        used_cache = True
    elif not offline and key:
        own_client = client is None
        http = client or make_client(settings)
        try:
            response = http.get(
                REDEMET_STATUS_URL.format(icaos=",".join(sorted(registry_icaos))),
                params={"api_key": key},
            )
            if response.status_code != 200:
                errors.append(f"REDEMET status: HTTP {response.status_code}")
            else:
                try:
                    candidate = response.json()
                except ValueError:
                    errors.append("REDEMET status: resposta não-JSON")
                else:
                    if isinstance(candidate, dict) and candidate.get("status") is True:
                        payload = candidate
                        _write_cache(raw_path, candidate)
                    else:
                        errors.append("REDEMET status: resposta sem status de sucesso")
        except httpx.HTTPError as exc:
            # URL contém api_key; nunca registrar a mensagem original.
            errors.append(f"REDEMET status: falha de rede ({type(exc).__name__})")
        finally:
            if own_client:
                http.close()

    if payload is None and raw_path.exists():
        stale = _read_cache(raw_path)
        if stale is not None:
            payload = stale
            used_cache = True

    if payload is None:
        status = {
            **base_status,
            "ok": False,
            "mode": "indisponivel",
            "message": "Sem TAF/avisos da REDEMET (chave ausente, inválida ou cache inexistente).",
            "errors": errors,
        }
        return BulletinFetchResult(status=status, errors=errors)

    parsed = parse_status_payload(payload, now)
    aerodromes = {icao: bulletin for icao, bulletin in parsed.items() if icao in registry_icaos}
    status = {
        **base_status,
        "ok": bool(aerodromes),
        "mode": "cache" if used_cache else "online",
        "message": None if aerodromes else "REDEMET respondeu sem boletins para os aeródromos do Rio.",
        "errors": errors,
    }
    return BulletinFetchResult(aerodromes=aerodromes, status=status, errors=errors)
