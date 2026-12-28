"""Sensores próprios: importação de CSV em formato longo.

Colunas obrigatórias:
station_id,name,latitude,longitude,observed_at,temperature_c
Coluna opcional: humidity_pct

`observed_at` aceita ISO 8601 com offset (ex.: 2026-12-27T16:00:00-03:00).
Sem offset, o horário é interpretado como America/Sao_Paulo.
"""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..config import Settings
from ..models import Observation, Station
from ..sensors_store import REQUIRED_SENSOR_COLUMNS, sensor_file_lock
from ..timeutil import LOCAL_TZ, to_utc

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = set(REQUIRED_SENSOR_COLUMNS)


@dataclass
class SensorFetchResult:
    observations: list[Observation] = field(default_factory=list)
    status: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _float(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_sensor_row(row: dict[str, str], line_number: int) -> tuple[Observation | None, str | None]:
    station_key = (row.get("station_id") or "").strip()
    name = (row.get("name") or station_key).strip()
    if not station_key:
        return None, f"linha {line_number}: station_id vazio"
    latitude = _float(row.get("latitude"))
    longitude = _float(row.get("longitude"))
    temperature = _float(row.get("temperature_c"))
    if latitude is None or not (-90 <= latitude <= 90):
        return None, f"linha {line_number}: latitude inválida"
    if longitude is None or not (-180 <= longitude <= 180):
        return None, f"linha {line_number}: longitude inválida"
    if temperature is None or not (-10 <= temperature <= 55):
        return None, f"linha {line_number}: temperature_c ausente ou fora de [-10, 55] °C"
    raw_time = (row.get("observed_at") or "").strip()
    try:
        parsed = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
    except ValueError:
        return None, f"linha {line_number}: observed_at inválido ({raw_time!r})"
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    humidity = _float(row.get("humidity_pct"))
    if humidity is not None and not (0 <= humidity <= 100):
        humidity = None
    station = Station(
        id=f"sensor:{station_key}",
        name=name,
        latitude=latitude,
        longitude=longitude,
        source="sensor",
        operator_id=station_key,
    )
    observation = Observation(
        station=station,
        observed_at=parsed,
        temperature_c=temperature,
        humidity_pct=humidity,
    )
    return observation, None


def load_sensor_observations(settings: Settings, path: Path | None = None) -> SensorFetchResult:
    csv_path = path or settings.sensors_file
    if not csv_path.exists():
        return SensorFetchResult(
            status={
                "id": "sensor",
                "name": "Sensores próprios",
                "ok": True,
                "mode": "ausente",
                "file": str(csv_path),
                "stations_with_temperature": 0,
                "observations": 0,
                "message": f"{csv_path} não encontrado; nenhum sensor próprio importado.",
                "errors": [],
            }
        )

    warnings: list[str] = []
    by_key: dict[tuple[str, datetime], Observation] = {}
    # Lock compartilhado: a ingestão HTTP escreve sob lock exclusivo no mesmo arquivo.
    with sensor_file_lock(settings, exclusive=False):
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            headers = set(reader.fieldnames or [])
            missing = REQUIRED_COLUMNS - headers
            if missing:
                message = "cabeçalhos obrigatórios ausentes: " + ", ".join(sorted(missing))
                return SensorFetchResult(
                    warnings=[message],
                    status={
                        "id": "sensor",
                        "name": "Sensores próprios",
                        "ok": False,
                        "mode": "erro",
                        "file": str(csv_path),
                        "stations_with_temperature": 0,
                        "observations": 0,
                        "message": message,
                        "errors": [message],
                    },
                )
            for index, row in enumerate(reader, start=2):
                observation, warning = parse_sensor_row(row, index)
                if warning:
                    warnings.append(warning)
                    continue
                if observation is None:
                    continue
                key = (observation.station.id, to_utc(observation.observed_at))
                by_key[key] = observation

    observations = sorted(by_key.values(), key=lambda obs: (obs.observed_at, obs.station.id))
    stations = {obs.station.id for obs in observations}
    return SensorFetchResult(
        observations=observations,
        warnings=warnings,
        status={
            "id": "sensor",
            "name": "Sensores próprios",
            "ok": True,
            "mode": "csv",
            "file": str(csv_path),
            "stations_with_temperature": len(stations),
            "observations": len(observations),
            "message": None,
            "errors": warnings,
        },
    )
