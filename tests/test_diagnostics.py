from __future__ import annotations

import numpy as np
import pytest

from ilhas_calor.config import Settings
from ilhas_calor.diagnostics import (
    compute_bairro_stats,
    compute_night_cooling,
    correlations_for_bairros,
    strata_for_grid,
)
from ilhas_calor.geo import assign_grid_to_bairros, build_grid_axes, load_geo_context


def test_strata_for_grid_computes_area_weighted_anomaly() -> None:
    inside = np.array([True, True, True, True, False])
    grid = np.array([30.0, 31.0, 28.0, 29.0, 99.0])
    anomaly = np.array([2.0, 1.0, -1.0, 0.0, 100.0])
    landcover = {
        "urban_fraction": np.array([1.0, 0.9, 0.1, 0.05, 1.0]),
        "tree_fraction": np.array([0.0, 0.0, 0.8, 0.9, 1.0]),
    }
    strata = strata_for_grid(inside, grid, anomaly, landcover, spacing_m=250.0)
    assert strata["high_urban"]["n_cells"] == 2
    assert strata["high_urban"]["mean_anomaly_c"] == pytest.approx(1.5)
    assert strata["high_urban"]["area_km2"] == pytest.approx(round(2 * 0.0625, 2))
    assert strata["high_tree"]["mean_anomaly_c"] == pytest.approx(-0.5)
    assert strata["low_tree"]["mean_anomaly_c"] == pytest.approx(1.5)


def test_correlations_ignore_missing_and_small_bairros() -> None:
    bairros = []
    for index in range(8):
        urban = index / 7.0
        bairros.append(
            {
                "name": f"B{index}",
                "area_km2": 1.0,
                "mean_anomaly_c": 2.0 * urban - 1.0,
                "urban_fraction": urban,
                "tree_fraction": 1.0 - urban,
                "ndvi_mean": 0.1 + 0.5 * (1.0 - urban),
                "mean_elevation_m": 50.0 + 10.0 * urban,
            }
        )
    bairros.append({"name": "Minúsculo", "area_km2": 0.1, "mean_anomaly_c": 50.0, "urban_fraction": 0.5})
    result = correlations_for_bairros(bairros)
    assert result["n_bairros"] == 8
    assert result["pearson"]["urban"] == pytest.approx(1.0, abs=1e-6)
    assert result["pearson"]["tree"] == pytest.approx(-1.0, abs=1e-6)
    assert result["pearson"]["ndvi"] == pytest.approx(-1.0, abs=1e-6)
    assert "partial_controlling_elevation" in result
    assert "sem teste de significância" in result["note"]


def test_compute_night_cooling_uses_afternoon_and_night_same_day() -> None:
    def entry(hour: int, label: str, a_anom: float, b_anom: float) -> dict:
        return {
            "local_date": "2026-12-27",
            "hour": hour,
            "label_time": label,
            "bairros": [
                {"name": "A", "mean_anomaly_c": a_anom, "mean_temp_c": 32.0 - 0.5 * hour},
                {"name": "B", "mean_anomaly_c": b_anom, "mean_temp_c": 29.0 - 0.4 * hour},
            ],
        }

    cooling = compute_night_cooling(
        [
            entry(16, "16:00", 2.0, 0.0),
            entry(17, "17:00", 1.6, 0.2),
            entry(21, "21:00", 0.6, 0.5),
            entry(22, "22:00", 0.4, 0.5),
        ]
    )
    assert cooling["available"] is True
    assert cooling["date"] == "2026-12-27"
    assert cooling["afternoon_hours"] == ["16:00", "17:00"]
    assert cooling["night_hours"] == ["21:00", "22:00"]
    # A: tarde 1.8, noite 0.5 → perde 1.3 °C de anomalia; B: 0.1 → 0.5 → -0.4 (retém calor).
    assert cooling["by_bairro"]["A"]["anomaly_drop_c"] == pytest.approx(1.3)
    assert cooling["by_bairro"]["B"]["anomaly_drop_c"] == pytest.approx(-0.4)
    assert cooling["by_bairro"]["A"]["temp_drop_c"] == pytest.approx(2.5)

    unavailable = compute_night_cooling([entry(16, "16:00", 2.0, 0.0)])
    assert unavailable["available"] is False
    assert "20–23 h" in unavailable["reason"]


def test_compute_bairro_stats_with_real_grid_and_landcover(settings: Settings) -> None:
    from ilhas_calor.landcover import landcover_for_grid, load_reference_landcover

    geo = load_geo_context(settings.reference_dir)
    xs, ys = build_grid_axes(geo.boundary_utm, 250.0)
    grid_x, grid_y = np.meshgrid(xs, ys)
    import shapely

    inside = shapely.contains_xy(geo.boundary_utm, grid_x, grid_y)
    assignment = assign_grid_to_bairros(geo, grid_x, grid_y, inside)
    grid = np.full(inside.shape, 30.0)
    anomaly = np.full(inside.shape, 0.5)
    elevation = np.zeros(inside.shape)
    landcover = landcover_for_grid(load_reference_landcover(settings), xs, ys)
    stats = compute_bairro_stats(assignment, inside, grid, anomaly, elevation, landcover, geo, 250.0)
    assert len(stats) == len(geo.bairros)
    assert all(item["mean_anomaly_c"] == pytest.approx(0.5) for item in stats)
    assert all(item["mean_temp_c"] == pytest.approx(30.0) for item in stats)
    assert sum(1 for item in stats if item["area_km2"] > 0) >= 150
    # Ordenação padrão: maior anomalia primeiro (empate mantém ordem alfabética).
    names = [item["name"] for item in stats]
    assert names == sorted(names)
