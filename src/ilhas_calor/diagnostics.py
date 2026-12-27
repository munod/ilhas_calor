"""Diagnóstico espacial por bairro: anomalia térmica × cobertura da terra.

Tudo aqui é descritivo. Correlações entre bairros servem para explicar o padrão
espacial do mapa; como bairros vizinhos não são amostras independentes, não
calculamos p-valores. A altitude é reportada e controlada por correlação parcial.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from scipy.stats import spearmanr

MIN_BAIRRO_AREA_KM2 = 0.5
AFTERNOON_HOURS = (15, 16, 17)
NIGHT_HOURS = (20, 21, 22, 23)


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None or not np.isfinite(value):
        return None
    return round(float(value), digits)


def _mean(values: np.ndarray) -> float | None:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return None
    return float(finite.mean())


def _pearson(a: np.ndarray, b: np.ndarray) -> float | None:
    mask = np.isfinite(a) & np.isfinite(b)
    if int(mask.sum()) < 4:
        return None
    xa, xb = a[mask], b[mask]
    if float(np.std(xa)) == 0 or float(np.std(xb)) == 0:
        return None
    return _round(float(np.corrcoef(xa, xb)[0, 1]), 3)


def _spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    mask = np.isfinite(a) & np.isfinite(b)
    if int(mask.sum()) < 4:
        return None
    xa, xb = a[mask], b[mask]
    if float(np.std(xa)) == 0 or float(np.std(xb)) == 0:
        return None
    result = spearmanr(xa, xb)
    return _round(float(result.statistic), 3)


def _partial(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> float | None:
    r_xy = _pearson(x, y)
    r_xz = _pearson(x, z)
    r_yz = _pearson(y, z)
    if r_xy is None or r_xz is None or r_yz is None:
        return None
    denominator = (1.0 - r_xz**2) * (1.0 - r_yz**2)
    if denominator <= 1e-12:
        return None
    value = (r_xy - r_xz * r_yz) / float(np.sqrt(denominator))
    return _round(float(np.clip(value, -1.0, 1.0)), 3)


def compute_bairro_stats(
    assignment: np.ndarray,
    inside_mask: np.ndarray,
    grid: np.ndarray,
    anomaly_grid: np.ndarray,
    elevation_grid: np.ndarray | None,
    landcover: dict[str, np.ndarray] | None,
    geo,
    spacing_m: float,
) -> list[dict]:
    """Estatísticas por bairro para um snapshot.

    ``assignment`` tem o índice do bairro para cada célula de ``inside_mask``
    (na ordem row-major), -1 quando não há bairro. Células de mesmo tamanho, de
    modo que médias simples já são médias ponderadas por área.
    """
    anomaly_values = anomaly_grid[inside_mask]
    temperature_values = grid[inside_mask]
    elevation_values = elevation_grid[inside_mask] if elevation_grid is not None else None
    n_bairros = len(geo.bairros)
    valid = assignment >= 0
    home = assignment[valid]
    counts = np.bincount(home, minlength=n_bairros).astype(float)
    cell_area_km2 = float(spacing_m * spacing_m) / 1_000_000.0

    def sum_by_bairro(arr: np.ndarray) -> np.ndarray:
        values = arr[valid].astype(float)
        finite = np.isfinite(values)
        sums = np.bincount(home[finite], weights=values[finite], minlength=n_bairros)
        return sums

    def mean_by_bairro(arr: np.ndarray | None) -> np.ndarray:
        if arr is None:
            return np.full(n_bairros, np.nan)
        values = arr[valid].astype(float)
        finite = np.isfinite(values)
        sums = np.bincount(home[finite], weights=values[finite], minlength=n_bairros)
        nums = np.bincount(home[finite], minlength=n_bairros).astype(float)
        return np.divide(sums, nums, out=np.full(n_bairros, np.nan), where=nums > 0)

    mean_anomaly = mean_by_bairro(anomaly_values)
    mean_temp = mean_by_bairro(temperature_values)
    mean_elev = mean_by_bairro(elevation_values)

    # Extremos de anomalia por bairro (para o popup / ranking).
    max_anomaly = np.full(n_bairros, np.nan)
    min_anomaly = np.full(n_bairros, np.nan)
    if valid.any():
        order = np.argsort(anomaly_values[valid])
        sorted_home = home[order]
        sorted_anom = anomaly_values[valid][order]
        firsts = np.full(n_bairros, -1, dtype=int)
        lasts = np.full(n_bairros, -1, dtype=int)
        for position, bairro in enumerate(sorted_home):
            if firsts[bairro] < 0:
                firsts[bairro] = position
            lasts[bairro] = position
        for bairro in range(n_bairros):
            if firsts[bairro] >= 0:
                min_anomaly[bairro] = sorted_anom[firsts[bairro]]
                max_anomaly[bairro] = sorted_anom[lasts[bairro]]

    landcover_means: dict[str, np.ndarray] = {}
    for key in (
        "urban_fraction",
        "tree_fraction",
        "herbaceous_fraction",
        "water_fraction",
        "ndvi_mean",
        "ndvi_valid_fraction",
        "wc_built_fraction",
        "wc_tree_fraction",
    ):
        value = landcover.get(key) if landcover else None
        landcover_means[key] = mean_by_bairro(value[inside_mask] if value is not None else None)

    out: list[dict] = []
    for index, (name, _geom) in enumerate(geo.bairros):
        count = int(counts[index])
        if count == 0:
            continue
        props = geo.bairro_properties[index] if index < len(geo.bairro_properties) else {}
        out.append(
            {
                "name": name,
                "region": props.get("rp") or props.get("regiao_adm"),
                "admin_region": props.get("regiao_adm"),
                "area_km2": round(count * cell_area_km2, 2),
                "cell_count": count,
                "mean_temp_c": _round(mean_temp[index], 2),
                "mean_anomaly_c": _round(mean_anomaly[index], 2),
                "min_anomaly_c": _round(min_anomaly[index], 2),
                "max_anomaly_c": _round(max_anomaly[index], 2),
                "mean_elevation_m": _round(mean_elev[index], 1),
                "urban_fraction": _round(landcover_means["urban_fraction"][index], 4),
                "tree_fraction": _round(landcover_means["tree_fraction"][index], 4),
                "herbaceous_fraction": _round(landcover_means["herbaceous_fraction"][index], 4),
                "water_fraction": _round(landcover_means["water_fraction"][index], 4),
                "ndvi_mean": _round(landcover_means["ndvi_mean"][index], 3),
                "ndvi_valid_fraction": _round(landcover_means["ndvi_valid_fraction"][index], 3),
                "wc_built_fraction": _round(landcover_means["wc_built_fraction"][index], 4),
                "wc_tree_fraction": _round(landcover_means["wc_tree_fraction"][index], 4),
            }
        )
    out.sort(key=lambda item: (-(item["mean_anomaly_c"] if item["mean_anomaly_c"] is not None else -999), item["name"]))
    return out


def _bairro_arrays(bairros: list[dict]) -> dict[str, np.ndarray]:
    eligible = [b for b in bairros if (b.get("area_km2") or 0) >= MIN_BAIRRO_AREA_KM2]
    keys = (
        "mean_anomaly_c",
        "urban_fraction",
        "tree_fraction",
        "ndvi_mean",
        "mean_elevation_m",
    )
    arrays: dict[str, np.ndarray] = {}
    for key in keys:
        arrays[key] = np.asarray(
            [np.nan if b.get(key) is None else float(b[key]) for b in eligible], dtype=float
        )
    arrays["_n"] = np.asarray([len(eligible)], dtype=float)
    return arrays


def correlations_for_bairros(bairros: list[dict]) -> dict:
    """Correlações descritivas entre anomalia e cobertura (entre bairros)."""
    arrays = _bairro_arrays(bairros)
    n = int(arrays["_n"][0])
    anomaly = arrays["mean_anomaly_c"]
    pairs = {
        "urban": arrays["urban_fraction"],
        "tree": arrays["tree_fraction"],
        "ndvi": arrays["ndvi_mean"],
        "elevation": arrays["mean_elevation_m"],
    }
    pearson = {key: _pearson(anomaly, values) for key, values in pairs.items()}
    spearman = {key: _spearman(anomaly, values) for key, values in pairs.items()}
    partial = {
        key: _partial(anomaly, pairs[key], arrays["mean_elevation_m"])
        for key in ("urban", "tree", "ndvi")
    }
    return {
        "n_bairros": n,
        "min_area_km2": MIN_BAIRRO_AREA_KM2,
        "pearson": pearson,
        "spearman": spearman,
        "partial_controlling_elevation": partial,
        "note": (
            "Correlações entre médias de bairros (área ≥ 0,5 km²). Bairros vizinhos não são "
            "amostras independentes; os valores descrevem o padrão espacial, sem teste de significância."
        ),
    }


def strata_for_grid(
    inside_mask: np.ndarray,
    grid: np.ndarray,
    anomaly_grid: np.ndarray,
    landcover: dict[str, np.ndarray] | None,
    spacing_m: float,
) -> dict:
    """Anomalia média por estrato de cobertura (células de 250 m dentro do município)."""
    cell_area_km2 = float(spacing_m * spacing_m) / 1_000_000.0
    anomaly = anomaly_grid[inside_mask]
    temperature = grid[inside_mask]
    out: dict[str, dict[str, Any]] = {}
    if landcover:
        definitions = (
            ("high_urban", "urban_fraction", "high", 0.8, "≥ 80% urbano"),
            ("low_urban", "urban_fraction", "low", 0.4, "< 40% urbano"),
            ("high_tree", "tree_fraction", "high", 0.5, "≥ 50% arbóreo"),
            ("low_tree", "tree_fraction", "low", 0.1, "< 10% arbóreo"),
        )
        for key, channel, side, threshold, label in definitions:
            values = landcover.get(channel)
            if values is None:
                out[key] = {"label": label, "area_km2": 0.0, "mean_anomaly_c": None, "mean_temp_c": None, "n_cells": 0}
                continue
            field = values[inside_mask]
            mask = np.isfinite(field) & (field >= threshold if side == "high" else field < threshold)
            n_cells = int(mask.sum())
            out[key] = {
                "label": label,
                "area_km2": round(n_cells * cell_area_km2, 2),
                "mean_anomaly_c": _round(_mean(anomaly[mask]), 2),
                "mean_temp_c": _round(_mean(temperature[mask]), 2),
                "n_cells": n_cells,
            }
    return out


def compute_night_cooling(entries: list[dict]) -> dict:
    """Perda de anomalia entre a tarde (15–17 h) e a noite (20–23 h) por bairro.

    ``entries`` deve conter, para cada snapshot, ``local_date`` (AAAA-MM-DD),
    ``hour``, ``label_time`` e ``bairros`` (lista de estatísticas). Usa o dia mais
    recente que tenha pelo menos um horário em cada janela.
    """
    by_date: dict[str, list[dict]] = {}
    for entry in entries:
        by_date.setdefault(str(entry["local_date"]), []).append(entry)

    chosen_date: str | None = None
    chosen_afternoon: list[dict] = []
    chosen_night: list[dict] = []
    for date_text in sorted(by_date, reverse=True):
        snaps = by_date[date_text]
        afternoon = [s for s in snaps if int(s["hour"]) in AFTERNOON_HOURS]
        night = [s for s in snaps if int(s["hour"]) in NIGHT_HOURS]
        if afternoon and night:
            chosen_date = date_text
            chosen_afternoon = sorted(afternoon, key=lambda s: (int(s["hour"]), s["label_time"]))
            chosen_night = sorted(night, key=lambda s: (int(s["hour"]), s["label_time"]))
            break

    if chosen_date is None:
        return {
            "available": False,
            "reason": "É necessário ao menos um snapshot entre 15–17 h e outro entre 20–23 h no mesmo dia.",
            "by_bairro": {},
        }

    def collect(snapshots: list[dict], field: str) -> dict[str, float]:
        values: dict[str, list[float]] = {}
        for snap in snapshots:
            for bairro in snap["bairros"]:
                value = bairro.get(field)
                if value is not None:
                    values.setdefault(bairro["name"], []).append(float(value))
        return {name: float(np.mean(vals)) for name, vals in values.items() if vals}

    afternoon_anomaly = collect(chosen_afternoon, "mean_anomaly_c")
    night_anomaly = collect(chosen_night, "mean_anomaly_c")
    afternoon_temp = collect(chosen_afternoon, "mean_temp_c")
    night_temp = collect(chosen_night, "mean_temp_c")
    by_bairro: dict[str, dict] = {}
    for name in sorted(set(afternoon_anomaly) & set(night_anomaly)):
        by_bairro[name] = {
            "afternoon_anomaly_c": _round(afternoon_anomaly[name], 2),
            "night_anomaly_c": _round(night_anomaly[name], 2),
            "anomaly_drop_c": _round(afternoon_anomaly[name] - night_anomaly[name], 2),
            "afternoon_temp_c": _round(afternoon_temp.get(name), 2),
            "night_temp_c": _round(night_temp.get(name), 2),
            "temp_drop_c": (
                _round(afternoon_temp[name] - night_temp[name], 2)
                if name in afternoon_temp and name in night_temp
                else None
            ),
        }
    return {
        "available": True,
        "date": chosen_date,
        "afternoon_hours": [snap["label_time"] for snap in chosen_afternoon],
        "night_hours": [snap["label_time"] for snap in chosen_night],
        "definition": (
            "anomaly_drop_c = anomalia média da tarde (15–17 h) − anomalia média da noite (20–23 h). "
            "Positivo indica que o bairro perde mais anomalia à noite (resfria relativamente mais rápido); "
            "negativo indica retenção de calor. temp_drop_c é a queda absoluta de temperatura."
        ),
        "by_bairro": by_bairro,
    }
