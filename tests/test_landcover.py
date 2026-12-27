from __future__ import annotations

from pathlib import Path

import numpy as np

from ilhas_calor.config import Settings
from ilhas_calor.dem import load_reference_dem
from ilhas_calor.geo import load_geo_context
from ilhas_calor.landcover import (
    _compose_ndvi,
    _uso_category_id,
    fill_nan_nearest,
    landcover_for_grid,
    load_reference_landcover,
)


def test_reference_landcover_is_aligned_and_consistent(settings: Settings) -> None:
    reference = load_reference_landcover(settings)
    dem = load_reference_dem(settings)
    np.testing.assert_allclose(reference.xs, dem.xs)
    np.testing.assert_allclose(reference.ys, dem.ys)
    assert reference.channels["urban_fraction"].shape == (153, 292)
    for channel in (
        "urban_fraction",
        "tree_fraction",
        "herbaceous_fraction",
        "water_fraction",
        "bare_fraction",
        "other_fraction",
    ):
        values = reference.channels[channel]
        finite = values[np.isfinite(values)]
        assert finite.size > 10_000
        assert float(finite.min()) >= 0.0
        assert float(finite.max()) <= 1.0001

    # As frações do Uso do Solo somam 1 nas células mapeadas.
    total = sum(reference.channels[key] for key in (
        "urban_fraction",
        "tree_fraction",
        "herbaceous_fraction",
        "water_fraction",
        "bare_fraction",
        "other_fraction",
    ))
    finite = total[np.isfinite(total)]
    np.testing.assert_allclose(finite, 1.0, atol=1e-3)

    ndvi = reference.channels["ndvi_mean"]
    assert np.isfinite(ndvi).mean() > 0.9
    assert -1.0 <= float(np.nanmin(ndvi)) and float(np.nanmax(ndvi)) <= 1.0
    assert 0.35 <= float(np.nanmean(ndvi[np.isfinite(reference.channels["urban_fraction"])])) <= 0.7

    metadata = reference.metadata
    assert metadata["sources"]["mapbiomas"]["used"] is False
    assert metadata["sources"]["uso_solo_2019"]["available"] is True
    agreement = metadata["sources"]["worldcover_2021"]["agreement"]
    assert agreement["urban_vs_worldcover_built_r"] > 0.7
    assert agreement["tree_vs_worldcover_tree_r"] > 0.7
    assert metadata["sources"]["ndvi"]["scenes_used"] >= 1


def test_landcover_resamples_to_other_grid_and_fills_nan(settings: Settings) -> None:
    reference = load_reference_landcover(settings)
    geo = load_geo_context(settings.reference_dir)
    xs = np.linspace(reference.xs[0] + 1000, reference.xs[-1] - 1000, 60)
    ys = np.linspace(reference.ys[0] + 1000, reference.ys[-1] - 1000, 30)
    resampled = landcover_for_grid(reference, xs, ys)
    assert resampled["urban_fraction"].shape == (30, 60)
    assert np.isfinite(resampled["urban_fraction"]).any()
    assert geo.boundary_utm is not None

    filled = fill_nan_nearest(np.array([[np.nan, 1.0], [np.nan, 3.0]]))
    assert np.isfinite(filled).all()


def test_compose_ndvi_uses_median_of_valid_scene_means(tmp_path: Path) -> None:
    shape = (2, 2)
    specs = [
        (0.4, 10.0, 10.0),
        (0.9, 3.0, 10.0),  # menos de 50% válido: cena ignorada na célula
        (0.6, 10.0, 10.0),
    ]
    paths: list[Path] = []
    for index, (mean, valid, total) in enumerate(specs):
        path = tmp_path / f"scene_{index}.npz"
        np.savez(
            path,
            ndvi_sum=np.full(shape, mean * valid, dtype=np.float32),
            valid_count=np.full(shape, valid, dtype=np.float32),
            total_count=np.full(shape, total, dtype=np.float32),
        )
        paths.append(path)
    ndvi, valid_fraction, stats = _compose_ndvi(paths, np.array([0.0, 250.0]), np.array([0.0, 250.0]), 250.0)
    np.testing.assert_allclose(ndvi, 0.5, atol=1e-6)
    np.testing.assert_allclose(valid_fraction, 2.0 / 3.0, atol=1e-4)
    assert len(stats) == 3


def test_uso_solo_category_mapping_covers_urban_forest_water() -> None:
    assert _uso_category_id({"grupo": "Áreas urbanizadas", "usoagregad": "Áreas residenciais"}) == 1
    assert _uso_category_id({"grupo": "Áreas não urbanizadas", "usoagregad": "Cobertura arbórea e arbustiva"}) == 2
    assert _uso_category_id({"grupo": "Áreas não urbanizadas", "usoagregad": "Cobertura gramíneo lenhosa"}) == 3
    assert _uso_category_id({"grupo": "Áreas não urbanizadas", "usoagregad": "Corpos hídricos"}) == 4
    assert _uso_category_id({"grupo": "Áreas não urbanizadas", "usoagregad": "Afloramentos rochosos e depósitos sedimentares"}) == 5
    assert _uso_category_id({"grupo": "Áreas não urbanizadas", "usoagregad": "Áreas sujeitas à inundação"}) == 6
