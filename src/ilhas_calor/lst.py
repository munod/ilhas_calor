"""Validação espacial com temperatura de superfície (LST) do Landsat 8/9.

Comando opcional de pesquisa (`uv run ilhas lst`), fora do build:
- consulta o catálogo STAC do Microsoft Planetary Computer por cenas de verão
  (dez–mar) do Rio de Janeiro, ordenadas por cobertura de nuvens;
- lê a banda ST_B10 (temperatura de superfície, 30 m) e a máscara QA_PIXEL;
- agrega a LST à mesma grade de 250 m (EPSG:31983) e salva uma referência;
- compara o padrão espacial da LST com a anomalia de temperatura do ar do
  snapshot mais próximo ao horário de passagem e com a cobertura da terra.

LST é temperatura de superfície (telhado, asfalto, copa), não temperatura do ar
a 2 m. A comparação é uma corroboração espacial, não validação absoluta.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import orjson
import rasterio
import shapely
from affine import Affine
from pyproj import CRS
from rasterio.windows import from_bounds
from scipy.stats import spearmanr

from .config import (
    PLANETARY_COMPUTER_LANDSAT_COLLECTION,
    PLANETARY_COMPUTER_LANDSAT_TOKEN_URL,
    Settings,
)
from .dem import DemError, elevation_for_grid, load_reference_dem
from .geo import assign_grid_to_bairros, build_grid_axes, load_geo_context
from .landcover import _aggregate_points_to_grid
from .timeutil import LOCAL_TZ

logger = logging.getLogger(__name__)

LST_SCALE = 0.00341802
LST_OFFSET_K = 149.0
SUMMER_MONTHS = (12, 1, 2, 3)
QA_BAD_BITS = (1 << 0) | (1 << 1) | (1 << 2) | (1 << 3) | (1 << 4) | (1 << 5)  # fill, nuvens, sombra, neve
QA_WATER_BIT = 1 << 7
MIN_SCENE_VALID_FRACTION = 0.55
VALID_CELL_THRESHOLD = 0.5


class LstError(RuntimeError):
    """Erro ao consultar, processar ou validar a LST."""


@dataclass
class LstReference:
    xs: np.ndarray
    ys: np.ndarray
    lst_mean_c: np.ndarray
    valid_fraction: np.ndarray
    spacing_m: float
    metadata: dict


def _utc_now() -> str:
    return datetime.now(tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _corr(a: np.ndarray, b: np.ndarray, *, rank: bool = False) -> float | None:
    mask = np.isfinite(a) & np.isfinite(b)
    if int(mask.sum()) < 4:
        return None
    xa, xb = a[mask], b[mask]
    if float(np.std(xa)) == 0 or float(np.std(xb)) == 0:
        return None
    if rank:
        value = float(spearmanr(xa, xb).statistic)
    else:
        value = float(np.corrcoef(xa, xb)[0, 1])
    return round(value, 3) if np.isfinite(value) else None


def _partial(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> float | None:
    r_xy = _corr(x, y)
    r_xz = _corr(x, z)
    r_yz = _corr(y, z)
    if r_xy is None or r_xz is None or r_yz is None:
        return None
    denominator = (1 - r_xz**2) * (1 - r_yz**2)
    if denominator <= 1e-12:
        return None
    return round(float(np.clip((r_xy - r_xz * r_yz) / float(np.sqrt(denominator)), -1, 1)), 3)


def _search_landsat_candidates(
    client: httpx.Client,
    bbox: tuple[float, float, float, float],
    start: datetime,
    end: datetime,
    *,
    max_cloud: float = 60.0,
) -> list[dict]:
    url: str | None = f"{PLANETARY_COMPUTER_LANDSAT_COLLECTION}/items"
    params: dict | None = {
        "bbox": ",".join(f"{v:.4f}" for v in bbox),
        "datetime": f"{start.date().isoformat()}T00:00:00Z/{end.date().isoformat()}T23:59:59Z",
        "limit": "200",
    }
    candidates: list[dict] = []
    while url and len(candidates) < 500:
        try:
            response = client.get(url, params=params) if params is not None else client.get(url)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LstError(f"Falha ao consultar o catálogo Landsat (Planetary Computer): {type(exc).__name__}") from exc
        for feature in payload.get("features", []):
            props = feature.get("properties", {})
            try:
                moment = datetime.fromisoformat(str(props.get("datetime")).replace("Z", "+00:00"))
            except ValueError:
                continue
            cloud = props.get("eo:cloud_cover")
            assets = feature.get("assets", {})
            if moment.month not in SUMMER_MONTHS:
                continue
            if cloud is None or float(cloud) > max_cloud:
                continue
            if props.get("platform") not in ("landsat-8", "landsat-9"):
                continue
            if "lwir11" not in assets or "qa_pixel" not in assets:
                continue
            candidates.append(feature)
        next_link = next((link for link in payload.get("links", []) if link.get("rel") == "next"), None)
        if next_link and next_link.get("href") and len(candidates) < 500:
            url = str(next_link["href"])
            params = None  # o link next já carrega os parâmetros
        else:
            url = None
    candidates.sort(
        key=lambda f: (
            float(f.get("properties", {}).get("eo:cloud_cover") or 999),
            str(f.get("properties", {}).get("datetime") or ""),
        )
    )
    return candidates


def _sas_token(client: httpx.Client) -> str:
    try:
        response = client.get(PLANETARY_COMPUTER_LANDSAT_TOKEN_URL)
        response.raise_for_status()
        token = str(response.json().get("token") or "")
    except (httpx.HTTPError, ValueError) as exc:
        raise LstError(f"Falha ao obter token SAS do Planetary Computer: {type(exc).__name__}") from exc
    if not token:
        raise LstError("Planetary Computer não retornou token SAS para os dados Landsat.")
    return token


def _signed(href: str, token: str) -> str:
    return f"{href}{'&' if '?' in href else '?'}{token}"


def _corrected_transform(ds) -> tuple[Affine, object]:
    """Corrige cenas do hemisfério sul com northing negativo no arquivo.

    Alguns COGs do Landsat C2 no Planetary Computer vêm com northing negativo e
    CRS rotulado como UTM 23N; na prática são UTM 23S deslocados em −10.000.000 m.
    """
    transform = ds.transform
    crs = ds.crs
    bounds = ds.bounds
    if bounds.bottom < 0 and (bounds.top - bounds.bottom) > 0 and abs(bounds.bottom) > 1_000_000:
        shifted = Affine(
            transform.a, transform.b, transform.c, transform.d, transform.e, transform.f + 10_000_000.0
        )
        epsg = crs.to_epsg() if crs is not None else None
        south_epsg = 32700 + (epsg - 32600) if epsg and 32600 <= epsg < 32700 else 32723
        return shifted, CRS.from_epsg(south_epsg)
    return transform, crs


def process_lst_scene(
    scene: dict,
    xs: np.ndarray,
    ys: np.ndarray,
    spacing_m: float,
    token: str,
    raw_dir: Path,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Lê uma cena e devolve (LST média °C, fração válida, metadados) na grade de 250 m."""
    scene_id = str(scene["id"])
    out_path = raw_dir / "scenes" / f"{scene_id}.npz"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    props = scene.get("properties", {})
    meta = {
        "scene_id": scene_id,
        "scene_datetime_utc": props.get("datetime"),
        "cloud_cover": props.get("eo:cloud_cover"),
        "platform": props.get("platform"),
        "wrs_path": props.get("landsat:wrs_path"),
        "wrs_row": props.get("landsat:wrs_row"),
    }
    if out_path.exists():
        with np.load(out_path) as data:
            lst_mean = data["lst_mean"].astype(float)
            valid_fraction = data["valid_fraction"].astype(float)
            cached_meta = orjson.loads(out_path.with_suffix(".json").read_bytes())
        meta.update(cached_meta)
        return lst_mean, valid_fraction, meta

    assets = scene["assets"]
    x_min, y_min, x_max, y_max = (
        float(xs[0] - spacing_m / 2),
        float(ys[0] - spacing_m / 2),
        float(xs[-1] + spacing_m / 2),
        float(ys[-1] + spacing_m / 2),
    )
    lwir_url = _signed(assets["lwir11"]["href"], token)
    qa_url = _signed(assets["qa_pixel"]["href"], token)
    env = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".TIF,.tif")
    try:
        with env, rasterio.open(lwir_url) as ds:
            transform, _crs = _corrected_transform(ds)
            window = from_bounds(x_min, y_min, x_max, y_max, transform=transform).round_offsets().round_lengths()
            if window.width <= 0 or window.height <= 0:
                raise LstError(f"Cena {scene_id} não cobre a grade do Rio de Janeiro.")
            lwir = ds.read(1, window=window)
            window_q = window
        with env, rasterio.open(qa_url) as qa_ds:
            transform_qa, _ = _corrected_transform(qa_ds)
            window_qa = from_bounds(x_min, y_min, x_max, y_max, transform=transform_qa).round_offsets().round_lengths()
            if window_qa != window_q:
                # Mesma geometria esperada; se diferir por arredondamento, usa a janela da QA.
                with env, rasterio.open(lwir_url) as ds2:
                    transform, _ = _corrected_transform(ds2)
                    window = from_bounds(x_min, y_min, x_max, y_max, transform=transform).round_offsets().round_lengths()
                    lwir = ds2.read(1, window=window)
            qa = qa_ds.read(1, window=window_qa)
    except rasterio.errors.RasterioError as exc:
        raise LstError(f"Falha ao ler a cena Landsat {scene_id}: {type(exc).__name__}") from exc
    if lwir.shape != qa.shape:
        raise LstError(f"Banda térmica e QA com dimensões diferentes na cena {scene_id}.")

    temperature_c = lwir.astype(np.float32) * LST_SCALE + LST_OFFSET_K - 273.15
    valid = (
        (lwir > 0)
        & ((qa & QA_BAD_BITS) == 0)
        & ((qa & QA_WATER_BIT) == 0)
        & (temperature_c > -20.0)
        & (temperature_c < 70.0)
    )
    window_transform = transform * Affine.translation(window.col_off, window.row_off)
    sums, valid_counts, totals = _aggregate_points_to_grid(
        xs, ys, spacing_m, window_transform, temperature_c, valid.astype(np.float32)
    )
    lst_mean = np.divide(sums, valid_counts, out=np.full(sums.shape, np.nan), where=valid_counts > 0)
    valid_fraction = np.divide(valid_counts, totals, out=np.zeros_like(sums), where=totals > 0)
    np.savez_compressed(out_path, lst_mean=lst_mean.astype(np.float32), valid_fraction=valid_fraction.astype(np.float32))
    meta["water_excluded"] = True
    meta["valid_pixel_fraction"] = round(float(valid.mean()), 4)
    out_path.with_suffix(".json").write_bytes(orjson.dumps(meta, option=orjson.OPT_INDENT_2))
    return lst_mean, valid_fraction, meta


