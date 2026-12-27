from __future__ import annotations

import numpy as np
import pytest
from conftest import alerta_page_html

from ilhas_calor.config import Settings
from ilhas_calor.dem import elevation_for_points, load_reference_dem
from ilhas_calor.geo import TO_WGS84, assign_grid_to_bairros, build_grid_axes, load_geo_context
from ilhas_calor.landcover import fill_nan_nearest, landcover_for_grid, load_reference_landcover
from ilhas_calor.pipeline import BuildOptions, build_snapshots
from ilhas_calor.processing.covariate import (
    CovariateError,
    effect_at,
    fit_covariate_model,
    loo_validation_covariate,
    parse_covariate_mode,
    sign_problems,
    smooth_disk,
)
from ilhas_calor.processing.idw import loo_validation_lapse


def test_parse_covariate_mode() -> None:
    assert parse_covariate_mode("off") == ()
    assert parse_covariate_mode(None) == ()
    assert parse_covariate_mode("urban") == ("urban",)
    assert parse_covariate_mode("ndvi") == ("ndvi",)
    assert parse_covariate_mode("both") == ("urban", "ndvi")
    with pytest.raises(CovariateError):
        parse_covariate_mode("altitude")


def test_smooth_disk_ignores_nan_and_uses_radius() -> None:
    field = np.full((3, 4), np.nan)
    field[1, 0] = 2.0
    field[2, 0] = 4.0

    small = smooth_disk(field, spacing_m=250.0, radius_m=250.0)
    # (1,1) vê (1,0)=2 e (2,1)=NaN → média 2; (1,2) não vê nenhum valor válido.
    assert small[1, 1] == pytest.approx(2.0)
    assert np.isnan(small[1, 2])

    big = smooth_disk(field, spacing_m=250.0, radius_m=750.0)
    # Com raio 750 m, (1,2) vê (1,0)=2 (distância 500 m) e (2,0)=4 (distância √2·250 m).
    assert big[1, 2] == pytest.approx(3.0)


def test_fit_covariate_model_recovers_positive_urban_effect_and_checks_sign() -> None:
    rng = np.random.default_rng(42)
    urban = np.linspace(0.05, 0.95, 12)
    y_reduced = 30.0 + 3.0 * urban + rng.normal(0, 0.05, 12)
    model = fit_covariate_model(y_reduced, urban.reshape(-1, 1), ("urban",), ridge_lambda=0.0)
    assert model["terms"][0]["coef_per_unit"] == pytest.approx(3.0, abs=0.2)
    assert model["terms"][0]["coef_std"] > 0
    assert model["r2"] > 0.98
    assert sign_problems(model, {"urban": 1, "ndvi": -1}) == []
    assert sign_problems(model, {"urban": -1})  # forçando sinal oposto

    with pytest.raises(CovariateError):
        fit_covariate_model(y_reduced, np.full((12, 1), 0.5), ("urban",))


def test_effect_is_clipped_and_loo_covariate_beats_elevation_only() -> None:
    stations = np.column_stack([np.arange(10, dtype=float) * 1000.0, np.zeros(10)])
    elevations = np.zeros(10)
    urban = np.array([0.0, 1.0] * 5)
    temperatures = 30.0 + 4.0 * urban
    features = urban.reshape(-1, 1)
    real_mask = np.ones(10, dtype=bool)

    cov = loo_validation_covariate(
        stations,
        elevations,
        temperatures,
        features,
        ("urban",),
        real_mask,
        power=2.0,
        lapse_rate_c_per_km=6.5,
        evaluate_indices=list(range(10)),
    )
    elevation_only = loo_validation_lapse(
        stations, elevations, temperatures, power=2.0, lapse_rate_c_per_km=6.5, evaluate_indices=list(range(10))
    )
    assert cov["mae_c"] is not None and cov["mae_c"] < 0.6
    assert elevation_only["mae_c"] is not None and cov["mae_c"] < elevation_only["mae_c"]

    model = fit_covariate_model(temperatures, features, ("urban",), ridge_lambda=0.0)
    clipped = effect_at(np.array([[0.0], [1.0], [100.0]]), model, clip_c=2.0)
    assert clipped[0] == pytest.approx(-2.0)
    assert clipped[2] == pytest.approx(2.0)
    # Sem estações reais suficientes numa dobra, o LOO devolve métricas nulas.
    thin = loo_validation_covariate(
        stations[:3],
        elevations[:3],
        temperatures[:3],
        features[:3],
        ("urban",),
        np.array([True, False, False]),
        evaluate_indices=[0, 1],
    )
    assert thin["mae_c"] is None


