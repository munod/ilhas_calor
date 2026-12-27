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
    # Enriquecimento opcional de METAR/Alerta Rio (umidade derivada, vento, pressão etc.)
    dewpoint_c: float | None = None
    pressure_hpa: float | None = None
    wind_dir_deg: int | None = None
    wind_speed_kmh: float | None = None
    visibility_m: int | None = None
    weather: str | None = None
    humidity_estimated: bool = False

    def with_station(self, station: Station) -> Observation:
        return replace(self, station=station, is_demo=station.is_demo)


def observation_to_properties(
    obs: Observation,
    source_label: str,
    *,
    anomaly_c: float | None = None,
    lag_minutes: int | None = None,
    aerodrome: dict | None = None,
) -> dict:
    station = obs.station
    properties = {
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
        "humidity_estimated": bool(obs.humidity_estimated),
        "dewpoint_c": None if obs.dewpoint_c is None else round(float(obs.dewpoint_c), 1),
        "pressure_hpa": None if obs.pressure_hpa is None else round(float(obs.pressure_hpa), 1),
        "wind_dir_deg": obs.wind_dir_deg,
        "wind_speed_kmh": None if obs.wind_speed_kmh is None else round(float(obs.wind_speed_kmh), 1),
        "visibility_m": obs.visibility_m,
        "weather": obs.weather,
        "elevation_m": None if station.elevation_m is None else round(float(station.elevation_m), 1),
        "observed_at": local_iso(obs.observed_at),
        "observed_at_utc": _utc_iso(obs.observed_at),
        "lag_minutes": lag_minutes,
        "neighborhood": station.neighborhood,
        "operator_id": station.operator_id,
        "description": station.description,
        # Previsão TAF vigente (apenas estações METAR; é previsão, não medição).
        "taf_max_c": None,
        "taf_max_at": None,
        "taf_min_c": None,
        "taf_min_at": None,
        "taf_valid_to": None,
        "aerodrome_category": None,
        "aerodrome_weather": None,
        "aerodrome_warnings": [],
    }
    if aerodrome:
        taf = aerodrome.get("taf") or {}
        properties.update(
            {
                "taf_max_c": taf.get("max_c"),
                "taf_max_at": taf.get("max_at"),
                "taf_min_c": taf.get("min_c"),
                "taf_min_at": taf.get("min_at"),
                "taf_valid_to": taf.get("valid_to"),
                "aerodrome_category": aerodrome.get("category"),
                "aerodrome_weather": aerodrome.get("weather"),
                "aerodrome_warnings": list(aerodrome.get("warnings") or []),
            }
        )
    return properties


def _utc_iso(value: datetime) -> str:
    return to_local(value).astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
