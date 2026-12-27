"""Estações automáticas do INMET.

O catálogo /estacoes/T é público; as observações horárias exigem token solicitado
ao INMET (cadastro.act@inmet.gov.br) na rota /token/estacao/{inicio}/{fim}/{codigo}/{token}.
O token é lido de INMET_TOKEN e nunca é gravado em logs, cache ou manifesto.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import orjson

from ..config import Settings
from ..models import Observation
from ..timeutil import LOCAL_TZ
from .http import make_client
from .stations import load_inmet_registry

logger = logging.getLogger(__name__)

INMET_TOKEN_URL = "https://apitempo.inmet.gov.br/token/estacao/{start}/{end}/{station}/{token}"
INMET_CATALOG_URL = "https://apitempo.inmet.gov.br/estacoes/T"
TEMP_FIELDS = ("TEM_INS", "TEM_MED", "TEM_AVG", "TEM")
PLAUSIBLE_LIMIT = 999


@dataclass
class InmetFetchResult:
    observations: list[Observation] = field(default_factory=list)
    status: dict = field(default_factory=dict)


def _to_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        number = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    if abs(number) >= PLAUSIBLE_LIMIT:
        return None
    return number


def parse_station_payload(payload: object) -> list[tuple[datetime, float | None]]:
    """Converte a resposta horária do INMET (UTC) em pares (horário local, temperatura)."""
    if not isinstance(payload, list):
        return []
    readings: list[tuple[datetime, float | None]] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        date_text = str(row.get("DT_MEDICAO") or "").strip()[:10]
        hour_text = "".join(ch for ch in str(row.get("HR_MEDICAO") or "") if ch.isdigit())
        if not date_text or len(hour_text) < 4:
            continue
        try:
            day = date.fromisoformat(date_text)
            hour = int(hour_text[:2])
            minute = int(hour_text[2:4])
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                continue
            utc_time = datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)
        except ValueError:
            continue
        temperature = None
        for field_name in TEMP_FIELDS:
            if field_name in row:
                temperature = _to_float(row.get(field_name))
                if temperature is not None:
                    break
        readings.append((utc_time.astimezone(LOCAL_TZ), temperature))
    readings.sort(key=lambda item: item[0])
    return readings


def _cache_dir(raw_root: Path, start: date, end: date) -> Path:
    return raw_root / f"{start.isoformat()}_{end.isoformat()}"


def fetch_inmet_observations(
    settings: Settings,
    start: date,
    end: date,
    *,
    offline: bool = False,
    client: httpx.Client | None = None,
) -> InmetFetchResult:
    registry = load_inmet_registry(settings.reference_dir)
    raw_dir = _cache_dir(settings.raw_dir / "inmet", start, end)
    errors: list[str] = []
    payloads: dict[str, object] = {}
    used_cache = offline
    token = settings.inmet_token.strip()

    own_client = False
    http: httpx.Client | None = None

    if not offline and not token:
        status = {
            "id": "inmet",
            "name": "INMET",
            "ok": True,
            "mode": "sem_token",
            "catalogued_stations": len(registry),
            "stations_with_temperature": 0,
            "observations": 0,
            "message": (
                "INMET_TOKEN não configurado; as 6 estações catalogadas (4 no município + 2 de borda) "
                "ficaram de fora. Solicite o token ao INMET."
            ),
            "errors": [],
        }
        return InmetFetchResult(observations=[], status=status)

    try:
        if not offline:
            http = client or make_client(settings)
            own_client = client is None
            # A API trabalha com datas UTC; uma folga de um dia cobre o fuso local.
            api_start = (start - timedelta(days=1)).isoformat()
            api_end = (end + timedelta(days=1)).isoformat()
            raw_dir.mkdir(parents=True, exist_ok=True)
            for code in registry:
                url = INMET_TOKEN_URL.format(start=api_start, end=api_end, station=code, token=token)
                try:
                    response = http.get(url)
                    if response.status_code != 200:
                        errors.append(f"{code}: HTTP {response.status_code}")
                        continue
                    try:
                        payload = response.json()
                    except ValueError:
                        errors.append(f"{code}: token inválido ou resposta não-JSON")
                        continue
                    if not isinstance(payload, list):
                        errors.append(f"{code}: resposta inesperada")
                        continue
                    payloads[code] = payload
                    (raw_dir / f"{code}.json").write_bytes(orjson.dumps(payload))
                except httpx.HTTPError as exc:
                    # A mensagem original pode conter a URL com token; registra só o tipo.
                    errors.append(f"{code}: falha de rede ({type(exc).__name__})")
    finally:
        if own_client and http is not None:
            http.close()

    if offline or not payloads:
        if raw_dir.exists():
            for code in registry:
                candidate = raw_dir / f"{code}.json"
                if candidate.exists():
                    try:
                        payloads[code] = orjson.loads(candidate.read_bytes())
                    except orjson.JSONDecodeError:
                        errors.append(f"{code}: cache inválido")
            if payloads:
                used_cache = True
        elif not offline:
            errors.append("sem cache do INMET para o período")

    observations: list[Observation] = []
    stations_with_temperature: set[str] = set()
    for code, payload in payloads.items():
        station = registry[code]
        for local_time, temperature in parse_station_payload(payload):
            if temperature is None:
                continue
            if not (start <= local_time.date() <= end):
                continue
            observations.append(
                Observation(
                    station=station,
                    observed_at=local_time,
                    temperature_c=temperature,
                    humidity_pct=None,
                )
            )
            stations_with_temperature.add(station.id)
    observations.sort(key=lambda obs: (obs.observed_at, obs.station.id))

    if not payloads:
        message = (
            "INMET_TOKEN não configurado e sem cache local do INMET para o período."
            if not token
            else "Sem observações do INMET para o período; verifique o token e a conexão."
        )
        status = {
            "id": "inmet",
            "name": "INMET",
            "ok": not token,
            "mode": "sem_token" if not token else "indisponivel",
            "catalogued_stations": len(registry),
            "stations_with_temperature": 0,
            "observations": 0,
            "message": message,
            "errors": errors,
        }
        return InmetFetchResult(observations=[], status=status)

    status = {
        "id": "inmet",
        "name": "INMET",
        "ok": True,
        "mode": "cache" if used_cache else "online",
        "catalogued_stations": len(registry),
        "stations_with_temperature": len(stations_with_temperature),
        "observations": len(observations),
        "message": None,
        "errors": errors,
    }
    return InmetFetchResult(observations=observations, status=status)
