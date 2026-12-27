from __future__ import annotations

import numpy as np
import pytest

from ilhas_calor.processing.idw import (
    idw_grid,
    idw_predict,
    loo_validation,
    nearest_distance_km,
)


def test_idw_exact_at_station_and_inverse_distance_weights() -> None:
    stations = np.array([[0.0, 0.0], [3.0, 0.0]])
    values = np.array([20.0, 30.0])

    at_stations = idw_predict(stations, stations, values, power=2.0)
    np.testing.assert_allclose(at_stations, [20.0, 30.0])

    # Em x=1: pesos 1/1² e 1/2² => (20*1 + 30*0.25) / 1.25 = 22
    midpoint = idw_predict(np.array([[1.0, 0.0]]), stations, values, power=2.0)
    assert midpoint[0] == pytest.approx(22.0)

    # p maior dá mais peso à estação mais próxima.
    p4 = idw_predict(np.array([[1.0, 0.0]]), stations, values, power=4.0)
    assert p4[0] == pytest.approx((20.0 + 30.0 / 16.0) / (1.0 + 1.0 / 16.0))


def test_idw_grid_shape_and_bounds_are_convex_combination() -> None:
    xs = np.linspace(0.0, 10.0, 11)
    ys = np.linspace(0.0, 5.0, 6)
    stations = np.array([[2.0, 2.0], [8.0, 2.0], [5.0, 4.0]])
    values = np.array([25.0, 31.0, 28.0])
    grid = idw_grid(xs, ys, stations, values, power=2.0)
    assert grid.shape == (6, 11)
    assert grid.min() >= values.min() - 1e-9
    assert grid.max() <= values.max() + 1e-9
    assert np.isfinite(grid).all()


def test_loo_validation_reports_errors_for_evaluated_subset() -> None:
    stations = np.array([[0.0, 0.0], [10.0, 0.0], [0.0, 10.0], [100.0, 100.0]])
    values = np.array([20.0, 24.0, 22.0, 35.0])
    metrics = loo_validation(stations, values, power=2.0)
    assert metrics["n"] == 4
    assert metrics["mae_c"] is not None and metrics["mae_c"] > 0

    real_only = loo_validation(stations, values, power=2.0, evaluate_indices=[0, 1, 2])
    assert real_only["n"] == 3
    assert real_only["mae_c"] is not None
    assert real_only["mae_c"] < metrics["mae_c"]
    assert loo_validation(stations, values, evaluate_indices=[0])["mae_c"] is None


def test_nearest_distance_in_km() -> None:
    stations = np.array([[0.0, 0.0]])
    distances = nearest_distance_km(np.array([[3000.0, 4000.0], [0.0, 0.0]]), stations)
    np.testing.assert_allclose(distances, [5.0, 0.0])
