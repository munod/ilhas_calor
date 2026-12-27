"""Coleta de temperatura do Sistema Alerta Rio.

A tabela pública de 15 minutos fica em websempre.rio.rj.gov.br/dados/meteorologicos/{id}/
e não exige autenticação. As coordenadas oficiais vêm do FeatureServer da prefeitura
e estão versionadas em data/reference/alerta_estacoes.json.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from ..config import Settings
from ..models import Observation
from ..timeutil import LOCAL_TZ, floor_hour
from .http import make_client, response_text
from .stations import load_alerta_registry

logger = logging.getLogger(__name__)

ALERTA_BASE_URL = "https://websempre.rio.rj.gov.br"
ALERTA_STATION_PAGE = ALERTA_BASE_URL + "/dados/meteorologicos/{station_id}/"
MET_STATION_IDS: tuple[int, ...] = (1, 11, 16, 19, 20, 22, 28, 32)

_DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
_TIME_RE = re.compile(r"^\d{2}:\d{2}(:\d{2})?$")


@dataclass(frozen=True)
class AlertaReading:
    local_time: datetime
    temperature_c: float | None
    humidity_pct: float | None


@dataclass
class AlertaFetchResult:
    observations: list[Observation] = field(default_factory=list)
    status: dict = field(default_factory=dict)


def parse_decimal(value: str) -> float | None:
    text = (value or "").strip().replace("\xa0", " ")
    if text in {"", "-", "ND", "N/D", "NaN", "null", "None"}:
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def parse_station_page(html: str) -> list[AlertaReading]:
    """Extrai as linhas de uma página de relatório meteorológico do Alerta Rio."""
    soup = BeautifulSoup(html, "html.parser")
    readings: list[AlertaReading] = []
    seen: set[datetime] = set()
    for row in soup.find_all("tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
        if len(cells) < 7:
            continue
        day_text, time_text = cells[0], cells[1]
        if not (_DATE_RE.match(day_text) and _TIME_RE.match(time_text)):
            continue
        time_format = "%d/%m/%Y %H:%M:%S" if time_text.count(":") == 2 else "%d/%m/%Y %H:%M"
        try:
            local_time = datetime.strptime(f"{day_text} {time_text}", time_format).replace(tzinfo=LOCAL_TZ)
        except ValueError:
            continue
        if local_time in seen:
            continue
        seen.add(local_time)
        readings.append(
            AlertaReading(
                local_time=local_time,
                temperature_c=parse_decimal(cells[4]),
                humidity_pct=parse_decimal(cells[6]),
            )
        )
    readings.sort(key=lambda item: item.local_time)
    return readings


def _latest_cache_dir(raw_root: Path) -> Path | None:
    if not raw_root.exists():
        return None
    day_dirs = sorted((p for p in raw_root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    for day_dir in day_dirs:
        if any(day_dir.glob("*.html")):
            return day_dir
    return None


def _load_cached_pages(raw_root: Path, day_dir: Path | None, station_ids: tuple[int, ...]) -> dict[int, str]:
    pages: dict[int, str] = {}
    if day_dir is None:
        return pages
    for station_id in station_ids:
        candidate = day_dir / f"{station_id}.html"
        if candidate.exists():
            pages[station_id] = candidate.read_text(encoding="utf-8", errors="replace")
    return pages


def fetch_alerta_observations(
    settings: Settings,
    *,
    offline: bool = False,
    client: httpx.Client | None = None,
) -> AlertaFetchResult:
    raw_root = settings.raw_dir / "alerta"
    raw_root.mkdir(parents=True, exist_ok=True)
    station_pages: dict[int, str] = {}
    fetch_errors: list[str] = []
    used_cache = offline
    own_client = client is None
    http = client or make_client(settings)

    try:
        if not offline:
            for station_id in MET_STATION_IDS:
                url = ALERTA_STATION_PAGE.format(station_id=station_id)
                try:
                    response = http.get(url)
                    response.raise_for_status()
                    html = response_text(response)
                    readings = parse_station_page(html)
                    if not readings:
                        fetch_errors.append(f"alerta-{station_id}: página sem linhas de dados")
                        continue
                    station_pages[station_id] = html
                    latest_day = max(r.local_time for r in readings).strftime("%Y%m%d")
                    target_dir = raw_root / latest_day
                    target_dir.mkdir(parents=True, exist_ok=True)
                    (target_dir / f"{station_id}.html").write_text(html, encoding="utf-8")
                except httpx.HTTPError as exc:
                    fetch_errors.append(f"alerta-{station_id}: falha de rede ({type(exc).__name__})")
    finally:
        if own_client:
            http.close()

    cache_dir = _latest_cache_dir(raw_root)
    if offline or not station_pages:
        cached = _load_cached_pages(raw_root, cache_dir, MET_STATION_IDS)
        if cached:
            station_pages = cached
            used_cache = True
        elif not station_pages:
            fetch_errors.append("nenhum cache local do Alerta Rio disponível")

    cache_date = cache_dir.name if cache_dir else None
    if cache_dir is not None and not offline:
        # Completa estações que falharam com a cópia em cache mais recente.
        cached = _load_cached_pages(raw_root, cache_dir, MET_STATION_IDS)
        for station_id, html in cached.items():
            station_pages.setdefault(station_id, html)

    registry = load_alerta_registry(settings.reference_dir)
    observations: list[Observation] = []
    stations_with_temperature: set[str] = set()
    times: set[datetime] = set()
    for station_id, html in sorted(station_pages.items()):
        station = registry.get(str(station_id))
        if station is None:
            continue
        for reading in parse_station_page(html):
            if reading.temperature_c is None:
                continue
            observations.append(
                Observation(
                    station=station,
                    observed_at=reading.local_time,
                    temperature_c=reading.temperature_c,
                    humidity_pct=reading.humidity_pct,
                )
            )
            stations_with_temperature.add(station.id)
            times.add(reading.local_time)

    observations.sort(key=lambda obs: (obs.observed_at, obs.station.id))
    latest = max(times) if times else None
    reference_dir_name = cache_date
    if observations and not offline and fetch_errors:
        # Se houve dados novos, o diretório de cache relevante é o mais recente.
        latest_cache = _latest_cache_dir(raw_root)
        reference_dir_name = latest_cache.name if latest_cache else cache_date

    status = {
        "id": "alerta_rio",
        "name": "Alerta Rio / Geo-Rio",
        "ok": bool(observations),
        "mode": "cache" if used_cache else "online",
        "pages_read": len(station_pages),
        "stations_with_temperature": len(stations_with_temperature),
        "observations": len(observations),
        "latest_reference": latest.isoformat(timespec="seconds") if latest else None,
        "latest_hour": floor_hour(latest).isoformat(timespec="seconds") if latest else None,
        "cache_dir": reference_dir_name,
        "errors": fetch_errors,
    }
    return AlertaFetchResult(observations=observations, status=status)
