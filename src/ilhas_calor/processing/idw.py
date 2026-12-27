"""IDW vetorizado com NumPy e distâncias espaciais com SciPy."""

from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

EXACT_HIT_M = 1e-6


def idw_predict(
    points_xy: np.ndarray,
    station_xy: np.ndarray,
    station_values: np.ndarray,
    power: float = 2.0,
) -> np.ndarray:
    """Interpola valores em `points_xy` (N, 2) a partir das estações (K, 2).

    Em pontos coincidentes com uma estação, devolve exatamente o valor observado.
    As distâncias devem estar na mesma unidade (aqui, metros em UTM).
    """
    points = np.asarray(points_xy, dtype=float).reshape(-1, 2)
    stations = np.asarray(station_xy, dtype=float).reshape(-1, 2)
    values = np.asarray(station_values, dtype=float).reshape(-1)
    if stations.shape[0] == 0:
        raise ValueError("IDW requer ao menos uma estação")
    if stations.shape[0] != values.shape[0]:
        raise ValueError("station_xy e station_values têm tamanhos diferentes")

    diff = points[:, None, :] - stations[None, :, :]
    distances = np.sqrt(np.sum(diff * diff, axis=2))
    nearest = np.argmin(distances, axis=1)
    nearest_distance = distances[np.arange(points.shape[0]), nearest]

    exact = nearest_distance < EXACT_HIT_M
    safe_distances = np.where(exact[:, None], 1.0, distances)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        weights = np.power(safe_distances, -power)
        numeric = weights @ values
        denominator = np.sum(weights, axis=1)
        result = numeric / denominator
    return np.where(exact, values[nearest], result)


def idw_grid(
    xs: np.ndarray,
    ys: np.ndarray,
    station_xy: np.ndarray,
    station_values: np.ndarray,
    power: float = 2.0,
) -> np.ndarray:
    """Grade 2D com shape (len(ys), len(xs)), compatível com contourpy."""
    grid_x, grid_y = np.meshgrid(np.asarray(xs, dtype=float), np.asarray(ys, dtype=float))
    points = np.column_stack([grid_x.ravel(), grid_y.ravel()])
    flat = idw_predict(points, station_xy, station_values, power=power)
    return flat.reshape(grid_x.shape)


def loo_validation(
    station_xy: np.ndarray,
    station_values: np.ndarray,
    power: float = 2.0,
    evaluate_indices: list[int] | None = None,
) -> dict:
    """Validação cruzada leave-one-out.

    Cada estação avaliada é prevista pelas demais. Quando `evaluate_indices` é
    informado, apenas essas estações entram nas métricas (por exemplo, somente
    as reais), embora todas as outras continuem ajudando na previsão.
    """
    stations = np.asarray(station_xy, dtype=float).reshape(-1, 2)
    values = np.asarray(station_values, dtype=float).reshape(-1)
    count = len(values)
    indices = list(range(count)) if evaluate_indices is None else list(evaluate_indices)
    if len(indices) < 2 or count < 3:
        return {"n": len(indices), "mae_c": None, "rmse_c": None, "bias_c": None, "max_abs_error_c": None}

    predictions = np.empty(len(indices), dtype=float)
    for position, index in enumerate(indices):
        mask = np.ones(count, dtype=bool)
        mask[index] = False
        if not mask.any():
            predictions[position] = values[index]
            continue
        predictions[position] = idw_predict(stations[index : index + 1], stations[mask], values[mask], power=power)[0]
    errors = predictions - values[indices]
    return {
        "n": len(indices),
        "mae_c": round(float(np.mean(np.abs(errors))), 2),
        "rmse_c": round(float(np.sqrt(np.mean(errors * errors))), 2),
        "bias_c": round(float(np.mean(errors)), 2),
        "max_abs_error_c": round(float(np.max(np.abs(errors))), 2),
    }


def loo_validation_lapse(
    station_xy: np.ndarray,
    station_z: np.ndarray,
    station_values: np.ndarray,
    power: float = 2.0,
    lapse_rate_c_per_km: float = 6.5,
    evaluate_indices: list[int] | None = None,
) -> dict:
    """LOO do modelo com correção altimétrica: S = T + Γz, IDW nos resíduos.

    Para cada estação avaliada, as demais são reduzidas ao nível do mar, a média
    e os resíduos são recalculados sem ela, e a previsão é reconstruída com a
    altitude da estação avaliada. Γ = 0 equivale ao IDW puro.
    """
    stations = np.asarray(station_xy, dtype=float).reshape(-1, 2)
    elevations = np.asarray(station_z, dtype=float).reshape(-1)
    values = np.asarray(station_values, dtype=float).reshape(-1)
    gamma = float(lapse_rate_c_per_km) / 1000.0
    count = len(values)
    indices = list(range(count)) if evaluate_indices is None else list(evaluate_indices)
    if len(indices) < 2 or count < 3:
        return {"n": len(indices), "mae_c": None, "rmse_c": None, "bias_c": None, "max_abs_error_c": None}
    if gamma <= 0:
        return loo_validation(stations, values, power=power, evaluate_indices=indices)

    predictions = np.empty(len(indices), dtype=float)
    for position, index in enumerate(indices):
        mask = np.ones(count, dtype=bool)
        mask[index] = False
        reduced = values[mask] + gamma * elevations[mask]
        mean_reduced = float(reduced.mean())
        residuals = reduced - mean_reduced
        predicted_residual = idw_predict(
            stations[index : index + 1], stations[mask], residuals, power=power
        )[0]
        predictions[position] = mean_reduced - gamma * elevations[index] + predicted_residual
    errors = predictions - values[indices]
    return {
        "n": len(indices),
        "mae_c": round(float(np.mean(np.abs(errors))), 2),
        "rmse_c": round(float(np.sqrt(np.mean(errors * errors))), 2),
        "bias_c": round(float(np.mean(errors)), 2),
        "max_abs_error_c": round(float(np.max(np.abs(errors))), 2),
    }


def nearest_distance_km(points_xy: np.ndarray, station_xy: np.ndarray) -> np.ndarray:
    tree = cKDTree(np.asarray(station_xy, dtype=float).reshape(-1, 2))
    distances, _ = tree.query(np.asarray(points_xy, dtype=float).reshape(-1, 2), k=1)
    return distances / 1000.0