def test_pipeline_covariate_is_active_with_enough_real_stations_and_falls_back_otherwise(settings: Settings) -> None:
    # Caso 1: só 3 estações reais → fallback registrado.
    cache_dir = settings.raw_dir / "alerta" / "20261227"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for station_id, temperature in (("19", "32,0"), ("20", "29,5"), ("22", "28,2")):
        html = alerta_page_html([("27/12/2026", "16:00:00", temperature, "75")])
        (cache_dir / f"{station_id}.html").write_text(html, encoding="utf-8")
    fallback = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False, covariate_mode="urban"),
    )
    latest = fallback["snapshots"][-1]
    assert latest["covariate"]["active"] is False
    assert "mínimo 8" in (latest["covariate"]["reason"] or "")
    assert latest["validation"]["covariate_adjusted"] is False
    assert fallback["covariate"]["active_snapshots"] == 0
    assert fallback["interpolation"]["method"] == "IDW + lapse rate"

    # Caso 2: 9 sensores próprios em células com contraste de cobertura urbana.
    reference = load_reference_landcover(settings)
    geo = load_geo_context(settings.reference_dir)
    xs, ys = build_grid_axes(geo.boundary_utm, 250.0)
    grid_x, grid_y = np.meshgrid(xs, ys)
    inside = assign_grid_to_bairros(geo, grid_x, grid_y, np.ones_like(grid_x, dtype=bool)) >= 0
    fields = landcover_for_grid(reference, xs, ys)
    urban_smooth = smooth_disk(fill_nan_nearest(fields["urban_fraction"]), 250.0, 500.0)
    flat_urban = urban_smooth.ravel()
    flat_inside = inside.ravel()
    high_candidates = np.where(flat_inside & (flat_urban >= 0.9))[0]
    low_candidates = np.where(flat_inside & (flat_urban <= 0.1))[0]
    high_idx = high_candidates[np.linspace(0, len(high_candidates) - 1, 5).astype(int)]
    low_idx = low_candidates[np.linspace(0, len(low_candidates) - 1, 5).astype(int)]
    idx = np.concatenate([high_idx, low_idx])
    assert len(idx) == 10
    lon, lat = TO_WGS84.transform(grid_x.ravel()[idx], grid_y.ravel()[idx])
    dem = load_reference_dem(settings)
    station_xy = np.column_stack([grid_x.ravel()[idx], grid_y.ravel()[idx]])
    station_z = elevation_for_points(dem, station_xy)
    u = flat_urban[idx]
    temperatures = 30.0 - 6.5 * station_z / 1000.0 + 3.0 * u
    rows = ["station_id,name,latitude,longitude,observed_at,temperature_c,humidity_pct"]
    for number in range(10):
        rows.append(
            f"cov-{number:02d},Cov {number},{lat[number]:.6f},{lon[number]:.6f},"
            f"2026-12-27T16:00:00-03:00,{temperatures[number]:.2f},60"
        )
    settings.sensors_file.write_text("\n".join(rows) + "\n", encoding="utf-8")

    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=False, use_open_meteo=False, covariate_mode="urban"),
    )
    latest = manifest["snapshots"][-1]
    assert latest["label_time"] == "16:00"
    assert latest["city_real_station_count"] == 13  # 3 do Alerta Rio + 10 sensores próprios
    assert latest["covariate"]["active"] is True
    assert latest["covariate"]["terms"][0]["name"] == "urban"
    assert latest["covariate"]["terms"][0]["coef_per_unit"] > 0
    assert latest["validation"]["covariate_adjusted"] is True
    assert latest["validation"]["covariate_mae_c"] is not None
    assert manifest["covariate"]["active_snapshots"] == 1
    assert "covariável" in manifest["interpolation"]["method"]
    assert manifest["landcover"]["available"] is True
