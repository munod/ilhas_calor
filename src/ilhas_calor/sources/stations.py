from __future__ import annotations

from pathlib import Path

import orjson

from ..config import SOURCE_LABELS
from ..models import Station

INMET_OFFICIAL_NAMES = {
    "A652": "Rio de Janeiro – Forte de Copacabana",
    "A636": "Rio de Janeiro – Jacarepaguá",
    "A621": "Rio de Janeiro – Vila Militar",
    "A602": "Rio de Janeiro – Marambaia",
    "A603": "Duque de Caxias – Xerém (borda)",
    "A601": "Seropédica – Ecologia Agrícola (borda)",
}


def load_alerta_registry(reference_dir: Path) -> dict[str, Station]:
    rows = orjson.loads((reference_dir / "alerta_estacoes.json").read_bytes())
    registry: dict[str, Station] = {}
    for row in rows:
        station = Station(
            id=row["id"],
            name=row["name"],
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            source="alerta_rio",
            operator_id=str(row["operator_id"]),
            address=row.get("address"),
            role="city",
        )
        registry[str(row["operator_id"])] = station
    return registry


def load_inmet_registry(reference_dir: Path) -> dict[str, Station]:
    rows = orjson.loads((reference_dir / "inmet_rio_estacoes.json").read_bytes())
    registry: dict[str, Station] = {}
    for row in rows:
        code = str(row["operator_id"])
        station = Station(
            id=row["id"],
            name=INMET_OFFICIAL_NAMES.get(code, row["name"]),
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            source="inmet",
            operator_id=code,
            elevation_m=row.get("elevation_m"),
            role=row.get("role", "city"),
        )
        registry[code] = station
    return registry


def load_metar_registry(reference_dir: Path) -> dict[str, Station]:
    rows = orjson.loads((reference_dir / "redemet_aerodromos.json").read_bytes())
    registry: dict[str, Station] = {}
    for row in rows:
        icao = str(row["icao"])
        station = Station(
            id=row["id"],
            name=row["name"],
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            source="metar",
            operator_id=icao,
            role=row.get("role", "city"),
            description=f"Aeródromo {icao} · {row.get('region', '')}".strip(" ·"),
        )
        registry[icao] = station
    return registry


def label_for(station: Station) -> str:
    if station.is_demo:
        return SOURCE_LABELS["demo"]
    if station.source == "inmet" and station.operator_id:
        return f"INMET · {station.operator_id}"
    if station.source == "metar" and station.operator_id:
        return f"METAR · {station.operator_id}"
    return SOURCE_LABELS.get(station.source, station.source)
