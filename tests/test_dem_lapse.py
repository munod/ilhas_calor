from __future__ import annotations

import numpy as np
import pytest

from ilhas_calor.config import Settings
from ilhas_calor.dem import elevation_for_points, load_reference_dem
from ilhas_calor.geo import TO_UTM
from ilhas_calor.pipeline import _lapse_adjusted_grid
from ilhas_calor.processing.idw import idw_grid, loo_validation, loo_validation_lapse


def _utm(lon: float, lat: float) -> tuple[float, float]:
    x, y = TO_UTM.transform(lon, lat)
    return float(x), float(y)


def test_dem_reference_is_loaded_and_samples_tijuca_vs_lowland(settings: Settings) -> None:
    dem = load_reference_dem(settings)
    assert dem.spacing_m == 250.0
    assert dem.elevation_m.shape == (len(dem.ys), len(dem.xs))
    assert float(dem.elevation_m.max()) > 800.0  # maciços da Tijuca/Pedra Branca
    assert float(dem.elevation_m.min()) >= 0.0
    assert "S23W044" in dem.metadata["tiles"]

    alto = _utm(-43.27833, -22.96583)  # Alto da Boa Vista (~350 m)
    riocentro = _utm(-43.40508, -22.98129)  # Barra/Riocentro (baixada)
    values = elevation_for_points(dem, np.array([alto, riocentro]))
    assert 300.0 <= values[0] <= 420.0
    assert values[1] < 30.0
    assert values[0] - values[1] > 300.0


def test_lapse_adjusted_grid_recovers_station_values_and_cools_high_ground() -> None:
    xs = np.array([0.0, 1000.0, 2000.0])
    ys = np.array([0.0, 1000.0])
    stations = np.array([[0.0, 0.0], [1000.0, 0.0], [2000.0, 0.0]])
    temperatures = np.array([30.0, 30.0, 24.0])
    station_z = np.array([0.0, 0.0, 1000.0])
    # Na linha y=0 estão as três estações (z = 0, 0, 1000 m). Na linha y=1000,
    # o ponto central fica a 500 m de altitude, entre a baixada e o topo.
    elevation_grid = np.array([[0.0, 0.0, 1000.0], [0.0, 500.0, 1000.0]])

    adjusted = _lapse_adjusted_grid(xs, ys, stations, temperatures, station_z, elevation_grid, 2.0, 6.5)
    # Em cada estação o valor observado é recuperado exatamente.
    np.testing.assert_allclose(adjusted[0, [0, 1, 2]], temperatures, atol=1e-9)
    # A meia encosta (500 m), a temperatura é menor que na baixada e maior que no topo.
    assert adjusted[1, 1] < adjusted[0, 0]
    assert adjusted[1, 1] > adjusted[0, 2]

    # Com Γ = 0 o resultado é o IDW puro (que não sabe da altitude).
    plain = _lapse_adjusted_grid(xs, ys, stations, temperatures, station_z, elevation_grid, 2.0, 0.0)
    np.testing.assert_allclose(plain, idw_grid(xs, ys, stations, temperatures, 2.0))
    assert plain[1, 1] > adjusted[1, 1]


def test_loo_with_lapse_beats_pure_idw_on_elevation_driven_gradient() -> None:
    stations = np.array([[0.0, 0.0], [1000.0, 0.0], [2000.0, 0.0], [3000.0, 0.0], [4000.0, 0.0]])
    elevations = np.array([0.0, 100.0, 500.0, 800.0, 1000.0])
    # Sinal quase perfeitamente explicado pelo lapse padrão (6,5 °C/km).
    temperatures = 32.0 - 0.0065 * elevations + np.array([0.1, -0.1, 0.05, -0.05, 0.0])
    baseline = loo_validation(stations, temperatures, power=2.0)
    adjusted = loo_validation_lapse(stations, elevations, temperatures, power=2.0, lapse_rate_c_per_km=6.5)
    assert adjusted["mae_c"] is not None and baseline["mae_c"] is not None
    assert adjusted["mae_c"] < baseline["mae_c"]
    assert adjusted["mae_c"] < 0.25


def test_lapse_validation_with_zero_gamma_matches_pure_idw() -> None:
    stations = np.array([[0.0, 0.0], [1000.0, 0.0], [0.0, 1000.0]])
    elevations = np.array([0.0, 100.0, 200.0])
    temperatures = np.array([30.0, 29.0, 28.5])
    baseline = loo_validation(stations, temperatures, power=2.0)
    zero = loo_validation_lapse(stations, elevations, temperatures, power=2.0, lapse_rate_c_per_km=0.0)
    assert zero == baseline


def test_loo_requires_two_evaluated_stations() -> None:
    stations = np.array([[0.0, 0.0], [1000.0, 0.0], [0.0, 1000.0]])
    metrics = loo_validation_lapse(
        stations, np.array([0.0, 10.0, 20.0]), np.array([30.0, 29.0, 28.0]), evaluate_indices=[0]
    )
    assert metrics["n"] == 1
    assert metrics["mae_c"] is None


def test_fixed_gamma_zero_disables_lapse_in_pipeline(settings: Settings) -> None:
    from conftest import alerta_page_html

    from ilhas_calor.pipeline import BuildOptions, build_snapshots

    cache_dir = settings.raw_dir / "alerta" / "20261227"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for station_id, temperature in (("19", "32,0"), ("20", "29,5"), ("22", "28,2")):
        html = alerta_page_html([("27/12/2026", "16:00:00", temperature, "75")])
        (cache_dir / f"{station_id}.html").write_text(html, encoding="utf-8")

    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=False, use_open_meteo=False, lapse_rate_c_per_km=0.0),
    )
    latest = manifest["snapshots"][-1]
    assert manifest["elevation"]["enabled"] is False
    assert latest["lapse_rate_c_per_km"] == 0.0
    assert latest["elevation_adjusted"] is False
    assert latest["validation"]["elevation_adjusted"] is False
    # Sem lapse, o IDW puro não extrapola além do mínimo observado nas estações.
    assert latest["surface_min_c"] == pytest.approx(latest["station_min_c"], abs=0.2)
