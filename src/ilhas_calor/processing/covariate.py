"""Covariável de cobertura da terra na interpolação (Regressão + IDW dos resíduos).

Modelo experimental, desligado por padrão:

    T(x) = α − Γ·z(x) + Σ β_k·f_k(x) + IDW(resíduos)(x)

As covariáveis f_k são padronizadas nas estações reais usadas no ajuste; β_k é
estimado por regressão ridge. A altitude continua com Γ vindo do modo de lapse.
O ajuste nunca usa sensores de demonstração. Sem estações suficientes, sinal
físico incoerente ou covariável sem contraste, o pipeline faz fallback para o
modelo apenas com altitude e IDW dos resíduos.
"""

from __future__ import annotations

import numpy as np

from ..config import (
    COVARIATE_MAX_EFFECT_C,
    COVARIATE_MIN_STD,
    COVARIATE_MODES,
    COVARIATE_RIDGE_LAMBDA,
    COVARIATE_SMOOTH_RADIUS_M,
)
from ..dem import bilinear_sample_grid
from .idw import idw_predict


class CovariateError(RuntimeError):
    """Falha controlada no ajuste/uso da covariável (dispara fallback)."""


def parse_covariate_mode(mode: str | None) -> tuple[str, ...]:
    """Converte off|urban|ndvi|both em lista de termos; erro claro para valor inválido."""
    normalized = str(mode or "off").strip().lower()
    if normalized not in COVARIATE_MODES:
        raise CovariateError(
            f"Modo de covariável inválido: {mode!r}. Use um de: {', '.join(COVARIATE_MODES)}."
        )
    if normalized == "off":
        return ()
    if normalized == "both":
        return ("urban", "ndvi")
    return (normalized,)


def smooth_disk(field: np.ndarray, spacing_m: float, radius_m: float = COVARIATE_SMOOTH_RADIUS_M) -> np.ndarray:
    """Média móvel em disco com raio em metros, ignorando NaN (borda normalizada)."""
    array = np.asarray(field, dtype=float)
    if array.ndim != 2:
        raise ValueError("smooth_disk espera um array 2D")
    radius_cells = int(np.ceil(radius_m / spacing_m))
    offsets = [
        (dy, dx)
        for dy in range(-radius_cells, radius_cells + 1)
        for dx in range(-radius_cells, radius_cells + 1)
        if np.hypot(dx * spacing_m, dy * spacing_m) <= radius_m + 1e-6
    ]
    height, width = array.shape
    total = np.zeros_like(array)
    count = np.zeros_like(array)
    for dy, dx in offsets:
        src_y = slice(max(0, -dy), height - max(0, dy))
        src_x = slice(max(0, -dx), width - max(0, dx))
        dst_y = slice(max(0, dy), height - max(0, -dy))
        dst_x = slice(max(0, dx), width - max(0, -dx))
        source = array[src_y, src_x]
        valid = np.isfinite(source)
        total[dst_y, dst_x] += np.where(valid, source, 0.0)
        count[dst_y, dst_x] += valid.astype(float)
    return np.divide(total, count, out=np.full_like(total, np.nan), where=count > 0)


def sample_fields(
    points_xy: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    fields: dict[str, np.ndarray],
    names: tuple[str, ...] | list[str],
) -> np.ndarray:
    """Amostra (bilinear) as covariáveis nos pontos; retorna shape (n_pontos, n_termos)."""
    points = np.asarray(points_xy, dtype=float).reshape(-1, 2)
    columns: list[np.ndarray] = []
    for name in names:
        grid = fields[name]
        values = bilinear_sample_grid(xs, ys, grid, points[:, 0], points[:, 1])
        columns.append(values)
    if not columns:
        return np.empty((points.shape[0], 0), dtype=float)
    return np.column_stack(columns)


