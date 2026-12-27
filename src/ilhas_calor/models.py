from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime

from .timeutil import local_iso, to_local


@dataclass(frozen=True)
class Station:
    id: str
    name: str
    latitude: float
    longitude: float
    source: str
    operator_id: str | None = None
    neighborhood: str | None = None
    elevation_m: float | None = None
    is_demo: bool = False
    address: str | None = None
    description: str | None = None
    # "city" = dentro do município; "border" = fora, usada apenas como apoio do IDW.
    role: str = "city"

    def with_neighborhood(self, neighborhood: str | None) -> Station:
        return replace(self, neighborhood=neighborhood)

    def with_metadata(self, neighborhood: str | None, elevation_m: float | None) -> Station:
        return replace(self, neighborhood=neighborhood, elevation_m=elevation_m)


@dataclass(frozen=True)
class Observation:
    station: Station
    observed_at: datetime  # sempre com fuso, convertido para UTC na saída
    temperature_c: float
    humidity_pct: float | None = None
    is_demo: bool = False
    provider: str | None = None

    def with_station(self, station: Station) -> Observation:
        return replace(self, station=station, is_demo=station.is_demo)


def observation_to_properties(
    obs: Observation,
    source_label: str,
    *,
    anomaly_c: float | None = None,
    lag_minutes: int | None = None,
) -> dict:
    station = obs.station
    return {
        "id": station.id,
        "name": station.name,
        "source": station.source,
        "source_label": source_label,
        "provider": obs.provider,
        "role": station.role,
        "is_demo": obs.is_demo,
        "temperature_c": round(float(obs.temperature_c), 1),
        "anomaly_c": None if anomaly_c is None else round(float(anomaly_c), 1),
        "humidity_pct": None if obs.humidity_pct is None else round(float(obs.humidity_pct), 1),
        "elevation_m": None if station.elevation_m is None else round(float(station.elevation_m), 1),
        "observed_at": local_iso(obs.observed_at),
        "observed_at_utc": _utc_iso(obs.observed_at),
        "lag_minutes": lag_minutes,
        "neighborhood": station.neighborhood,
        "operator_id": station.operator_id,
        "description": station.description,
    }


def _utc_iso(value: datetime) -> str:
    return to_local(value).astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
