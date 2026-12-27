"""Pipeline completo: fontes -> sincronização -> IDW com lapse -> faixas -> manifesto."""

from __future__ import annotations

import fcntl
import logging
import os
import re
import shutil
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import orjson
import shapely

from .config import (
    ANOMALY_THRESHOLDS,
    BAND_THRESHOLDS,
    COVARIATE_CHANNELS,
    COVARIATE_LABELS,
    COVARIATE_MAX_EFFECT_C,
    COVARIATE_MIN_CITY_REAL_STATIONS,
    COVARIATE_MIN_REAL_STATIONS,
    COVARIATE_MIN_STD,
    COVARIATE_RIDGE_LAMBDA,
    COVARIATE_SIGNS,
    DEM_ATTRIBUTION,
    EARTH_SEARCH_SENTINEL2_COLLECTION,
    MAPBIOMAS_BRASIL_C10_URL,
    PLANETARY_COMPUTER_LANDSAT_COLLECTION,
    SOUNDING_APPLY_WINDOW_HOURS,
    USO_SOLO_2019_URL,
    WORLDCOVER_2021_URL,
    Settings,
    anomaly_bands_spec,
    bands_spec,
)
from .dem import (
    DemError,
    DemReference,
    elevation_for_grid,
    elevation_for_points,
    load_reference_dem,
)
from .diagnostics import (
    compute_bairro_stats,
    compute_night_cooling,
    correlations_for_bairros,
    strata_for_grid,
)
from .geo import CRS_UTM, TO_UTM, GeoContext, assign_grid_to_bairros, build_grid_axes, load_geo_context
from .landcover import (
    LandcoverError,
    LandcoverReference,
    fill_nan_nearest,
    landcover_for_grid,
    load_landcover_summary,
    load_reference_landcover,
)
from .logging_setup import settings_redactor
from .models import Observation, observation_to_properties
from .processing.contours import contour_bands, geometry_to_feature
from .processing.covariate import (
    CovariateError,
    effect_at,
    effect_grid,
    fit_covariate_model,
    loo_validation_covariate,
    parse_covariate_mode,
    sample_fields,
    sign_problems,
    smooth_covariates,
)
from .processing.idw import (
    idw_grid,
    loo_validation,
    loo_validation_lapse,
    nearest_distance_km,
)
from .processing.qc import sanitize_observation
from .sources.alerta import AlertaFetchResult, fetch_alerta_observations
from .sources.demo_sensors import generate_demo_observations
from .sources.inmet import InmetFetchResult, fetch_inmet_observations
from .sources.open_meteo import OpenMeteoResult, fetch_open_meteo_context
from .sources.redemet import (
    BulletinFetchResult,
    MetarFetchResult,
    fetch_aerodrome_bulletins,
    fetch_metar_observations,
)
from .sources.sensors import SensorFetchResult, load_sensor_observations
from .sources.stations import label_for
from .sources.temp_sounding import SoundingResult, fetch_sounding
from .timeutil import (
    LOCAL_TZ,
    floor_hour,
    local_iso,
    minutes_apart,
    snapshot_time_id,
    to_local,
    to_utc,
)

logger = logging.getLogger(__name__)

SNAPSHOT_ID_RE = re.compile(r"^\d{8}T\d{4}$")

# Sensores sintéticos preenchem a malha até este total de pontos NO MUNICÍPIO.
DEMO_FILL_TARGET = 12

# Fontes horárias (INMET/METAR): defasagem máxima aceita em relação à referência.
HOURLY_MAX_LAG_FULL_MINUTES = 75
HOURLY_MAX_LAG_LATEST_MINUTES = 20

SOURCES = [
    {
        "id": "alerta_rio",
        "name": "Alerta Rio / Geo-Rio",
        "url": "https://websempre.rio.rj.gov.br/estacoes/",
        "detail_url": "https://websempre.rio.rj.gov.br/dados/meteorologicos/{id}/",
        "license": "Dados públicos da Prefeitura do Rio de Janeiro",
        "note": "Temperatura do ar a cada 15 min nas estações meteorológicas; coordenadas do FeatureServer Estacoes_AlertaRio.",
    },
    {
        "id": "redemet",
        "name": "REDEMET / DECEA — METAR e SPECI",
        "url": "https://ajuda.decea.mil.br/artigos/api-redemet-o-que-e",
        "license": "API oficial REDEMET (requer cadastro e api_key)",
        "note": "Mensagens METAR/SPECI horárias dos 5 aeródromos do Rio (temperatura inteira em °C, ponto de orvalho, QNH, vento, visibilidade e tempo significativo). Usada quando REDEMET_API_KEY está configurada.",
    },
    {
        "id": "redemet_taf",
        "name": "REDEMET — Aeródromos Status / TAF e avisos",
        "url": "https://ajuda.decea.mil.br/artigos/api-redemet-aerodromos-status",
        "license": "API oficial REDEMET (requer cadastro e api_key)",
        "note": "Uma chamada para os 5 aeródromos retorna METAR, TAF vigente (máxima/mínima previstas TX/TN), categoria operacional e avisos. TAF é previsão, não medição.",
    },
    {
        "id": "redemet_temp",
        "name": "REDEMET — Sondagem TEMP (Galeão 83746)",
        "url": "https://ajuda.decea.mil.br/artigos/api-redemet-mensagem-temp",
        "license": "API oficial REDEMET (requer cadastro e api_key)",
        "note": "Sondagem vertical 00Z/12Z decodificada (TTAA/TTBB): perfil de temperatura, gradiente superfície–850 hPa e detecção de inversão. Diagnóstico e modo experimental de lapse.",
    },
    {
        "id": "metar_noaa",
        "name": "Aviation Weather Center (NOAA) — METAR",
        "url": "https://aviationweather.gov/data/api/",
        "license": "Dados públicos do governo dos EUA (NOAA/NWS)",
        "note": "Fallback público sem chave para as mesmas mensagens METAR/SPECI dos aeródromos. Não é a API REDEMET.",
    },
    {
        "id": "inmet",
        "name": "INMET — estações automáticas",
        "url": "https://tempo.inmet.gov.br/TabelaEstacoes/",
        "detail_url": "https://apitempo.inmet.gov.br/estacoes/T",
        "license": "Dados públicos do INMET",
        "note": "Catálogo público; observações horárias (TEM_INS, UTC) mediante token INMET_TOKEN. 4 estações no município + A603 (Xerém) e A601 (Seropédica) como apoio de borda.",
    },
    {
        "id": "open_meteo",
        "name": "Open-Meteo — modelo de referência",
        "url": "https://open-meteo.com/",
        "license": "CC BY 4.0 (uso não comercial gratuito)",
        "note": "Série horária do modelo para o Centro; exibida apenas como referência, fora do IDW.",
    },
    {
        "id": "srtm",
        "name": "SRTM / Skadi Terrain Tiles — elevação",
        "url": "https://registry.opendata.aws/terrain-tiles/",
        "license": "Dados abertos (SRTM / Mapzen Skadi via AWS Open Data)",
        "note": "DEM de 1 arco-segundo amostrado em grade de 250 m; usado na correção altimétrica (lapse rate) antes do IDW.",
    },
    {
        "id": "data_rio",
        "name": "data.rio / ArcGIS — limites",
        "url": "https://www.data.rio/",
        "license": "CC BY 4.0",
        "note": "Limite municipal e bairros (Limites administrativos, camadas 0 e 4).",
    },
    {
        "id": "uso_solo_2019",
        "name": "data.rio / IPP — Uso do Solo 2019 (1:10.000)",
        "url": USO_SOLO_2019_URL,
        "license": "Dados públicos da Prefeitura do Rio de Janeiro (data.rio / IPP)",
        "note": "Polígonos de uso e cobertura da terra agregados em frações por célula de 250 m (urbano, arbóreo, herbáceo, água, solo exposto, outros). Fonte principal da covariável de cobertura.",
    },
    {
        "id": "worldcover_2021",
        "name": "ESA WorldCover 2021 v200 (10 m)",
        "url": WORLDCOVER_2021_URL,
        "license": "CC BY 4.0 (ESA WorldCover)",
        "note": "Cobertura global de 2021 usada como conferência independente do uso do solo municipal e fallback das frações de cobertura.",
    },
    {
        "id": "sentinel2_ndvi",
        "name": "Sentinel-2 L2A — NDVI (Copernicus / Earth Search AWS)",
        "url": EARTH_SEARCH_SENTINEL2_COLLECTION,
        "license": "Copernicus Sentinel Data Terms (acesso aberto via Earth Search / AWS)",
        "note": "NDVI (B04/B08, 20 m) por mediana de cenas de 12 meses com máscara SCL; representa o vigor da vegetação e diferencia arborização urbana.",
    },
    {
        "id": "mapbiomas",
        "name": "MapBiomas Brasil — Cobertura e Uso da Terra (C10)",
        "url": MAPBIOMAS_BRASIL_C10_URL,
        "license": "CC BY 4.0 (MapBiomas)",
        "note": "Candidato inicial; o bucket público respondeu HTTP 403 para acesso anônimo em 27/12/2026 e não foi usado nesta versão. Ver docs/FONTES.md.",
    },
    {
        "id": "landsat_lst",
        "name": "Landsat 8/9 Collection 2 — LST (USGS / Planetary Computer)",
        "url": PLANETARY_COMPUTER_LANDSAT_COLLECTION,
        "license": "Dados públicos USGS (Landsat Collection 2 Level-2)",
        "note": "Temperatura de superfície (ST_B10, 30 m) de cenas de verão sem nuvens, agregada à grade de 250 m para validação espacial independente (não entra no IDW).",
    },
]

