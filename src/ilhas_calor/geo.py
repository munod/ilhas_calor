from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import orjson
import shapely
from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

CRS_WGS84 = "EPSG:4326"
CRS_UTM = "EPSG:31983"  # SIRGAS 2000 / UTM zone 23S

TO_UTM = Transformer.from_crs(CRS_WGS84, CRS_UTM, always_xy=True)
TO_WGS84 = Transformer.from_crs(CRS_UTM, CRS_WGS84, always_xy=True)


def _project(coords: np.ndarray, transformer: Transformer) -> np.ndarray:
    x, y = transformer.transform(coords[:, 0], coords[:, 1])
    return np.column_stack([x, y])


def project_geometry(geom: BaseGeometry, transformer: Transformer) -> BaseGeometry:
    return shapely.transform(geom, lambda coords: _project(coords, transformer))


def to_utm(geom_wgs84: BaseGeometry) -> BaseGeometry:
    return project_geometry(geom_wgs84, TO_UTM)


def to_wgs84(geom_utm: BaseGeometry) -> BaseGeometry:
    return project_geometry(geom_utm, TO_WGS84)


def load_feature_collection(path: Path) -> dict:
    return orjson.loads(path.read_bytes())


@dataclass
class GeoContext:
    boundary_wgs84: BaseGeometry
    boundary_utm: BaseGeometry
    bairros: list[tuple[str, BaseGeometry]]
    bairro_tree: STRtree
    bounds_wgs84: tuple[float, float, float, float]
    boundary_geojson: dict
    bairros_geojson: dict

    def neighborhood_for(self, lon: float, lat: float) -> str | None:
        point = Point(lon, lat)
        hits = self.bairro_tree.query(point, predicate="intersects")
        if len(hits) == 0:
            # Estações muito próximas da fronteira podem cair fora por simplificação.
            hits = self.bairro_tree.query(point, predicate="dwithin", distance=0.002)
        if len(hits) == 0:
            return None
        idx = int(hits[0])
        return self.bairros[idx][0]


def build_grid_axes(boundary_utm: BaseGeometry, spacing_m: float) -> tuple[np.ndarray, np.ndarray]:
    """Eixos da grade regular em UTM ancorados em múltiplos do espaçamento.

    A grade cobre o bounding box municipal com 1,5 célula de margem em cada lado,
    garantindo que o contorno preencha o limite após o recorte.
    """
    min_x, min_y, max_x, max_y = boundary_utm.bounds
    x_start = math.floor(min_x / spacing_m) * spacing_m - 1.5 * spacing_m
    x_stop = math.ceil(max_x / spacing_m) * spacing_m + 1.5 * spacing_m
    y_start = math.floor(min_y / spacing_m) * spacing_m - 1.5 * spacing_m
    y_stop = math.ceil(max_y / spacing_m) * spacing_m + 1.5 * spacing_m
    xs = np.arange(x_start, x_stop + spacing_m * 0.5, spacing_m, dtype=float)
    ys = np.arange(y_start, y_stop + spacing_m * 0.5, spacing_m, dtype=float)
    return xs, ys


def load_geo_context(reference_dir: Path) -> GeoContext:
    mun_fc = load_feature_collection(reference_dir / "rio_municipio.geojson")
    bairros_fc = load_feature_collection(reference_dir / "rio_bairros.geojson")

    boundary_wgs84 = shape(mun_fc["features"][0]["geometry"])
    if not boundary_wgs84.is_valid:
        boundary_wgs84 = shapely.make_valid(boundary_wgs84)
    bairros: list[tuple[str, BaseGeometry]] = []
    for feature in bairros_fc["features"]:
        geom = shape(feature["geometry"])
        if not geom.is_valid:
            geom = shapely.make_valid(geom)
        bairros.append((feature["properties"]["nome"], geom))

    west, south, east, north = boundary_wgs84.bounds
    return GeoContext(
        boundary_wgs84=boundary_wgs84,
        boundary_utm=to_utm(boundary_wgs84),
        bairros=bairros,
        bairro_tree=STRtree([geom for _, geom in bairros]),
        bounds_wgs84=(west, south, east, north),
        boundary_geojson=mun_fc,
        bairros_geojson=bairros_fc,
    )
