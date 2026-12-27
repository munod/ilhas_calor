"""Open-Meteo como referência de modelo, fora da interpolação IDW.

A API de previsão (sem chave, CC BY 4.0 para uso não comercial) fornece a série
horária do modelo para um ponto de referência no Centro. Esse valor nunca é
misturado às observações das estações.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx
import orjson

from ..config import REFERENCE_POINT, Settings
from ..timeutil import LOCAL_TZ, to_local
from .http import make_client

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_PARAMS = {
    "latitude": REFERENCE_POINT["latitude"],
    "longitude": REFERENCE_POINT["longitude"],
    "hourly": "temperature_2m",
    "past_days": 2,
    "forecast_days": 1,
    "timezone": "America/Sao_Paulo",
}


@dataclass
class OpenMeteoResult:
    hourly_c: dict[datetime, float] = field(default_factory=dict)
    status: dict = field(default_factory=dict)


def parse_open_meteo_payload(payload: object) -> dict[datetime, float]:
    if not isinstance(payload, dict):
        return {}
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    temperatures = hourly.get("temperature_2m") or []
    result: dict[datetime, float] = {}
    for time_text, value in zip(times, temperatures, strict=False):
        if value is None:
            continue
        try:
            local_time = datetime.fromisoformat(str(time_text)).replace(tzinfo=LOCAL_TZ)
            result[local_time] = float(value)
        except (ValueError, TypeError):
            continue
    return result


def fetch_open_meteo_context(
    settings: Settings,
    *,
    offline: bool = False,
    client: httpx.Client | None = None,
) -> OpenMeteoResult:
    raw_path: Path = settings.raw_dir / "open_meteo" / "centro.json"
    payload: object | None = None
    errors: list[str] = []
    used_cache = offline

    if not offline:
        own_client = client is None
        http = client or make_client(settings)
        try:
            response = http.get(OPEN_METEO_URL, params=OPEN_METEO_PARAMS)
            response.raise_for_status()
            payload = response.json()
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            raw_path.write_bytes(orjson.dumps({"fetched_at": datetime.now(tz=LOCAL_TZ).isoformat(), "payload": payload}))
        except (httpx.HTTPError, ValueError) as exc:
            errors.append(f"Open-Meteo indisponível ({type(exc).__name__})")
        finally:
            if own_client:
                http.close()

    if payload is None and raw_path.exists():
        try:
            cached = orjson.loads(raw_path.read_bytes())
            payload = cached.get("payload") if isinstance(cached, dict) else cached
            used_cache = True
        except orjson.JSONDecodeError:
            errors.append("cache do Open-Meteo inválido")

    hourly = parse_open_meteo_payload(payload)
    status = {
        "id": "open_meteo",
        "name": "Open-Meteo (modelo)",
        "ok": bool(hourly),
        "mode": ("cache" if used_cache else "online") if hourly else "indisponivel",
        "location": REFERENCE_POINT["name"],
        "hours": len(hourly),
        "errors": errors,
        "note": "Referência horária do modelo para o Centro; não entra no IDW.",
    }
    return OpenMeteoResult(hourly_c={to_local(key): value for key, value in hourly.items()}, status=status)