DISCLAIMER = (
    "A superfície é uma estimativa interpolada por IDW com correção altimétrica a partir de estações pontuais. "
    "Ela suaviza brisa marinha e efeitos locais e não substitui medições em escala de bairro."
)

ANOMALY_DESCRIPTION = (
    "Desvio em relação à média da superfície interpolada sobre a área do município "
    "(células de igual área dentro do limite municipal). A anomalia média da cidade é zero por construção."
)


class BuildError(RuntimeError):
    """Erro de construção com mensagem adequada para o usuário."""


@dataclass
class BuildOptions:
    offline: bool = False
    demo_sensors: bool = True
    use_open_meteo: bool = True
    force_refresh: bool = False
    grid_spacing_m: float | None = None
    power: float | None = None
    lapse_rate_c_per_km: float | None = None
    lapse_mode: str | None = None
    covariate_mode: str | None = None
    extra_warnings: list[str] = field(default_factory=list)


@contextmanager
def _build_lock(data_dir: Path):
    """Serializa builds no mesmo data_dir (CLI, testes e refresh do servidor)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    lock_path = data_dir / ".build.lock"
    with lock_path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _write_json(path: Path, data: object, *, indent: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    option = orjson.OPT_INDENT_2 if indent else 0
    path.write_bytes(orjson.dumps(data, option=option))


def _local_date_bounds(observations: list[Observation]) -> tuple:
    dates = sorted(to_local(obs.observed_at).date() for obs in observations)
    return dates[0], dates[-1]


def _assign_sensor_observations(
    sensors: list[Observation],
    reference_times: list[datetime],
    window_minutes: int,
) -> dict[datetime, list[Observation]]:
    """Para cada horário de referência, escolhe a leitura mais próxima de cada sensor."""
    by_ref: dict[datetime, list[Observation]] = {ref: [] for ref in reference_times}
    for obs in sensors:
        best_ref: datetime | None = None
        best_gap = float("inf")
        for ref in reference_times:
            gap = minutes_apart(obs.observed_at, ref)
            if gap <= window_minutes and gap < best_gap:
                best_ref, best_gap = ref, gap
        if best_ref is not None:
            by_ref[best_ref].append(obs)
    return by_ref


def _select_demo_observations(
    real_observations: list[Observation],
    candidates: list[Observation],
    needed: int,
) -> list[Observation]:
    """Escolhe os sensores sintéticos mais distantes das observações reais."""
    if needed <= 0 or not candidates:
        return []
    needed = min(needed, len(candidates))
    demo_lon = np.asarray([obs.station.longitude for obs in candidates], dtype=float)
    demo_lat = np.asarray([obs.station.latitude for obs in candidates], dtype=float)
    demo_x, demo_y = TO_UTM.transform(demo_lon, demo_lat)
    demo_xy = np.column_stack([demo_x, demo_y])
    if real_observations:
        real_lon = np.asarray([obs.station.longitude for obs in real_observations], dtype=float)
        real_lat = np.asarray([obs.station.latitude for obs in real_observations], dtype=float)
        real_x, real_y = TO_UTM.transform(real_lon, real_lat)
        real_xy = np.column_stack([real_x, real_y])
        distances = np.sqrt(((demo_xy[:, None, :] - real_xy[None, :, :]) ** 2).sum(axis=2))
        min_distance = distances.min(axis=1)
        order = np.argsort(-min_distance, kind="stable")
    else:
        order = np.arange(len(candidates))
    return [candidates[int(index)] for index in order[:needed]]


def _latest_alerta_time(alerta_observations: list[Observation]) -> datetime | None:
    """Último horário do Alerta Rio com a maior cobertura de estações (retrato completo)."""
    by_time: dict[datetime, set[str]] = {}
    for obs in alerta_observations:
        if obs.temperature_c is None:
            continue
        key = to_local(obs.observed_at).replace(second=0, microsecond=0)
        by_time.setdefault(key, set()).add(obs.station.id)
    if not by_time:
        return None
    max_coverage = max(len(stations) for stations in by_time.values())
    return max(t for t, stations in by_time.items() if len(stations) == max_coverage)


def _build_reference_times(
    alerta_observations: list[Observation],
    hourly_observations: list[Observation],
    own_observations: list[Observation],
) -> tuple[list[datetime], datetime | None]:
    """Horários cheios de todas as fontes + o último retrato completo do Alerta Rio."""
    pool = alerta_observations + hourly_observations + own_observations
    if not pool:
        return [], None
    floor_times = {floor_hour(to_local(obs.observed_at)) for obs in pool}
    latest_alerta = _latest_alerta_time(alerta_observations)
    reference_times = set(floor_times)
    if latest_alerta is not None:
        reference_times.add(latest_alerta)
    return sorted(reference_times), latest_alerta


def _match_hourly_observations(
    hourly_observations: list[Observation],
    reference_times: list[datetime],
    latest_alerta: datetime | None,
) -> dict[datetime, list[Observation]]:
    """Casa INMET/METAR (relatórios horários) com cada horário de referência.

    - Horários cheios: usa o relatório mais recente de cada estação até o horário,
      com defasagem máxima de 75 min.
    - Snapshot extra mais recente (fora da hora cheia): aceita apenas relatórios
      com até 20 min de defasagem (ex.: METAR/INMET de 16:00 em 16:15).
    """
    by_station: dict[str, list[Observation]] = {}
    for obs in hourly_observations:
        if obs.temperature_c is None:
            continue
        by_station.setdefault(obs.station.id, []).append(obs)
    for obs_list in by_station.values():
        obs_list.sort(key=lambda obs: to_utc(obs.observed_at))

    result: dict[datetime, list[Observation]] = {ref: [] for ref in reference_times}
    for ref in reference_times:
        ref_utc = to_utc(ref)
        extra_latest = (
            latest_alerta is not None
            and ref == latest_alerta
            and latest_alerta.minute != 0
        )
        max_lag = HOURLY_MAX_LAG_LATEST_MINUTES if extra_latest else HOURLY_MAX_LAG_FULL_MINUTES
        for obs_list in by_station.values():
            best: Observation | None = None
            best_lag = float("inf")
            for obs in obs_list:
                lag = (ref_utc - to_utc(obs.observed_at)).total_seconds() / 60.0
                if 0.0 <= lag <= max_lag and lag < best_lag:
                    best, best_lag = obs, lag
            if best is not None:
                result[ref].append(best)
    return result


def _feature_collection(features: list[dict], **metadata: object) -> dict:
    collection: dict = {"type": "FeatureCollection", "features": features}
    collection.update(metadata)
    return collection


def _station_xy(observations: list[Observation]) -> np.ndarray:
    lons = np.asarray([obs.station.longitude for obs in observations], dtype=float)
    lats = np.asarray([obs.station.latitude for obs in observations], dtype=float)
    x, y = TO_UTM.transform(lons, lats)
    return np.column_stack([x, y])


def _build_grid(
    geo: GeoContext, spacing_m: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    xs, ys = build_grid_axes(geo.boundary_utm, spacing_m)
    grid_x, grid_y = np.meshgrid(xs, ys)
    inside = shapely.contains_xy(geo.boundary_utm, grid_x, grid_y)
    inside_xy = np.column_stack([grid_x[inside], grid_y[inside]])
    return xs, ys, inside, grid_x, grid_y, inside_xy


def _surface_geojson(
    contours,
    bands: list[dict],
    snapshot_id: str,
    ref_local: datetime,
    round_trip: str,
    mode: str,
) -> dict:
    features = []
    for band_geom in contours:
        band = bands[band_geom.index]
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "band": band["index"],
                    "label": band["label"],
                    "short": band.get("short"),
                    "min_c": band["min_c"],
                    "max_c": band["max_c"],
                    "color": band["color"],
                    "area_km2": round(band_geom.area_km2, 2),
                },
                "geometry": geometry_to_feature(band_geom.geometry_wgs84),
            }
        )
    return _feature_collection(
        features,
        snapshot_id=snapshot_id,
        reference_time=local_iso(ref_local),
        generated_at=round_trip,
        unit="°C",
        mode=mode,
    )


def _lapse_for_snapshot(
    observations: list[Observation],
    station_z: np.ndarray,
    default_gamma_c_per_km: float,
    lapse_mode: str,
    *,
    sounding_gamma: float | None = None,
    sounding_applicable: bool = False,
) -> tuple[float, float | None, str]:
    """Retorna (Γ usado em °C/km, Γ empírico diagnóstico, origem do Γ).

    Origens: "fixed" (Γ padrão), "regression" (Γ empírico das estações),
    "sounding" (Γ da sondagem TEMP do Galeão, experimental) ou "disabled".
    O modo `sounding` só se aplica a snapshots dentro da janela de validade da
    sondagem e com Γ entre 3 e 9,5 °C/km; caso contrário, cai no Γ fixo.
    """
    if default_gamma_c_per_km <= 0:
        return 0.0, None, "disabled"
    city_real_idx = [
        index
        for index, obs in enumerate(observations)
        if not obs.is_demo and obs.station.role == "city"
    ]
    empirical: float | None = None
    if len(city_real_idx) >= 5:
        temperatures = np.asarray([observations[i].temperature_c for i in city_real_idx], dtype=float)
        elevations = np.asarray([station_z[i] for i in city_real_idx], dtype=float)
        if float(np.ptp(elevations)) >= 80.0:
            slope = float(np.polyfit(elevations, temperatures, 1)[0])
            if np.isfinite(slope):
                empirical = round(-slope * 1000.0, 2)
    if lapse_mode == "sounding" and sounding_applicable and sounding_gamma is not None:
        if 3.0 <= float(sounding_gamma) <= 9.5:
            return round(float(sounding_gamma), 2), empirical, "sounding"
        return default_gamma_c_per_km, empirical, "fixed"
    if lapse_mode == "regression" and empirical is not None and len(city_real_idx) >= 6:
        if 3.0 <= empirical <= 9.5:
            return empirical, empirical, "regression"
    return default_gamma_c_per_km, empirical, "fixed"


def _lapse_adjusted_grid(
    xs: np.ndarray,
    ys: np.ndarray,
    station_xy: np.ndarray,
    temperatures: np.ndarray,
    station_z: np.ndarray,
    elevation_grid: np.ndarray | None,
    power: float,
    gamma_c_per_km: float,
) -> np.ndarray:
    """IDW sobre temperaturas reduzidas ao nível do mar + Γ·z(x) na grade."""
    gamma = float(gamma_c_per_km) / 1000.0
    if gamma <= 0.0 or elevation_grid is None:
        return idw_grid(xs, ys, station_xy, temperatures, power=power)
    reduced = temperatures + gamma * station_z
    mean_reduced = float(reduced.mean())
    residuals = reduced - mean_reduced
    residual_grid = idw_grid(xs, ys, station_xy, residuals, power=power)
    return mean_reduced - gamma * elevation_grid + residual_grid


def _covariate_snapshot(
    station_xy: np.ndarray,
    station_z: np.ndarray,
    values: np.ndarray,
    real_mask: np.ndarray,
    city_real_indices: list[int],
    gamma_c_per_km: float,
    terms: tuple[str, ...],
    cov_fields: dict[str, np.ndarray],
    xs: np.ndarray,
    ys: np.ndarray,
    elevation_grid: np.ndarray | None,
    power: float,
    baseline_loo: dict,
    elevation_only_loo: dict,
) -> tuple[np.ndarray | None, dict]:
    """Tenta ajustar a covariável para um snapshot; devolve (grade, metadados).

    Grade None significa fallback para o modelo apenas com altitude + IDW dos resíduos.
    """
    mode_label = "both" if terms == ("urban", "ndvi") else (terms[0] if terms else "off")
    n_real = int(real_mask.sum())
    n_city_real = len(city_real_indices)
    meta: dict = {
        "mode": mode_label,
        "active": False,
        "reason": None,
        "n_real": n_real,
        "n_city_real": n_city_real,
        "terms": [],
        "r2": None,
        "loo_mae_c": None,
        "elevation_only_mae_c": elevation_only_loo.get("mae_c"),
        "pure_idw_mae_c": baseline_loo.get("mae_c"),
        "effect_min_c": None,
        "effect_max_c": None,
        "effect_clipped": False,
    }
    if not terms:
        return None, meta
    if n_real < COVARIATE_MIN_REAL_STATIONS:
        meta["reason"] = (
            f"apenas {n_real} estação(ões) real(is); mínimo {COVARIATE_MIN_REAL_STATIONS} para ajustar a covariável"
        )
        return None, meta
    if n_city_real < COVARIATE_MIN_CITY_REAL_STATIONS:
        meta["reason"] = (
            f"apenas {n_city_real} estação(ões) real(is) no município; mínimo {COVARIATE_MIN_CITY_REAL_STATIONS}"
        )
        return None, meta
    station_features = sample_fields(station_xy, xs, ys, cov_fields, terms)
    gamma = float(gamma_c_per_km) / 1000.0
    reduced = values + gamma * station_z
    try:
        model = fit_covariate_model(
            reduced[real_mask],
            station_features[real_mask],
            terms,
            ridge_lambda=COVARIATE_RIDGE_LAMBDA,
            min_std=COVARIATE_MIN_STD,
        )
    except CovariateError as exc:
        meta["reason"] = str(exc)
        return None, meta
    problems = sign_problems(model, COVARIATE_SIGNS)
    if problems:
        meta["reason"] = "; ".join(problems)
        return None, meta
    loo = loo_validation_covariate(
        station_xy,
        station_z,
        values,
        station_features,
        terms,
        real_mask,
        power=power,
        lapse_rate_c_per_km=gamma_c_per_km,
        evaluate_indices=city_real_indices,
        ridge_lambda=COVARIATE_RIDGE_LAMBDA,
        clip_c=COVARIATE_MAX_EFFECT_C,
        min_std=COVARIATE_MIN_STD,
    )
    if loo.get("mae_c") is None:
        meta["reason"] = "validação leave-one-out indisponível para a covariável"
        return None, meta

    raw_effect = effect_grid(cov_fields, model, clip_c=1e9) if cov_fields else np.zeros_like(values, dtype=float)
    cov_effect = np.clip(raw_effect, -COVARIATE_MAX_EFFECT_C, COVARIATE_MAX_EFFECT_C)
    station_effect = effect_at(station_features, model, clip_c=COVARIATE_MAX_EFFECT_C)
    model_at_stations = model["intercept"] - gamma * station_z + station_effect
    residuals = values - model_at_stations
    elevation_term = elevation_grid if elevation_grid is not None else np.zeros_like(cov_effect)
    grid = model["intercept"] - gamma * elevation_term + cov_effect + idw_grid(
        xs, ys, station_xy, residuals, power=power
    )
    meta.update(
        {
            "active": True,
            "terms": [
                {
                    "name": term["name"],
                    "label": COVARIATE_LABELS.get(term["name"], term["name"]),
                    "coef_per_unit": round(term["coef_per_unit"], 4),
                    "coef_std": round(term["coef_std"], 4),
                    "mean": round(term["mean"], 4),
                    "std": round(term["std"], 4),
                }
                for term in model["terms"]
            ],
            "r2": model["r2"],
            "loo_mae_c": loo.get("mae_c"),
            "effect_min_c": round(float(cov_effect.min()), 2),
            "effect_max_c": round(float(cov_effect.max()), 2),
            "effect_clipped": bool(
                np.any(raw_effect < -COVARIATE_MAX_EFFECT_C) or np.any(raw_effect > COVARIATE_MAX_EFFECT_C)
            ),
            "ridge_lambda": model["ridge_lambda"],
            "smooth_radius_m": 500.0,
            "loo": loo,
        }
    )
    return grid, meta


def _build_snapshots_locked(settings: Settings, options: BuildOptions) -> dict:
    reference_dir = settings.reference_dir
    required = [
        "rio_municipio.geojson",
        "rio_bairros.geojson",
        "alerta_estacoes.json",
        "inmet_rio_estacoes.json",
        "redemet_aerodromos.json",
        "redemet_sounding.json",
    ]
    missing = [name for name in required if not (reference_dir / name).exists()]
    if missing:
        raise BuildError(f"Arquivos de referência ausentes em {reference_dir}: {', '.join(missing)}")

    geo = load_geo_context(reference_dir)
    power = float(options.power if options.power is not None else settings.idw_power)
    spacing = float(options.grid_spacing_m if options.grid_spacing_m is not None else settings.grid_spacing_m)
    default_gamma = float(
        options.lapse_rate_c_per_km if options.lapse_rate_c_per_km is not None else settings.lapse_rate_c_per_km
    )
    lapse_mode = str(options.lapse_mode if options.lapse_mode is not None else settings.lapse_mode).strip().lower()
    raw_covariate_mode = options.covariate_mode if options.covariate_mode is not None else settings.covariate_mode
    try:
        cov_terms = parse_covariate_mode(raw_covariate_mode)
    except CovariateError as exc:
        raise BuildError(str(exc)) from exc
    covariate_mode_label = "both" if cov_terms == ("urban", "ndvi") else (cov_terms[0] if cov_terms else "off")
    all_warnings: list[str] = list(options.extra_warnings)
    logger.info(
        "Build iniciado: mode=%s demo_sensors=%s lapse_mode=%s covariate_mode=%s grid=%.0fm power=%.2f",
        "offline" if options.offline else "online",
        options.demo_sensors,
        lapse_mode,
        covariate_mode_label,
        spacing,
        power,
    )

    logger.info("Coletando Alerta Rio (offline=%s)...", options.offline)
    alerta_result: AlertaFetchResult = fetch_alerta_observations(settings, offline=options.offline)
    if alerta_result.status.get("errors"):
        all_warnings.extend(alerta_result.status["errors"])

    sensor_result: SensorFetchResult = load_sensor_observations(settings)
    all_warnings.extend(sensor_result.warnings)

    logger.info("Coletando METAR/SPECI (REDEMET/NOAA, offline=%s)...", options.offline)
    metar_result: MetarFetchResult = fetch_metar_observations(
        settings,
        offline=options.offline,
        force_refresh=options.force_refresh,
    )
    all_warnings.extend(metar_result.errors)

    logger.info("Coletando TAF/avisos de aeródromo (REDEMET status, offline=%s)...", options.offline)
    bulletin_result: BulletinFetchResult = fetch_aerodrome_bulletins(
        settings,
        offline=options.offline,
        force_refresh=options.force_refresh,
    )
    all_warnings.extend(bulletin_result.errors)

    public_probe = alerta_result.observations + sensor_result.observations
    if public_probe:
        start_date, end_date = _local_date_bounds(public_probe)
    else:
        start_date = end_date = datetime.now(tz=LOCAL_TZ).date()

    logger.info("Coletando INMET de %s a %s...", start_date, end_date)
    inmet_result: InmetFetchResult = fetch_inmet_observations(
        settings, start_date, end_date, offline=options.offline
    )
    if inmet_result.status.get("errors"):
        all_warnings.extend(inmet_result.status["errors"])

    open_meteo_result: OpenMeteoResult
    if options.use_open_meteo:
        open_meteo_result = fetch_open_meteo_context(settings, offline=options.offline)
    else:
        open_meteo_result = OpenMeteoResult(
            status={"id": "open_meteo", "name": "Open-Meteo (modelo)", "ok": False, "mode": "desativado", "errors": []}
        )

    logger.info("Coletando sondagem TEMP do Galeão (83746, offline=%s)...", options.offline)
    sounding_result: SoundingResult = fetch_sounding(
        settings,
        offline=options.offline,
        force_refresh=options.force_refresh,
    )
    all_warnings.extend(sounding_result.errors)
    sounding = sounding_result.sounding
    if sounding and sounding.get("inversion"):
        try:
            sounding_moment = datetime.fromisoformat(str(sounding["valid_at"]).replace("Z", "+00:00"))
            sounding_label = sounding_moment.astimezone(LOCAL_TZ).strftime("%d/%m %H:%M")
        except ValueError:
            sounding_label = str(sounding.get("valid_at"))
        all_warnings.append(
            f"Sondagem TEMP do Galeão ({sounding_label}) indica inversão térmica de "
            f"{sounding.get('inversion_strength_c')} °C nos primeiros {sounding.get('inversion_depth_m')} m; "
            "a correção altimétrica é menos confiável nesse horário."
        )

    alerta_obs = [obs for obs in alerta_result.observations if obs.temperature_c is not None]
    hourly_obs = [
        obs
        for obs in (inmet_result.observations + metar_result.observations)
        if obs.temperature_c is not None
    ]
    own_obs = list(sensor_result.observations)
    real_obs = alerta_obs + hourly_obs + own_obs
    if not real_obs:
        raise BuildError(
            "Nenhuma observação real disponível (Alerta Rio, METAR/REDEMET, INMET ou sensors.csv). "
            "Sensores de demonstração não substituem medições reais; use --offline se já houver cache."
        )

    reference_times, latest_alerta = _build_reference_times(alerta_obs, hourly_obs, own_obs)
    if not reference_times:
        raise BuildError("Não foi possível determinar horários de referência: nenhuma fonte retornou dados.")

    alerta_by_time: dict[datetime, list[Observation]] = {}
    for obs in alerta_obs:
        key = to_local(obs.observed_at).replace(second=0, microsecond=0)
        alerta_by_time.setdefault(key, []).append(obs)
    hourly_by_ref = _match_hourly_observations(hourly_obs, reference_times, latest_alerta)
    own_by_ref = _assign_sensor_observations(own_obs, reference_times, settings.sensor_window_minutes)
    demo_candidates_by_ref: dict[datetime, list[Observation]] = {ref: [] for ref in reference_times}
    if options.demo_sensors:
        for obs in generate_demo_observations(reference_times):
            demo_candidates_by_ref[to_local(obs.observed_at)].append(obs)

    selected_by_ref: dict[datetime, list[Observation]] = {}
    for ref in reference_times:
        combined = [
            *alerta_by_time.get(ref, []),
            *hourly_by_ref.get(ref, []),
            *own_by_ref.get(ref, []),
        ]
        real_valid: list[Observation] = []
        seen: set[str] = set()
        for obs in combined:
            if obs.station.id in seen:
                continue
            sanitized = sanitize_observation(obs)
            if sanitized is not None:
                real_valid.append(sanitized)
                seen.add(sanitized.station.id)
        city_real = [obs for obs in real_valid if obs.station.role == "city"]
        # Snapshot exige cobertura mínima de estações reais NO MUNICÍPIO. Estações de
        # borda ajudam o IDW, mas não bastam sozinhas; demonstração nunca cria um horário.
        if len(city_real) < settings.min_stations_for_surface:
            continue
        chosen = list(real_valid)
        if options.demo_sensors and len(city_real) < DEMO_FILL_TARGET:
            needed = DEMO_FILL_TARGET - len(city_real)
            candidates = demo_candidates_by_ref.get(ref, [])
            chosen.extend(_select_demo_observations(real_valid, candidates, needed))
        selected_by_ref[ref] = chosen

    if not selected_by_ref:
        raise BuildError(
            f"Nenhum horário atingiu o mínimo de {settings.min_stations_for_surface} estações reais no município."
        )

    chosen_refs = sorted(selected_by_ref)
    latest_chosen_ref = chosen_refs[-1]
    logger.info("%d horários selecionados; gerando grade IDW (%.0f m)...", len(chosen_refs), spacing)

    xs, ys, inside_mask, grid_x, grid_y, inside_xy = _build_grid(geo, spacing)
    if inside_mask.sum() == 0:
        raise BuildError("A grade não contém pontos dentro do limite municipal; verifique os dados de referência.")

    # DEM: obrigatório para a correção altimétrica; opcional para exibir altitude se Γ = 0.
    dem: DemReference | None = None
    elevation_grid: np.ndarray | None = None
    if default_gamma > 0 or settings.dem_reference_file.exists():
        try:
            dem = load_reference_dem(settings)
            elevation_grid = elevation_for_grid(dem, xs, ys)
        except DemError as exc:
            if default_gamma > 0:
                raise BuildError(str(exc)) from exc
            all_warnings.append(str(exc))
    if default_gamma > 0 and (dem is None or elevation_grid is None):
        raise BuildError("Correção altimétrica ativa, mas o DEM de referência não pôde ser carregado.")

    # Cobertura da terra: opcional; sem a referência, o mapa continua funcionando sem diagnóstico/covariável.
    landcover_ref: LandcoverReference | None = None
    landcover_on_grid: dict[str, np.ndarray] | None = None
    if settings.landcover_reference_file.exists():
        try:
            landcover_ref = load_reference_landcover(settings)
            landcover_on_grid = landcover_for_grid(landcover_ref, xs, ys)
        except LandcoverError as exc:
            all_warnings.append(f"Cobertura da terra indisponível: {exc}")
    else:
        all_warnings.append(
            "Cobertura da terra não gerada (rode `uv run ilhas cobertura`); "
            "diagnóstico por bairro, camadas temáticas e covariáveis ficam desativados."
        )
    landcover_summary = {"available": landcover_on_grid is not None}
    if landcover_on_grid is not None:
        summary = load_landcover_summary(settings)
        if summary:
            landcover_summary.update(summary)
        elif landcover_ref is not None:
            landcover_summary["source"] = landcover_ref.metadata.get("source")
    cov_fields: dict[str, np.ndarray] | None = None
    if landcover_on_grid is not None and cov_terms:
        if not all(name in landcover_on_grid for name in (COVARIATE_CHANNELS[n] for n in cov_terms)):
            all_warnings.append("Canais de cobertura ausentes para a covariável solicitada; usando apenas altitude.")
        else:
            raw_fields = {
                name: fill_nan_nearest(landcover_on_grid[COVARIATE_CHANNELS[name]]) for name in cov_terms
            }
            cov_fields = smooth_covariates(raw_fields, cov_terms, spacing)
    bairro_assignment: np.ndarray | None = None
    if landcover_on_grid is not None:
        bairro_assignment = assign_grid_to_bairros(geo, grid_x, grid_y, inside_mask)
    bairro_payloads: dict[str, dict] = {}
    diurnal_entries: list[dict] = []

    bands = bands_spec()
    anomaly_bands = anomaly_bands_spec()
    neighborhood_cache: dict[tuple[float, float], str | None] = {}

    def neighborhood(lon: float, lat: float) -> str | None:
        key = (round(lon, 5), round(lat, 5))
        if key not in neighborhood_cache:
            neighborhood_cache[key] = geo.neighborhood_for(lon, lat)
        return neighborhood_cache[key]

    token = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    tmp_root = settings.data_dir / f".processed.tmp-{token}"
    backup_root = settings.data_dir / f".processed.bak-{token}"
    (tmp_root / "snapshots").mkdir(parents=True, exist_ok=True)

    manifest_snapshots: list[dict] = []
    has_border_stations = False

    try:
        for ref in chosen_refs:
            ref_local = to_local(ref)
            observations = sorted(selected_by_ref[ref], key=lambda obs: (-obs.temperature_c, obs.station.id))
            station_xy = _station_xy(observations)
            values = np.asarray([obs.temperature_c for obs in observations], dtype=float)
            if dem is not None:
                station_z = elevation_for_points(dem, station_xy)
            else:
                station_z = np.zeros(len(observations), dtype=float)

            sounding_gamma: float | None = None
            sounding_applicable = False
            if sounding and sounding.get("lapse_c_per_km") is not None:
                try:
                    sounding_valid_at = datetime.fromisoformat(str(sounding["valid_at"]).replace("Z", "+00:00"))
                    ref_utc = to_utc(ref_local)
                    # Sem look-ahead: a sondagem só vale do lançamento até 12 h depois.
                    if sounding_valid_at <= ref_utc <= sounding_valid_at + timedelta(
                        hours=SOUNDING_APPLY_WINDOW_HOURS
                    ):
                        sounding_gamma = float(sounding["lapse_c_per_km"])
                        sounding_applicable = True
                except (ValueError, TypeError):
                    sounding_gamma = None
                    sounding_applicable = False
            gamma_used, empirical_gamma, lapse_source = _lapse_for_snapshot(
                observations,
                station_z,
                default_gamma,
                lapse_mode,
                sounding_gamma=sounding_gamma,
                sounding_applicable=sounding_applicable,
            )
            city_real_indices = [
                index
                for index, obs in enumerate(observations)
                if not obs.is_demo and obs.station.role == "city"
            ]
            real_mask = np.asarray([not obs.is_demo for obs in observations], dtype=bool)
            baseline = loo_validation(station_xy, values, power=power, evaluate_indices=city_real_indices)
            adjusted = loo_validation_lapse(
                station_xy,
                station_z,
                values,
                power=power,
                lapse_rate_c_per_km=gamma_used,
                evaluate_indices=city_real_indices,
            )
            cov_meta: dict = {
                "mode": covariate_mode_label,
                "active": False,
                "reason": None,
                "n_real": int(real_mask.sum()),
                "n_city_real": len(city_real_indices),
                "terms": [],
                "r2": None,
                "loo_mae_c": None,
                "elevation_only_mae_c": adjusted.get("mae_c"),
                "pure_idw_mae_c": baseline.get("mae_c"),
                "effect_min_c": None,
                "effect_max_c": None,
                "effect_clipped": False,
            }
            cov_grid: np.ndarray | None = None
            if cov_terms:
                if cov_fields is None:
                    cov_meta["reason"] = "cobertura da terra indisponível ou canal ausente"
                else:
                    cov_grid, cov_meta = _covariate_snapshot(
                        station_xy,
                        station_z,
                        values,
                        real_mask,
                        city_real_indices,
                        gamma_used,
                        cov_terms,
                        cov_fields,
                        xs,
                        ys,
                        elevation_grid,
                        power,
                        baseline,
                        adjusted,
                    )
            if cov_grid is not None:
                grid = cov_grid
                cov_loo = cov_meta.get("loo") or {"mae_c": cov_meta.get("loo_mae_c")}
                validation = {
                    **cov_loo,
                    "baseline_mae_c": baseline["mae_c"],
                    "elevation_only_mae_c": adjusted["mae_c"],
                    "covariate_mae_c": cov_meta.get("loo_mae_c"),
                    "elevation_adjusted": gamma_used > 0,
                    "covariate_adjusted": True,
                }
            else:
                grid = _lapse_adjusted_grid(
                    xs, ys, station_xy, values, station_z, elevation_grid, power, gamma_used
                )
                validation = {
                    **adjusted,
                    "baseline_mae_c": baseline["mae_c"],
                    "elevation_only_mae_c": adjusted["mae_c"],
                    "covariate_mae_c": None,
                    "elevation_adjusted": gamma_used > 0,
                    "covariate_adjusted": False,
                }
            city_mean_c = float(grid[inside_mask].mean())
            anomaly_grid = grid - city_mean_c

            snapshot_id = snapshot_time_id(ref_local)
            round_trip = to_utc(ref_local).isoformat(timespec="seconds").replace("+00:00", "Z")
            logger.debug(
                "Snapshot %s (%s): %d pontos (%d reais no município, %d demo), Γ=%.2f °C/km (%s), "
                "média=%.2f °C, LOO=%s °C (IDW puro=%s °C), covariável=%s%s",
                snapshot_id,
                ref_local.strftime("%d/%m %H:%M"),
                len(observations),
                len(city_real_indices),
                sum(1 for obs in observations if obs.is_demo),
                gamma_used,
                lapse_source,
                city_mean_c,
                validation.get("mae_c"),
                validation.get("baseline_mae_c"),
                "ativa" if cov_meta.get("active") else "inativa",
                f" ({cov_meta['reason']})" if cov_meta.get("reason") else "",
            )
            if landcover_on_grid is not None and bairro_assignment is not None:
                bairros_stats = compute_bairro_stats(
                    bairro_assignment,
                    inside_mask,
                    grid,
                    anomaly_grid,
                    elevation_grid,
                    landcover_on_grid,
                    geo,
                    spacing,
                )
                bairro_payloads[snapshot_id] = {
                    "snapshot_id": snapshot_id,
                    "reference_time": local_iso(ref_local),
                    "reference_time_utc": round_trip,
                    "label_time": ref_local.strftime("%H:%M"),
                    "label_date": ref_local.strftime("%d/%m/%Y"),
                    "city_mean_c": round(city_mean_c, 2),
                    "correlations": correlations_for_bairros(bairros_stats),
                    "strata": strata_for_grid(
                        inside_mask, grid, anomaly_grid, landcover_on_grid, spacing
                    ),
                    "bairros": bairros_stats,
                }
                diurnal_entries.append(
                    {
                        "local_date": ref_local.date().isoformat(),
                        "hour": ref_local.hour,
                        "label_time": ref_local.strftime("%H:%M"),
                        "bairros": bairros_stats,
                    }
                )

            contours = contour_bands(xs, ys, grid, BAND_THRESHOLDS, geo.boundary_utm)
            anomaly_contours = contour_bands(xs, ys, anomaly_grid, ANOMALY_THRESHOLDS, geo.boundary_utm)

            surface_values = grid[inside_mask]
            anomaly_values = anomaly_grid[inside_mask]
            distances = nearest_distance_km(inside_xy, station_xy)
            max_distance_km = round(float(distances.max()), 2)
            mean_distance_km = round(float(distances.mean()), 2)

            snapshot_dir = tmp_root / "snapshots" / snapshot_id
            snapshot_dir.mkdir(parents=True, exist_ok=True)

            _write_json(
                snapshot_dir / "surface.geojson",
                _surface_geojson(contours, bands, snapshot_id, ref_local, round_trip, "absolute"),
            )
            _write_json(
                snapshot_dir / "surface-anomaly.geojson",
                _surface_geojson(anomaly_contours, anomaly_bands, snapshot_id, ref_local, round_trip, "anomaly"),
            )

            station_features = []
            source_counts: dict[str, int] = {}
            for index, obs in enumerate(observations):
                source = "demo" if obs.is_demo else obs.station.source
                source_counts[source] = source_counts.get(source, 0) + 1
                elevation_m = round(float(station_z[index]), 1) if dem is not None else obs.station.elevation_m
                station = obs.station.with_metadata(
                    neighborhood(obs.station.longitude, obs.station.latitude), elevation_m
                )
                enriched = obs.with_station(station)
                lag_minutes = int(round(minutes_apart(obs.observed_at, ref_local)))
                bulletin = (
                    bulletin_result.aerodromes.get(station.operator_id)
                    if station.source == "metar" and station.operator_id
                    else None
                )
                props = observation_to_properties(
                    enriched,
                    label_for(station),
                    anomaly_c=float(obs.temperature_c) - city_mean_c,
                    lag_minutes=lag_minutes,
                    aerodrome=bulletin.to_dict() if bulletin is not None else None,
                )
                station_features.append(
                    {
                        "type": "Feature",
                        "id": station.id,
                        "properties": props,
                        "geometry": {"type": "Point", "coordinates": [station.longitude, station.latitude]},
                    }
                )
            _write_json(
                snapshot_dir / "stations.geojson",
                _feature_collection(
                    station_features,
                    snapshot_id=snapshot_id,
                    reference_time=local_iso(ref_local),
                ),
            )

            demo_count = sum(1 for obs in observations if obs.is_demo)
            city_real_count = len(city_real_indices)
            border_count = sum(
                1 for obs in observations if not obs.is_demo and obs.station.role == "border"
            )
            real_count = len(observations) - demo_count
            if border_count:
                has_border_stations = True
            city_observations = [obs for obs in observations if obs.station.role == "city"]
            city_temps = np.asarray([obs.temperature_c for obs in city_observations], dtype=float)
            ref_hour = floor_hour(ref_local)
            model_reference = open_meteo_result.hourly_c.get(ref_hour)
            lags = [int(round(minutes_apart(obs.observed_at, ref_local))) for obs in observations]
            max_lag_minutes = max(lags) if lags else 0

            snapshot_warnings: list[str] = []
            if demo_count:
                snapshot_warnings.append(
                    f"Inclui {demo_count} sensor(es) sintético(s) de demonstração. "
                    f"No município são {city_real_count} ponto(s) real(is); "
                    f"{border_count} estação(ões) de borda apoiam o IDW. "
                    "O LOO usa apenas estações reais do município; a superfície inclui os demais pontos."
                )
            if city_real_count < 12:
                snapshot_warnings.append(
                    f"Malha com {city_real_count} ponto(s) real(is) no município — a meta é 12 a 15 pontos físicos."
                )
            if max_distance_km > 6:
                snapshot_warnings.append(
                    f"Parte do município está a até {max_distance_km:.1f} km da estação mais próxima; confiança menor nessas áreas."
                )
            if max_lag_minutes > 5:
                snapshot_warnings.append(
                    f"Algumas estações horárias (INMET/METAR) foram observadas até {max_lag_minutes} min antes deste horário."
                )

            metadata = {
                "id": snapshot_id,
                "reference_time": local_iso(ref_local),
                "reference_time_utc": round_trip,
                "label_time": ref_local.strftime("%H:%M"),
                "label_date": ref_local.strftime("%d/%m/%Y"),
                "is_latest_public": ref_local == to_local(latest_chosen_ref),
                "station_count": len(observations),
                "real_station_count": real_count,
                "city_real_station_count": city_real_count,
                "border_station_count": border_count,
                "demo_station_count": demo_count,
                "city_total_station_count": city_real_count + demo_count,
                "source_counts": source_counts,
                "station_min_c": round(float(city_temps.min()), 1),
                "station_max_c": round(float(city_temps.max()), 1),
                "surface_min_c": round(float(surface_values.min()), 1),
                "surface_max_c": round(float(surface_values.max()), 1),
                "city_mean_c": round(city_mean_c, 2),
                "anomaly_min_c": round(float(anomaly_values.min()), 2),
                "anomaly_max_c": round(float(anomaly_values.max()), 2),
                "validation": validation,
                "lapse_rate_c_per_km": round(gamma_used, 2),
                "lapse_source": lapse_source,
                "empirical_lapse_c_per_km": empirical_gamma,
                "elevation_adjusted": gamma_used > 0,
                "max_lag_minutes": max_lag_minutes,
                "max_distance_km": max_distance_km,
                "mean_distance_km": mean_distance_km,
                "band_area_km2": {str(band_geom.index): round(band_geom.area_km2, 2) for band_geom in contours},
                "anomaly_area_km2": {
                    str(band_geom.index): round(band_geom.area_km2, 2) for band_geom in anomaly_contours
                },
                "model_reference_c": model_reference,
                "model_reference_hour": local_iso(ref_hour),
                "warnings": snapshot_warnings,
                "surface_url": f"snapshots/{snapshot_id}/surface.geojson",
                "anomaly_surface_url": f"snapshots/{snapshot_id}/surface-anomaly.geojson",
                "stations_url": f"snapshots/{snapshot_id}/stations.geojson",
                "bairros_url": (
                    f"snapshots/{snapshot_id}/bairros.json" if snapshot_id in bairro_payloads else None
                ),
                "diagnostics": (
                    {
                        "correlations": bairro_payloads[snapshot_id]["correlations"],
                        "strata": bairro_payloads[snapshot_id]["strata"],
                        "bairros_count": len(bairro_payloads[snapshot_id]["bairros"]),
                    }
                    if snapshot_id in bairro_payloads
                    else None
                ),
                "covariate": cov_meta,
            }
            manifest_snapshots.append(metadata)

        night_cooling = compute_night_cooling(diurnal_entries)
        for bairro_snapshot_id, payload in bairro_payloads.items():
            _write_json(tmp_root / "snapshots" / bairro_snapshot_id / "bairros.json", payload)
        _write_json(tmp_root / "bairros.geojson", geo.bairros_geojson)
        _write_json(tmp_root / "municipio.geojson", geo.boundary_geojson)

        bounds = geo.bounds_wgs84
        center = [round((bounds[0] + bounds[2]) / 2, 6), round((bounds[1] + bounds[3]) / 2, 6)]
        generated_at = datetime.now(tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        elevation_meta = dem.metadata if dem is not None else {}
        active_covariate_count = sum(
            1 for snap in manifest_snapshots if (snap.get("covariate") or {}).get("active")
        )
        lst_validation = None
        if settings.lst_validation_file.exists():
            try:
                lst_validation = orjson.loads(settings.lst_validation_file.read_bytes())
            except orjson.JSONDecodeError:
                lst_validation = None
        manifest = {
            "schema_version": 2,
            "generated_at": generated_at,
            "timezone": "America/Sao_Paulo",
            "municipality": {
                "name": "Rio de Janeiro",
                "bounds_wgs84": [round(v, 6) for v in bounds],
                "center": center,
            },
            "units": "°C",
            "interpolation": {
                "method": (
                    "IDW + lapse rate + covariável"
                    if active_covariate_count
                    else ("IDW + lapse rate" if default_gamma > 0 else "IDW")
                ),
                "name": (
                    "Inverse Distance Weighting com correção altimétrica"
                    + (" e covariável de cobertura (experimental)" if cov_terms else "")
                ),
                "power": power,
                "grid_spacing_m": spacing,
                "crs": CRS_UTM,
                "min_stations_for_surface": settings.min_stations_for_surface,
                "bands_thresholds_c": list(BAND_THRESHOLDS),
                "clip": "limite municipal do Rio de Janeiro",
                "covariate_mode": covariate_mode_label,
                "validation": (
                    "leave-one-out nas estações reais do município; INMET/METAR de borda e sensores "
                    "de demonstração permanecem na previsão, mas não entram nas métricas"
                    + (
                        "; a covariável é reajustada em cada dobra sem a estação avaliada e usa "
                        "apenas estações reais"
                        if cov_terms
                        else ""
                    )
                ),
            },
            "elevation": {
                "enabled": default_gamma > 0,
                "source": elevation_meta.get("source", "SRTM / Skadi Terrain Tiles"),
                "url": elevation_meta.get("url", "https://registry.opendata.aws/terrain-tiles/"),
                "attribution": elevation_meta.get("attribution", DEM_ATTRIBUTION),
                "tiles": elevation_meta.get("tiles", []),
                "reference_spacing_m": elevation_meta.get("reference_spacing_m", 250.0),
                "lapse_mode": lapse_mode,
                "default_lapse_rate_c_per_km": default_gamma,
                "note": (
                    "Temperaturas são reduzidas ao nível do mar com S = T + Γ·z, o IDW é aplicado "
                    "aos resíduos e a grade recebe de volta −Γ·z(x). Γ padrão de 6,5 °C/km; a "
                    "regressão empírica por snapshot é exibida como diagnóstico. O modo "
                    "experimental 'sounding' usa o Γ da sondagem TEMP do Galeão (83746) apenas "
                    "para snapshots entre o lançamento e 12 h depois, com fallback para o Γ fixo."
                ),
            },
            "anomaly": {
                "thresholds_c": list(ANOMALY_THRESHOLDS),
                "bands": anomaly_bands,
                "baseline": "mean_area_weighted_surface_c",
                "description": ANOMALY_DESCRIPTION,
            },
            "landcover": landcover_summary,
            "covariate": {
                "mode": covariate_mode_label,
                "default": "off",
                "available": landcover_on_grid is not None,
                "active_snapshots": active_covariate_count,
                "total_snapshots": len(manifest_snapshots),
                "ridge_lambda": COVARIATE_RIDGE_LAMBDA,
                "max_effect_c": COVARIATE_MAX_EFFECT_C,
                "smooth_radius_m": 500.0,
                "min_real_stations": COVARIATE_MIN_REAL_STATIONS,
                "note": (
                    "Covariável experimental: T(x) = α − Γ·z(x) + Σ β·f(x) + IDW(resíduos). "
                    "O ajuste usa apenas estações reais (nunca sensores de demonstração), com "
                    "covariáveis padronizadas em buffer de 500 m e regularização ridge. "
                    "Sem estações suficientes ou com sinal incoerente, cai no modelo apenas com altitude."
                ),
            },
            "bands": bands,
            "snapshots": manifest_snapshots,
            "latest_snapshot_id": manifest_snapshots[-1]["id"],
            "context": {
                "open_meteo": open_meteo_result.status,
                "metar_provider": metar_result.provider,
                "aerodrome_bulletins": {
                    "provider": "REDEMET" if bulletin_result.aerodromes else None,
                    "aerodromes": {
                        icao: bulletin.to_dict()
                        for icao, bulletin in sorted(bulletin_result.aerodromes.items())
                    },
                },
                "sounding": sounding,
                "diagnostics": {
                    "available": landcover_on_grid is not None,
                    "night_cooling": night_cooling,
                    "note": (
                        "Diagnóstico por bairro (médias de células de 250 m) e correlações descritivas "
                        "entre anomalia e cobertura da terra; não altera o IDW."
                    ),
                },
                "lst_validation": lst_validation,
            },
            "sources": SOURCES,
            "build": {
                "mode": "offline" if options.offline else "online",
                "demo_sensors": options.demo_sensors,
                "force_refresh": options.force_refresh,
                "cache_ttl_minutes": settings.cache_ttl_minutes,
                "grid_spacing_m": spacing,
                "requested_power": power,
                "has_border_stations": has_border_stations,
                "sources_status": [
                    alerta_result.status,
                    *metar_result.statuses,
                    bulletin_result.status,
                    inmet_result.status,
                    sounding_result.status,
                    sensor_result.status,
                    open_meteo_result.status,
                ],
                "warnings": list(dict.fromkeys(all_warnings)),
            },
            "disclaimer": DISCLAIMER,
        }
        _write_json(tmp_root / "manifest.json", manifest, indent=True)

        processed_dir = settings.processed_dir
        processed_dir.parent.mkdir(parents=True, exist_ok=True)
        if processed_dir.exists():
            processed_dir.rename(backup_root)
        try:
            tmp_root.rename(processed_dir)
        except OSError:
            if backup_root.exists() and not processed_dir.exists():
                backup_root.rename(processed_dir)
            raise
        shutil.rmtree(backup_root, ignore_errors=True)
    except Exception:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise

    logger.info(
        "Manifesto gravado em %s (%d snapshots).",
        settings.processed_dir / "manifest.json",
        len(manifest_snapshots),
    )
    return manifest


def _utc_now_iso() -> str:
    return datetime.now(tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _build_history_entry(manifest: dict, duration_s: float) -> dict:
    build = manifest.get("build", {})
    sources = []
    for source in build.get("sources_status", []):
        sources.append(
            {
                "id": source.get("id"),
                "name": source.get("name"),
                "mode": source.get("mode"),
                "stations_with_temperature": source.get("stations_with_temperature"),
                "message": source.get("message"),
            }
        )
    warnings = list(build.get("warnings", []))
    return {
        "timestamp": _utc_now_iso(),
        "status": "ok",
        "duration_s": round(float(duration_s), 2),
        "mode": build.get("mode"),
        "demo_sensors": build.get("demo_sensors"),
        "lapse_mode": (manifest.get("elevation") or {}).get("lapse_mode"),
        "covariate_mode": (manifest.get("covariate") or {}).get("mode"),
        "active_covariate_snapshots": (manifest.get("covariate") or {}).get("active_snapshots", 0),
        "grid_spacing_m": build.get("grid_spacing_m"),
        "requested_power": build.get("requested_power"),
        "snapshots": len(manifest.get("snapshots", [])),
        "latest_snapshot_id": manifest.get("latest_snapshot_id"),
        "generated_at": manifest.get("generated_at"),
        "warnings_count": len(warnings),
        "warnings": warnings[:20],
        "sources": sources,
    }


def _failure_history_entry(options: BuildOptions, duration_s: float, exc: Exception) -> dict:
    return {
        "timestamp": _utc_now_iso(),
        "status": "error",
        "duration_s": round(float(duration_s), 2),
        "mode": "offline" if options.offline else "online",
        "demo_sensors": options.demo_sensors,
        "lapse_mode": options.lapse_mode,
        "covariate_mode": options.covariate_mode,
        "error": f"{type(exc).__name__}: {exc}",
    }


def _append_build_history(settings: Settings, entry: dict) -> None:
    """Acrescenta uma linha JSON ao histórico de builds; nunca derruba o build."""
    path = settings.build_history_file
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = orjson.dumps(entry).decode("utf-8")
        line = settings_redactor(settings).redact(line)
        with path.open("ab") as handle:
            handle.write(line.encode("utf-8") + b"\n")
    except OSError as exc:  # pragma: no cover - disco cheio/permissão
        logger.warning("Não foi possível gravar o histórico de builds em %s: %s", path, type(exc).__name__)


def build_snapshots(settings: Settings, options: BuildOptions | None = None) -> dict:
    options = options or BuildOptions()
    started = time.monotonic()
    with _build_lock(settings.data_dir):
        try:
            manifest = _build_snapshots_locked(settings, options)
        except Exception as exc:
            duration = time.monotonic() - started
            logger.error("Build falhou após %.2fs: %s: %s", duration, type(exc).__name__, exc)
            _append_build_history(settings, _failure_history_entry(options, duration, exc))
            raise
        duration = time.monotonic() - started
        _append_build_history(settings, _build_history_entry(manifest, duration))
        latest = manifest["snapshots"][-1]
        sources_summary = ", ".join(
            f"{source.get('id') or source.get('name')}={source.get('mode', 'n/d')}"
            for source in manifest["build"].get("sources_status", [])
        )
        logger.info(
            "Build concluído em %.2fs: %d snapshot(s), último=%s %s (%s), fontes: %s",
            duration,
            len(manifest["snapshots"]),
            latest.get("label_date"),
            latest.get("label_time"),
            manifest.get("latest_snapshot_id"),
            sources_summary,
        )
        for warning in manifest["build"].get("warnings", [])[:10]:
            logger.warning("Aviso do build: %s", warning)
        return manifest
