"""METAR/SPECI dos aeródromos do Rio via REDEMET (oficial) ou NOAA Aviation Weather.

Prioridade:
1. REDEMET, quando REDEMET_API_KEY está definido (API oficial exige chave);
2. Aviation Weather Center da NOAA como fallback público sem chave.

As mensagens METAR têm temperatura em graus Celsius inteiros e horário UTC no
próprio corpo (`DDHHMMZ`). O cache bruto respeita o TTL configurado.
"""

from __future__ import annotations

import logging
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
NOAA_METAR_URL = "https://aviationweather.gov/api/data/metar"
REDEMET_PROVIDER = "REDEMET"
NOAA_PROVIDER = "Aviation Weather Center (NOAA)"

_METAR_TIME_RE = re.compile(r"\b([A-Z]{4})\s+(\d{2})(\d{2})(\d{2})Z\b")
_TEMP_RE = re.compile(r"(?:^|\s)(M?\d{2})/(M?\d{2})(?=\s|$)")


@dataclass(frozen=True)
class MetarReport:
    icao: str
    observed_at: datetime  # UTC
    temperature_c: float | None
    raw: str
    kind: str = "METAR"


@dataclass
class MetarFetchResult:
    observations: list[Observation] = field(default_factory=list)
    statuses: list[dict] = field(default_factory=list)
    provider: str | None = None
    errors: list[str] = field(default_factory=list)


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


def _resolve_utc(day: int, hour: int, minute: int, anchor_utc: datetime) -> datetime | None:
    if not (1 <= day <= 31 and 0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    candidates: list[datetime] = []
    anchor = anchor_utc.astimezone(UTC)
    for month_offset in (-1, 0, 1):
        month_index = anchor.year * 12 + (anchor.month - 1) + month_offset
        year, month = divmod(month_index, 12)
        month += 1
        try:
            candidates.append(datetime(year, month, day, hour, minute, tzinfo=UTC))
        except ValueError:
            continue
    if not candidates:
        return None
    return min(candidates, key=lambda item: abs((item - anchor).total_seconds()))


def parse_metar_raw(raw: str, anchor_utc: datetime) -> MetarReport | None:
    """Extrai estação, instante UTC e temperatura de uma mensagem METAR/SPECI."""
    text = " ".join((raw or "").replace("=", " ").split())
    if not text:
        return None
    kind = "SPECI" if re.search(r"\bSPECI\b", text) else "METAR"
    time_match = _METAR_TIME_RE.search(text)
    if time_match is None:
        return None
    icao, day, hour, minute = time_match.group(1), int(time_match.group(2)), int(time_match.group(3)), int(time_match.group(4))
    observed_at = _resolve_utc(day, hour, minute, anchor_utc)
    if observed_at is None:
        return None
    tail = text[time_match.end() :]
    temp_match = _TEMP_RE.search(tail)
    temperature = None
    if temp_match is not None:
        temp_value = _parse_signed_int(temp_match.group(1))
        if temp_value is not None:
            temperature = float(temp_value)
    return MetarReport(icao=icao, observed_at=observed_at, temperature_c=temperature, raw=text, kind=kind)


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
        temperature = item.get("temp")
        if not isinstance(temperature, (int, float)):
            parsed = parse_metar_raw(raw, observed_at)
            temperature = parsed.temperature_c if parsed else None
        kind = "SPECI" if str(item.get("metarType") or "").upper() == "SPECI" else "METAR"
        reports.append(
            MetarReport(
                icao=icao,
                observed_at=observed_at,
                temperature_c=None if temperature is None else float(temperature),
                raw=raw,
                kind=kind,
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
        observations.append(
            Observation(
                station=station,
                observed_at=report.observed_at.astimezone(LOCAL_TZ),
                temperature_c=report.temperature_c,
                humidity_pct=None,
                provider=provider,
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