def fit_covariate_model(
    y_reduced: np.ndarray,
    features: np.ndarray,
    names: tuple[str, ...] | list[str],
    *,
    ridge_lambda: float = COVARIATE_RIDGE_LAMBDA,
    min_std: dict[str, float] | None = None,
) -> dict:
    """Ajusta α + Σ β_k·z_k por ridge, com covariáveis padronizadas nas estações."""
    y = np.asarray(y_reduced, dtype=float).reshape(-1)
    x = np.asarray(features, dtype=float)
    if x.ndim == 1:
        x = x.reshape(-1, 1)
    if x.shape[0] != y.shape[0] or len(names) != x.shape[1]:
        raise CovariateError("Dimensões inconsistentes entre estações e covariáveis.")
    if x.shape[0] < 3:
        raise CovariateError("Poucas estações reais para ajustar a covariável.")
    if not np.isfinite(y).all() or not np.isfinite(x).all():
        raise CovariateError("Valores ausentes nas estações/covariáveis do ajuste.")
    min_std = COVARIATE_MIN_STD if min_std is None else min_std
    means = x.mean(axis=0)
    stds = x.std(axis=0)
    for index, name in enumerate(names):
        if not np.isfinite(stds[index]) or stds[index] < min_std.get(name, 1e-6):
            raise CovariateError(
                f"Covariável '{name}' sem contraste entre as estações (desvio {stds[index]:.3f})."
            )
    intercept = float(y.mean())
    standardized = (x - means) / stds
    gram = standardized.T @ standardized + float(ridge_lambda) * np.eye(standardized.shape[1])
    rhs = standardized.T @ (y - intercept)
    try:
        coefficients = np.linalg.solve(gram, rhs)
    except np.linalg.LinAlgError as exc:  # pragma: no cover - matriz ridge é definida positiva
        raise CovariateError("Não foi possível resolver a regressão ridge.") from exc
    fitted = intercept + standardized @ coefficients
    ss_res = float(np.sum((y - fitted) ** 2))
    ss_tot = float(np.sum((y - intercept) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else None
    terms = []
    for index, name in enumerate(names):
        terms.append(
            {
                "name": str(name),
                "mean": float(means[index]),
                "std": float(stds[index]),
                "coef_std": float(coefficients[index]),
                "coef_per_unit": float(coefficients[index] / stds[index]),
            }
        )
    return {
        "intercept": intercept,
        "terms": terms,
        "ridge_lambda": float(ridge_lambda),
        "n": int(x.shape[0]),
        "r2": None if r2 is None or not np.isfinite(r2) else round(r2, 4),
    }


def sign_problems(model: dict, signs: dict[str, int]) -> list[str]:
    """Lista de termos cujo sinal estimado contraria a expectativa física."""
    problems: list[str] = []
    for term in model["terms"]:
        expected = signs.get(term["name"], 0)
        if expected == 0:
            continue
        if term["coef_std"] * expected <= 0:
            direction = "≥ 0" if expected > 0 else "≤ 0"
            problems.append(f"coeficiente de {term['name']} com sinal incoerente (esperado {direction})")
    return problems


def effect_at(features: np.ndarray, model: dict, *, clip_c: float = COVARIATE_MAX_EFFECT_C) -> np.ndarray:
    """Componente das covariáveis (já padronizada) em pontos; limitada a ±clip_c."""
    x = np.asarray(features, dtype=float)
    if x.ndim == 1:
        x = x.reshape(1, -1)
    effect = np.zeros(x.shape[0], dtype=float)
    for index, term in enumerate(model["terms"]):
        effect += term["coef_std"] * (x[:, index] - term["mean"]) / term["std"]
    return np.clip(effect, -clip_c, clip_c)


def effect_grid(
    fields: dict[str, np.ndarray],
    model: dict,
    *,
    clip_c: float = COVARIATE_MAX_EFFECT_C,
) -> np.ndarray:
    """Campo 2D do componente das covariáveis, limitado a ±clip_c."""
    result: np.ndarray | None = None
    for term in model["terms"]:
        grid = fields[term["name"]]
        contribution = term["coef_std"] * (grid - term["mean"]) / term["std"]
        result = contribution if result is None else result + contribution
    if result is None:
        raise CovariateError("Modelo sem termos de covariável.")
    return np.clip(result, -clip_c, clip_c)


def loo_validation_covariate(
    station_xy: np.ndarray,
    station_z: np.ndarray,
    station_values: np.ndarray,
    station_features: np.ndarray,
    feature_names: tuple[str, ...] | list[str],
    real_mask: np.ndarray,
    *,
    power: float = 2.0,
    lapse_rate_c_per_km: float = 6.5,
    evaluate_indices: list[int] | None = None,
    ridge_lambda: float = COVARIATE_RIDGE_LAMBDA,
    clip_c: float = COVARIATE_MAX_EFFECT_C,
    min_std: dict[str, float] | None = None,
) -> dict:
    """LOO honesto do modelo com covariável: refaz o ajuste sem a estação avaliada.

    O ajuste de α e β usa apenas estações reais em treino (exclui demo); os
    resíduos são interpolados por IDW com todas as estações de treino, como no
    modelo atual.
    """
    stations = np.asarray(station_xy, dtype=float).reshape(-1, 2)
    elevations = np.asarray(station_z, dtype=float).reshape(-1)
    values = np.asarray(station_values, dtype=float).reshape(-1)
    features = np.asarray(station_features, dtype=float)
    real = np.asarray(real_mask, dtype=bool)
    count = len(values)
    indices = list(range(count)) if evaluate_indices is None else list(evaluate_indices)
    empty = {"n": len(indices), "mae_c": None, "rmse_c": None, "bias_c": None, "max_abs_error_c": None}
    if len(indices) < 2 or count < 3:
        return empty
    gamma = float(lapse_rate_c_per_km) / 1000.0
    reduced = values + gamma * elevations
    predictions = np.empty(len(indices), dtype=float)
    for position, index in enumerate(indices):
        train = np.ones(count, dtype=bool)
        train[index] = False
        real_train = train & real
        if int(real_train.sum()) < 3:
            return empty
        try:
            model = fit_covariate_model(
                reduced[real_train],
                features[real_train],
                feature_names,
                ridge_lambda=ridge_lambda,
                min_std=min_std,
            )
        except CovariateError:
            return empty
        alpha = model["intercept"]
        train_effect = effect_at(features[train], model, clip_c=clip_c)
        model_train = alpha - gamma * elevations[train] + train_effect
        residuals_train = values[train] - model_train
        held_effect = effect_at(features[index : index + 1], model, clip_c=clip_c)[0]
        model_held = alpha - gamma * elevations[index] + held_effect
        residual_held = idw_predict(stations[index : index + 1], stations[train], residuals_train, power=power)[0]
        predictions[position] = model_held + residual_held
    errors = predictions - values[indices]
    return {
        "n": len(indices),
        "mae_c": round(float(np.mean(np.abs(errors))), 2),
        "rmse_c": round(float(np.sqrt(np.mean(errors * errors))), 2),
        "bias_c": round(float(np.mean(errors)), 2),
        "max_abs_error_c": round(float(np.max(np.abs(errors))), 2),
    }


def smooth_covariates(
    fields: dict[str, np.ndarray],
    names: tuple[str, ...] | list[str],
    spacing_m: float,
    *,
    radius_m: float = COVARIATE_SMOOTH_RADIUS_M,
) -> dict[str, np.ndarray]:
    """Campos suavizados (buffer circular de ~500 m) para grade e estações."""
    return {name: smooth_disk(fields[name], spacing_m, radius_m) for name in names}