def _load_geo_and_grid(settings: Settings):
    geo = load_geo_context(settings.reference_dir)
    xs, ys = build_grid_axes(geo.boundary_utm, 250.0)
    grid_x, grid_y = np.meshgrid(xs, ys)
    inside = shapely.contains_xy(geo.boundary_utm, grid_x, grid_y)
    return geo, xs, ys, grid_x, grid_y, inside


def build_reference_lst(
    settings: Settings,
    *,
    offline: bool = False,
    start: datetime | None = None,
    end: datetime | None = None,
    max_candidates: int = 8,
    client: httpx.Client | None = None,
) -> LstReference:
    """Seleciona a melhor cena de verão e grava data/reference/rio_lst_250m.npz."""
    geo, xs, ys, grid_x, grid_y, inside = _load_geo_and_grid(settings)
    raw_dir = settings.lst_raw_dir
    raw_dir.mkdir(parents=True, exist_ok=True)
    selected_path = raw_dir / "selected.json"
    if offline:
        if not selected_path.exists():
            raise LstError(
                f"Nenhuma cena LST em cache ({selected_path}). Rode `uv run ilhas lst` com internet."
            )
        selected = orjson.loads(selected_path.read_bytes())
        scene_id = selected["scene_id"]
        scene_npz = raw_dir / "scenes" / f"{scene_id}.npz"
        if not scene_npz.exists():
            raise LstError(f"Cena LST em cache ausente: {scene_npz}")
        with np.load(scene_npz) as data:
            lst_mean = data["lst_mean"].astype(float)
            valid_fraction = data["valid_fraction"].astype(float)
        meta = {k: v for k, v in selected.items() if k not in ("lst_mean", "valid_fraction")}
    else:
        own_client = client is None
        http = client or httpx.Client(timeout=90.0, follow_redirects=True, headers={"User-Agent": settings.user_agent})
        try:
            now = datetime.now(tz=UTC)
            end_dt = end or now
            start_dt = start or (end_dt - timedelta(days=730))
            west, south, east, north = geo.bounds_wgs84
            candidates = _search_landsat_candidates(http, (west, south, east, north), start_dt, end_dt)
            if not candidates:
                raise LstError(
                    f"Nenhuma cena Landsat 8/9 de verão com poucas nuvens entre {start_dt.date()} e {end_dt.date()}."
                )
            token = _sas_token(http)
        finally:
            if own_client:
                http.close()

        best: tuple[float, np.ndarray, np.ndarray, dict] | None = None
        tried = 0
        for scene in candidates:
            if tried >= max_candidates:
                break
            tried += 1
            try:
                lst_mean, valid_fraction, meta = process_lst_scene(scene, xs, ys, 250.0, token, raw_dir)
            except LstError as exc:
                logger.warning("Cena LST %s ignorada: %s", scene.get("id"), exc)
                continue
            inside_valid = valid_fraction[inside]
            valid_inside = float(np.mean(inside_valid >= VALID_CELL_THRESHOLD)) if inside_valid.size else 0.0
            meta["valid_cell_fraction_inside"] = round(valid_inside, 4)
            logger.info(
                "Cena LST %s (%s): %.1f%% das células do município com LST válida (nuvens %.1f%%).",
                meta["scene_id"],
                meta.get("scene_datetime_utc"),
                valid_inside * 100,
                float(meta.get("cloud_cover") or 0),
            )
            if best is None or valid_inside > best[0]:
                best = (valid_inside, lst_mean, valid_fraction, meta)
            if valid_inside >= MIN_SCENE_VALID_FRACTION:
                best = (valid_inside, lst_mean, valid_fraction, meta)
                break
        if best is None:
            raise LstError("Nenhuma cena Landsat pôde ser processada.")
        valid_inside, lst_mean, valid_fraction, meta = best
        selected = {
            **meta,
            "valid_cell_fraction_inside": round(valid_inside, 4),
            "selected_at": _utc_now(),
        }
        selected_path.write_bytes(orjson.dumps(selected, option=orjson.OPT_INDENT_2))

    # A cena selecionada é sempre reescrita na referência (mesmo em modo offline).
    out_path = settings.lst_reference_file
    np.savez_compressed(
        out_path,
        xs=xs,
        ys=ys,
        spacing_m=np.array([250.0]),
        lst_mean_c=lst_mean.astype(np.float32),
        valid_fraction=valid_fraction.astype(np.float32),
    )
    scene_local = None
    if meta.get("scene_datetime_utc"):
        scene_local = (
            datetime.fromisoformat(str(meta["scene_datetime_utc"]).replace("Z", "+00:00"))
            .astimezone(LOCAL_TZ)
            .isoformat(timespec="seconds")
        )
    cloud = meta.get("cloud_cover")
    metadata = {
        "provider": "Landsat 8/9 Collection 2 Level-2 (USGS via Microsoft Planetary Computer)",
        "scene_id": meta.get("scene_id"),
        "scene_datetime_utc": meta.get("scene_datetime_utc"),
        "scene_date_local": scene_local[:10] if scene_local else None,
        "overpass_local_time": scene_local[11:16] if scene_local else None,
        "cloud_cover": None if cloud is None else round(float(cloud), 2),
        "platform": meta.get("platform"),
        "valid_cell_fraction": meta.get("valid_cell_fraction_inside"),
        "water_excluded": True,
        "reference_spacing_m": 250.0,
        "crs_grid": "EPSG:31983",
        "generated_at": _utc_now(),
        "note": (
            "LST = temperatura de superfície (ST_B10, 30 m) convertida de Kelvin e agregada a 250 m; "
            "pixels com nuvem/sombra/neve (QA_PIXEL) e água foram mascarados."
        ),
    }
    settings.lst_meta_file.write_bytes(orjson.dumps(metadata, option=orjson.OPT_INDENT_2))
    return LstReference(
        xs=xs, ys=ys, lst_mean_c=lst_mean, valid_fraction=valid_fraction, spacing_m=250.0, metadata=metadata
    )


