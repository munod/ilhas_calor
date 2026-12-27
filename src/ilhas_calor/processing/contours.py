"""Conversão da grade IDW em faixas térmicas vetoriais (GeoJSON)."""

from __future__ import annotations

from dataclasses import dataclass

import contourpy
import numpy as np
import shapely
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, mapping
from shapely.geometry.base import BaseGeometry

from ..geo import to_wgs84


@dataclass(frozen=True)
class BandGeometry:
    index: int
    geometry_wgs84: BaseGeometry
    area_km2: float


def _round_coords(value, digits: int = 6):
    if isinstance(value, float):
        return round(value, digits)
    if isinstance(value, (list, tuple)):
        return [_round_coords(item, digits) for item in value]
    if isinstance(value, dict):
        return {key: _round_coords(item, digits) for key, item in value.items()}
    return value


def geometry_to_feature(geom: BaseGeometry) -> dict:
    return _round_coords(mapping(geom))


def _polygonal(geom: BaseGeometry) -> BaseGeometry | None:
    if geom.is_empty:
        return None
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    if isinstance(geom, GeometryCollection):
        parts = [part for part in shapely.get_parts(geom) if isinstance(part, (Polygon, MultiPolygon))]
        if not parts:
            return None
        merged = shapely.unary_union(parts)
        return merged if not merged.is_empty else None
    return None


def contour_bands(
    xs: np.ndarray,
    ys: np.ndarray,
    values: np.ndarray,
    thresholds: tuple[float, ...],
    clip_geometry_utm: BaseGeometry,
    *,
    simplify_m: float = 18.0,
) -> list[BandGeometry]:
    """Gera polígonos de faixa recortados pelo limite municipal.

    `xs` e `ys` estão em UTM; `values` tem shape (len(ys), len(xs)).
    As faixas são [zmin, t0], [t0, t1], ..., [tn, zmax] e cobrem toda a grade.
    """
    grid = np.asarray(values, dtype=float)
    if grid.ndim != 2 or grid.shape != (len(ys), len(xs)):
        raise ValueError("values deve ter shape (len(ys), len(xs))")
    if not np.isfinite(grid).all():
        raise ValueError("a grade do IDW não pode conter NaN ou infinito")

    z_min = float(grid.min())
    z_max = float(grid.max())
    generator = contourpy.contour_generator(x=np.asarray(xs, float), y=np.asarray(ys, float), z=grid, name="serial")
    edge_count = len(thresholds) + 1
    results: list[BandGeometry] = []

    for band_index in range(edge_count):
        lower = z_min - 0.5 if band_index == 0 else float(thresholds[band_index - 1])
        upper = z_max + 0.5 if band_index == edge_count - 1 else float(thresholds[band_index])
        if upper <= z_min or lower >= z_max:
            continue
        low_eff = max(lower, z_min - 0.5)
        high_eff = min(upper, z_max + 0.5)
        if low_eff >= high_eff:
            continue
        points_list, offsets_list = generator.filled(low_eff, high_eff)
        polygons: list[Polygon] = []
        for points, offsets in zip(points_list, offsets_list, strict=True):
            rings = [points[start:end] for start, end in zip(offsets[:-1], offsets[1:], strict=True)]
            rings = [ring for ring in rings if len(ring) >= 4]
            if not rings:
                continue
            polygon = Polygon(rings[0], rings[1:])
            if not polygon.is_valid:
                polygon = shapely.make_valid(polygon)
            polygonal = _polygonal(polygon)
            if polygonal is not None:
                polygons.append(polygonal)
        if not polygons:
            continue
        merged = shapely.unary_union(polygons)
        clipped = _polygonal(merged.intersection(clip_geometry_utm))
        if clipped is None:
            continue
        simplified = clipped.simplify(simplify_m, preserve_topology=True)
        simplified = _polygonal(simplified)
        if simplified is None or simplified.is_empty:
            continue
        area_km2 = float(simplified.area / 1_000_000.0)
        if area_km2 < 0.005:
            continue
        results.append(
            BandGeometry(
                index=band_index,
                geometry_wgs84=to_wgs84(simplified),
                area_km2=area_km2,
            )
        )
    return results
