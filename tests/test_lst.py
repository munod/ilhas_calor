from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from affine import Affine
from conftest import alerta_page_html
from pyproj import CRS
from rasterio.coords import BoundingBox

from ilhas_calor.config import Settings
from ilhas_calor.geo import assign_grid_to_bairros, build_grid_axes, load_geo_context
from ilhas_calor.landcover import landcover_for_grid, load_reference_landcover
from ilhas_calor.lst import (
    LstError,
    _corrected_transform,
    _partial,
    build_reference_lst,
    validate_against_air,
)
from ilhas_calor.pipeline import BuildOptions, build_snapshots


def test_corrected_transform_fixes_southern_negative_northing() -> None:
    fake = SimpleNamespace(
        transform=Affine(30.0, 0.0, 545985.0, 0.0, -30.0, -2439885.0),
        bounds=BoundingBox(left=545985.0, bottom=-2674515.0, right=777915.0, top=-2439885.0),
        crs=CRS.from_epsg(32623),
    )
    transform, crs = _corrected_transform(fake)
    assert crs.to_epsg() == 32723
    assert transform.f == pytest.approx(7_560_115.0)
    assert transform.c == pytest.approx(545985.0)

    normal = SimpleNamespace(
        transform=Affine(30.0, 0.0, 545985.0, 0.0, -30.0, 7_560_115.0),
        bounds=BoundingBox(left=545985.0, bottom=7_325_485.0, right=777915.0, top=7_560_115.0),
        crs=CRS.from_epsg(32723),
    )
    same_transform, same_crs = _corrected_transform(normal)
    assert same_transform == normal.transform
    assert same_crs.to_epsg() == 32723


def test_partial_correlation_removes_linear_confounder() -> None:
    rng = np.random.default_rng(7)
    z = rng.normal(size=400)
    x = 2.0 * z + rng.normal(scale=0.1, size=400)
    y = 3.0 * z + rng.normal(scale=0.1, size=400)
    raw = float(np.corrcoef(x, y)[0, 1])
    assert raw > 0.9
    assert abs(_partial(x, y, z) or 0.0) < 0.2


def _seed_alerta(settings: Settings) -> None:
    cache_dir = settings.raw_dir / "alerta" / "20261227"
    cache_dir.mkdir(parents=True, exist_ok=True)
    rows = {
        "19": [("10:00:00", "32,0"), ("16:00:00", "33,8")],
        "20": [("10:00:00", "29,5"), ("16:00:00", "30,4")],
        "22": [("10:00:00", "28,2"), ("16:00:00", "29,0")],
    }
    for station_id, values in rows.items():
        html = alerta_page_html([("27/12/2026", time_text, temp, "75") for time_text, temp in values])
        (cache_dir / f"{station_id}.html").write_text(html, encoding="utf-8")


def test_validate_against_air_with_synthetic_lst_reference(settings: Settings) -> None:
    _seed_alerta(settings)
    build_snapshots(settings, BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False))

    geo = load_geo_context(settings.reference_dir)
    xs, ys = build_grid_axes(geo.boundary_utm, 250.0)
    grid_x, grid_y = np.meshgrid(xs, ys)
    inside = assign_grid_to_bairros(geo, grid_x, grid_y, np.ones_like(grid_x, dtype=bool)) >= 0
    landcover = landcover_for_grid(load_reference_landcover(settings), xs, ys)
    urban = landcover["urban_fraction"]
    # LST sintética: mais quente onde há mais área urbana (padrão espacial conhecido).
    lst = 30.0 + 8.0 * np.nan_to_num(urban, nan=0.5)
    valid = np.ones_like(lst)
    np.savez_compressed(
        settings.lst_reference_file,
        xs=xs,
        ys=ys,
        spacing_m=np.array([250.0]),
        lst_mean_c=lst.astype(np.float32),
        valid_fraction=valid.astype(np.float32),
    )
    settings.lst_meta_file.write_text(
        json.dumps(
            {
                "scene_id": "TEST_SCENE",
                "scene_datetime_utc": "2026-03-15T12:51:48Z",
                "scene_date_local": "2026-03-15",
                "overpass_local_time": "10:00",
                "cloud_cover": 3.4,
                "valid_cell_fraction": 1.0,
            }
        ),
        encoding="utf-8",
    )
    validation = validate_against_air(settings)
    assert validation["scene_id"] == "TEST_SCENE"
    assert validation["air_snapshot_label"] == "10:00"
    assert validation["max_abs_time_difference_minutes"] == 0
    assert validation["n_bairros"] > 100
    grid_corr = validation["grid_correlations"]
    # A LST sintética é função crescente da fração urbana; nos bairros, a correlação
    # com o urbano deve ser forte e positiva.
    assert grid_corr["lst_vs_urban_spearman"] > 0.9
    assert validation["bairro_correlations"]["lst_vs_urban_spearman"] > 0.8
    assert settings.lst_validation_file.exists()
    assert validation["limitations"]
    assert inside.any()


def test_build_reference_lst_offline_without_cache_raises(settings: Settings) -> None:
    with pytest.raises(LstError, match="cache"):
        build_reference_lst(settings, offline=True)