def load_reference_lst(settings: Settings) -> tuple[LstReference, dict]:
    if not settings.lst_reference_file.exists():
        raise LstError(f"Referência LST ausente em {settings.lst_reference_file}. Rode `uv run ilhas lst`.")
    with np.load(settings.lst_reference_file) as data:
        xs = data["xs"].astype(float)
        ys = data["ys"].astype(float)
        lst_mean = data["lst_mean_c"].astype(float)
        valid_fraction = data["valid_fraction"].astype(float)
        spacing = float(data["spacing_m"][0])
    metadata: dict = {}
    if settings.lst_meta_file.exists():
        metadata = orjson.loads(settings.lst_meta_file.read_bytes())
    return LstReference(xs, ys, lst_mean, valid_fraction, spacing, metadata), metadata


def validate_against_air(settings: Settings) -> dict:
    """Compara o padrão espacial da LST com a anomalia do ar e a cobertura."""
    geo, xs, ys, grid_x, grid_y, inside = _load_geo_and_grid(settings)
    reference, reference_meta = load_reference_lst(settings)
    if reference.xs.shape != xs.shape or not np.allclose(reference.xs, xs) or not np.allclose(reference.ys, ys):
        raise LstError("A grade da LST de referência não confere com a grade atual de 250 m.")

    manifest_path = settings.processed_dir / "manifest.json"
    if not manifest_path.exists():
        raise LstError("Manifesto ainda não gerado; rode `uv run ilhas build` antes de `uv run ilhas lst`.")
    manifest = orjson.loads(manifest_path.read_bytes())
    overpass = str(reference_meta.get("overpass_local_time") or "12:00")
    hour, minute = (int(part) for part in overpass.split(":")[:2])
    target_minutes = hour * 60 + minute

    def clock_minutes(snapshot: dict) -> int:
        label = str(snapshot.get("label_time") or "00:00")
        hh, mm = (int(part) for part in label.split(":")[:2])
        return hh * 60 + mm

    def circular_distance(minutes: int) -> int:
        diff = abs(minutes - target_minutes)
        return min(diff, 1440 - diff)

    snapshot = min(manifest.get("snapshots", []), key=lambda s: circular_distance(clock_minutes(s)))
    bairros_path = settings.processed_dir / "snapshots" / snapshot["id"] / "bairros.json"
    if not bairros_path.exists():
        raise LstError(
            "O snapshot selecionado não tem diagnóstico por bairro (bairros.json). "
            "Rode `uv run ilhas cobertura` e `uv run ilhas build`."
        )
    bairros_payload = orjson.loads(bairros_path.read_bytes())

    assignment = assign_grid_to_bairros(geo, grid_x, grid_y, inside)
    lst_flat = reference.lst_mean_c[inside]
    valid_flat = reference.valid_fraction[inside]
    usable_cell = np.isfinite(lst_flat) & (valid_flat >= VALID_CELL_THRESHOLD)
    municipality_mean = float(np.nanmean(lst_flat[usable_cell])) if usable_cell.any() else None

    lst_by_bairro: dict[str, dict] = {}
    for bairro_index, (name, _geom) in enumerate(geo.bairros):
        mask = (assignment == bairro_index) & usable_cell
        count = int(mask.sum())
        if count == 0:
            continue
        mean_lst = float(np.mean(lst_flat[mask]))
        lst_by_bairro[name] = {
            "mean_lst_c": mean_lst,
            "mean_lst_anomaly_c": None if municipality_mean is None else mean_lst - municipality_mean,
            "valid_cells": count,
        }

    air_by_name = {item["name"]: item for item in bairros_payload.get("bairros", [])}
    joined: list[dict] = []
    for name, lst_stats in lst_by_bairro.items():
        air = air_by_name.get(name)
        if not air or lst_stats["mean_lst_anomaly_c"] is None:
            continue
        if (air.get("area_km2") or 0) < 1.0 or lst_stats["valid_cells"] < 4:
            continue
        joined.append(
            {
                "name": name,
                "lst_anomaly_c": lst_stats["mean_lst_anomaly_c"],
                "air_anomaly_c": air.get("mean_anomaly_c"),
                "mean_elevation_m": air.get("mean_elevation_m"),
                "urban_fraction": air.get("urban_fraction"),
                "tree_fraction": air.get("tree_fraction"),
                "ndvi_mean": air.get("ndvi_mean"),
                "area_km2": air.get("area_km2"),
            }
        )

    def column(key: str) -> np.ndarray:
        return np.asarray(
            [np.nan if item.get(key) is None else float(item[key]) for item in joined], dtype=float
        )

    lst_anom = column("lst_anomaly_c")
    air_anom = column("air_anomaly_c")
    elevation = column("mean_elevation_m")
    bairro_correlations = {
        "lst_vs_air_pearson": _corr(lst_anom, air_anom),
        "lst_vs_air_spearman": _corr(lst_anom, air_anom, rank=True),
        "lst_vs_urban_spearman": _corr(lst_anom, column("urban_fraction"), rank=True),
        "lst_vs_tree_spearman": _corr(lst_anom, column("tree_fraction"), rank=True),
        "lst_vs_ndvi_spearman": _corr(lst_anom, column("ndvi_mean"), rank=True),
        "lst_vs_elevation_spearman": _corr(lst_anom, elevation, rank=True),
    }
    bairro_partial = {
        "lst_vs_air_given_elevation": _partial(lst_anom, air_anom, elevation),
        "air_vs_urban_given_elevation": _partial(air_anom, column("urban_fraction"), elevation),
        "lst_vs_urban_given_elevation": _partial(lst_anom, column("urban_fraction"), elevation),
    }

    # Contraste entre extremos (10 bairros mais quentes vs 10 mais frios).
    def extreme_contrast(metric: str, other: str, names_key: tuple[str, str]) -> tuple[dict, list[str], list[str]]:
        eligible = [item for item in joined if item.get(metric) is not None and item.get(other) is not None]
        if len(eligible) < 6:
            return {}, [], []
        ranked = sorted(eligible, key=lambda item: float(item[metric]), reverse=True)
        n_extreme = min(10, max(2, len(ranked) // 6))
        hot = ranked[:n_extreme]
        cool = ranked[-n_extreme:]
        hot_value = float(np.mean([float(item[other]) for item in hot]))
        cool_value = float(np.mean([float(item[other]) for item in cool]))
        return {names_key[0]: round(hot_value, 3), names_key[1]: round(cool_value, 3)}, [
            str(item["name"]) for item in hot
        ], [str(item["name"]) for item in cool]

    contrast_lst, hot_air_names, cool_air_names = extreme_contrast(
        "air_anomaly_c", "lst_anomaly_c", ("hot_air_mean_lst_anomaly_c", "cool_air_mean_lst_anomaly_c")
    )
    contrast_air, hot_lst_names, cool_lst_names = extreme_contrast(
        "lst_anomaly_c", "air_anomaly_c", ("hot_lst_mean_air_anomaly_c", "cool_lst_mean_air_anomaly_c")
    )

    # Correlações na grade de 250 m (células; descritivas, espacialmente autocorrelacionadas).
    mean_lst = np.where(usable_cell, lst_flat, np.nan)
    elevation_grid: np.ndarray | None = None
    try:
        dem = load_reference_dem(settings)
        elevation_grid = elevation_for_grid(dem, xs, ys)
    except DemError:
        elevation_grid = None
    landcover_inside: dict[str, np.ndarray] = {}
    if settings.landcover_reference_file.exists():
        with np.load(settings.landcover_reference_file) as data:
            for key in ("urban_fraction", "tree_fraction", "ndvi_mean"):
                if key in data:
                    landcover_inside[key] = data[key][inside].astype(float)
    missing = np.full(len(lst_flat), np.nan)
    grid_correlations = {
        "lst_vs_urban_spearman": _corr(mean_lst, landcover_inside.get("urban_fraction", missing), rank=True),
        "lst_vs_tree_spearman": _corr(mean_lst, landcover_inside.get("tree_fraction", missing), rank=True),
        "lst_vs_ndvi_spearman": _corr(mean_lst, landcover_inside.get("ndvi_mean", missing), rank=True),
        "lst_vs_elevation_spearman": _corr(
            mean_lst,
            elevation_grid[inside] if elevation_grid is not None else missing,
            rank=True,
        ),
        "n_cells": int(usable_cell.sum()),
    }

    validation = {
        "provider": "Landsat 8/9 Collection 2 Level-2 via Microsoft Planetary Computer",
        "scene_id": reference_meta.get("scene_id"),
        "scene_datetime_utc": reference_meta.get("scene_datetime_utc"),
        "scene_date_local": reference_meta.get("scene_date_local"),
        "overpass_local_time": reference_meta.get("overpass_local_time"),
        "cloud_cover": reference_meta.get("cloud_cover"),
        "valid_cell_fraction": reference_meta.get("valid_cell_fraction"),
        "air_snapshot_id": snapshot["id"],
        "air_snapshot_label": snapshot.get("label_time"),
        "air_snapshot_date": snapshot.get("label_date"),
        "n_bairros": len(joined),
        "max_abs_time_difference_minutes": circular_distance(clock_minutes(snapshot)),
        "bairro_correlations": bairro_correlations,
        "bairro_partial_elevation": bairro_partial,
        "grid_correlations": grid_correlations,
        "contrast": {**contrast_lst, **contrast_air},
        "top_bottom": {
            "hottest_air_bairros": hot_air_names,
            "coolest_air_bairros": cool_air_names,
            "hottest_lst_bairros": hot_lst_names,
            "coolest_lst_bairros": cool_lst_names,
            "mean_lst_anomaly_hot_air_c": contrast_lst.get("hot_air_mean_lst_anomaly_c"),
            "mean_lst_anomaly_cool_air_c": contrast_lst.get("cool_air_mean_lst_anomaly_c"),
            "mean_air_anomaly_hot_lst_c": contrast_air.get("hot_lst_mean_air_anomaly_c"),
            "mean_air_anomaly_cool_lst_c": contrast_air.get("cool_lst_mean_air_anomaly_c"),
        },
        "municipality_mean_lst_c": None if municipality_mean is None else round(municipality_mean, 2),
        "generated_at": _utc_now(),
        "note": (
            "LST é temperatura de superfície, não temperatura do ar a 2 m. A comparação usa a "
            "anomalia espacial (desvio da média municipal) da LST e do snapshot do ar mais próximo "
            "ao horário de passagem; como as datas diferem, é uma corroboração espacial, não uma "
            "validação absoluta."
        ),
        "limitations": [
            "A cena Landsat e o snapshot do ar são de datas diferentes; a comparação é de padrão espacial.",
            "LST representa superfície (telhados, asfalto, copa) e responde à radiação solar; o ar a 2 m tem inércia térmica diferente.",
            "Resolução térmica nativa de 30 m (100 m no sensor), reamostrada para 250 m; uma cena de verão não representa a climatologia.",
            "Correlações entre células e bairros são descritivas e espacialmente autocorrelacionadas.",
        ],
    }
    settings.lst_validation_file.write_bytes(orjson.dumps(validation, option=orjson.OPT_INDENT_2))
    return validation


def build_lst(
    settings: Settings,
    *,
    offline: bool = False,
    start: datetime | None = None,
    end: datetime | None = None,
    client: httpx.Client | None = None,
) -> tuple[LstReference, dict]:
    """Gera a referência LST e roda a validação contra o último build."""
    reference = build_reference_lst(settings, offline=offline, start=start, end=end, client=client)
    validation = validate_against_air(settings)
    return reference, validation


__all__ = [
    "LstError",
    "LstReference",
    "build_lst",
    "build_reference_lst",
    "load_reference_lst",
    "process_lst_scene",
    "validate_against_air",
]
