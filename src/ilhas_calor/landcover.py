"""Cobertura da terra, NDVI e uso do solo alinhados à grade IDW de 250 m.

O comando ``ilhas cobertura`` baixa (uma vez) e resume em uma grade de 250 m:

- Uso do Solo 2019 do data.rio/IPP (ArcGIS, 1:10.000): frações de área urbana,
  arbórea, herbácea/agrícola, água, solo exposto e outros;
- ESA WorldCover 2021 v200 (10 m): frações urbanizada, arbórea e água, usadas
  como conferência independente e fallback do uso do solo municipal;
- NDVI do Sentinel-2 L2A (20 m): mediana de cenas ao longo de 12 meses com
  máscara de nuvens pela banda SCL.

O MapBiomas Brasil (coleção 10) é consultado apenas como sonda de
disponibilidade: em 27/12/2026 o bucket público respondeu HTTP 403 para acesso
anônimo. O resultado fica registrado nos metadados; nenhum segredo é usado.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import orjson
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window, from_bounds
from shapely.geometry import shape

from .config import (
    EARTH_SEARCH_STAC_URL,
    LANDCOVER_ATTRIBUTION,
    LANDCOVER_CHANNELS,
    MAPBIOMAS_BRASIL_C10_URL,
    NDVI_DEFAULT_SCENES,
    NDVI_WINDOW_DAYS,
    USO_SOLO_2019_URL,
    WORLDCOVER_2021_URL,
    Settings,
)
from .geo import CRS_UTM, build_grid_axes, load_geo_context

logger = logging.getLogger(__name__)

USO_SOLO_PAGE_SIZE = 1000
SUBCELLS = 25  # 25 x 25 subcélulas de 10 m por célula de 250 m
NDVI_RESOLUTION_M = 20.0
NDVI_MIN_VALID_FRACTION = 0.5

# Categorias agregadas do Uso do Solo 2019 (data.rio/IPP).
USO_CATEGORIES: dict[int, str] = {
    1: "urban",
    2: "tree",
    3: "herbaceous",
    4: "water",
    5: "bare",
    6: "other",
}

# Classes ESA WorldCover 2021 v200.
WORLDCOVER_TREE = {10, 95}  # tree cover + mangroves
WORLDCOVER_BUILT = {50}
WORLDCOVER_WATER = {80}
WORLDCOVER_VALID = {10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100}

# Classes SCL do Sentinel-2 L2A aceitas no NDVI: vegetação, não vegetado e água.
SCL_VALID = {4, 5, 6}


class LandcoverError(RuntimeError):
    """Erro ao baixar, processar ou carregar a cobertura da terra."""


@dataclass
class LandcoverReference:
    xs: np.ndarray
    ys: np.ndarray
    channels: dict[str, np.ndarray]
    spacing_m: float
    metadata: dict


def _utc_now() -> str:
    return datetime.now(tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _grid_bounds(xs: np.ndarray, ys: np.ndarray, spacing_m: float) -> tuple[float, float, float, float]:
    half = spacing_m / 2.0
    return (
        float(xs[0] - half),
        float(ys[0] - half),
        float(xs[-1] + half),
        float(ys[-1] + half),
    )


def _bbox_wgs84(geo) -> tuple[float, float, float, float]:
    west, south, east, north = geo.bounds_wgs84
    return float(west), float(south), float(east), float(north)


def fill_nan_nearest(array: np.ndarray) -> np.ndarray:
    """Preenche NaNs com o valor válido mais próximo (para covariáveis na grade)."""
    from scipy.ndimage import distance_transform_edt

    arr = np.asarray(array, dtype=float).copy()
    invalid = ~np.isfinite(arr)
    if not invalid.any() or invalid.all():
        return arr
    indices = distance_transform_edt(invalid, return_distances=False, return_indices=True)
    return arr[tuple(indices)]


def _aggregate_points_to_grid(
    xs: np.ndarray,
    ys: np.ndarray,
    spacing_m: float,
    transform: Affine,
    values: np.ndarray,
    weights: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Agrega pixels (com pesos) às células de 250 m por soma de área.

    Retorna (soma, soma_dos_pesos, contagem_de_pixels), todos com shape (len(ys), len(xs)).
    Os pixels são atribuídos à célula cujo centro está mais próximo.
    """
    height, width = len(ys), len(xs)
    rows_src = np.arange(values.shape[0], dtype=float) + 0.5
    cols_src = np.arange(values.shape[1], dtype=float) + 0.5
    # Coordenadas dos centros dos pixels (sem rotação).
    px = transform.c + cols_src * transform.a
    py = transform.f + rows_src * transform.e
    col_idx = np.rint((px - float(xs[0])) / spacing_m).astype(np.int64)
    row_idx = np.rint((py - float(ys[0])) / spacing_m).astype(np.int64)
    valid_cols = (col_idx >= 0) & (col_idx < width)
    valid_rows = (row_idx >= 0) & (row_idx < height)
    if not valid_cols.any() or not valid_rows.any():
        empty = np.zeros((height, width), dtype=float)
        return empty, empty.copy(), empty.copy()

    sub = values[np.ix_(valid_rows, valid_cols)]
    wsub = weights[np.ix_(valid_rows, valid_cols)]
    rr = np.broadcast_to(row_idx[valid_rows][:, None], sub.shape)
    cc = np.broadcast_to(col_idx[valid_cols][None, :], sub.shape)
    flat = (rr * width + cc).ravel()
    n_cells = height * width
    sums = np.bincount(flat, weights=(sub * wsub).ravel(), minlength=n_cells)
    wsums = np.bincount(flat, weights=wsub.ravel(), minlength=n_cells)
    counts = np.bincount(flat, weights=np.ones(flat.shape, dtype=float), minlength=n_cells)
    return sums.reshape(height, width), wsums.reshape(height, width), counts.reshape(height, width)


def aggregate_categorical_fractions(
    categories: np.ndarray,
    valid: np.ndarray,
    transform: Affine,
    xs: np.ndarray,
    ys: np.ndarray,
    spacing_m: float,
) -> tuple[dict[int, np.ndarray], np.ndarray]:
    """Frações por categoria e fração mapeada por célula, a partir de um raster categórico."""
    temp_categories = [int(v) for v in np.unique(categories[valid])]
    fractions: dict[int, np.ndarray] = {}
    for value in temp_categories:
        indicator = (categories == value).astype(float)
        sums, wsums, _ = _aggregate_points_to_grid(xs, ys, spacing_m, transform, indicator, valid.astype(float))
        fractions[value] = np.divide(sums, wsums, out=np.zeros_like(sums), where=wsums > 0)
    _, wsums, _ = _aggregate_points_to_grid(xs, ys, spacing_m, transform, np.ones(categories.shape, dtype=float), valid.astype(float))
    return fractions, wsums


# ---------------------------------------------------------------------------
# Uso do Solo 2019 (data.rio / IPP, ArcGIS REST)
# ---------------------------------------------------------------------------


def _uso_solo_dir(settings: Settings) -> Path:
    return settings.landcover_raw_dir / "uso_solo_2019"


def _download_uso_solo_pages(settings: Settings, *, offline: bool = False, client: httpx.Client | None = None) -> list[Path]:
    out_dir = _uso_solo_dir(settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path = out_dir / "layer.json"
    own_client = client is None
    http = client or httpx.Client(timeout=120.0, follow_redirects=True)
    headers = {"User-Agent": settings.user_agent, "Accept": "application/json, application/geo+json"}
    try:
        if meta_path.exists():
            meta = orjson.loads(meta_path.read_bytes())
        else:
            if offline:
                raise LandcoverError(
                    f"Cache do Uso do Solo 2019 ausente em {out_dir}. Rode `uv run ilhas cobertura` com internet."
                )
            count_url = f"{USO_SOLO_2019_URL}/query"
            response = http.get(count_url, params={"where": "1=1", "returnCountOnly": "true", "f": "json"}, headers=headers)
            response.raise_for_status()
            count = int(response.json().get("count", 0))
            if count <= 0:
                raise LandcoverError("O serviço Uso do Solo 2019 não retornou feições.")
            meta = {
                "url": USO_SOLO_2019_URL,
                "count": count,
                "page_size": USO_SOLO_PAGE_SIZE,
                "pages": int(np.ceil(count / USO_SOLO_PAGE_SIZE)),
                "fetched_at": _utc_now(),
            }
            meta_path.write_bytes(orjson.dumps(meta, option=orjson.OPT_INDENT_2))

        pages: list[Path] = []
        for page in range(int(meta["pages"])):
            path = out_dir / f"page_{page:03d}.geojson"
            pages.append(path)
            if path.exists() and path.stat().st_size > 100:
                continue
            if offline:
                raise LandcoverError(f"Página {path.name} ausente no cache do Uso do Solo 2019.")
            params = {
                "where": "1=1",
                "outFields": "usoagregad,grupo,ano",
                "returnGeometry": "true",
                "outSR": "31983",
                "maxAllowableOffset": "2",
                "resultOffset": str(page * USO_SOLO_PAGE_SIZE),
                "resultRecordCount": str(USO_SOLO_PAGE_SIZE),
                "f": "geojson",
            }
            logger.info("Baixando Uso do Solo 2019: página %d/%d...", page + 1, meta["pages"])
            try:
                response = http.get(f"{USO_SOLO_2019_URL}/query", params=params, headers=headers)
                response.raise_for_status()
                payload = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                path.unlink(missing_ok=True)
                raise LandcoverError(f"Falha ao baixar a página {page + 1} do Uso do Solo 2019: {type(exc).__name__}") from exc
            if payload.get("type") != "FeatureCollection":
                path.unlink(missing_ok=True)
                raise LandcoverError(f"Resposta inesperada do Uso do Solo 2019 na página {page + 1}.")
            path.write_bytes(orjson.dumps(payload))
        return pages
    except httpx.HTTPError as exc:
        raise LandcoverError(f"Falha ao consultar o Uso do Solo 2019: {type(exc).__name__}") from exc
    finally:
        if own_client:
            http.close()


def _uso_category_id(props: dict) -> int:
    group = str(props.get("grupo") or "").strip()
    cls = str(props.get("usoagregad") or "").strip()
    if group == "Áreas urbanizadas":
        return 1
    if "Cobertura arbórea" in cls:
        return 2
    if "Cobertura gramíneo" in cls or "Áreas agrícolas" in cls:
        return 3
    if "Corpos hídricos" in cls:
        return 4
    if "Afloramentos rochosos" in cls or "exploração mineral" in cls.lower():
        return 5
    return 6


def _rasterize_uso_solo(
    pages: list[Path],
    xs: np.ndarray,
    ys: np.ndarray,
    spacing_m: float,
) -> tuple[dict[str, np.ndarray], dict]:
    x_min, y_min, x_max, y_max = _grid_bounds(xs, ys, spacing_m)
    sub_res = spacing_m / SUBCELLS
    out_width = len(xs) * SUBCELLS
    out_height = len(ys) * SUBCELLS
    transform = Affine(sub_res, 0.0, x_min, 0.0, -sub_res, y_max)
    shapes_and_values: list[tuple[object, int]] = []
    category_props: dict[int, dict[str, int]] = {key: {} for key in USO_CATEGORIES}
    n_features = 0
    for path in pages:
        payload = orjson.loads(path.read_bytes())
        for feature in payload.get("features", []):
            geometry = feature.get("geometry")
            if not geometry:
                continue
            props = feature.get("properties") or {}
            category = _uso_category_id(props)
            label = str(props.get("usoagregad") or "?")
            category_props[category][label] = category_props[category].get(label, 0) + 1
            try:
                geom = shape(geometry)
            except Exception:
                continue
            if geom.is_empty:
                continue
            if not geom.is_valid:
                geom = geom.buffer(0)
            shapes_and_values.append((geom, category))
            n_features += 1
    if not shapes_and_values:
        raise LandcoverError("Nenhuma feição válida no Uso do Solo 2019.")

    logger.info("Rasterizando %d feições do Uso do Solo 2019 em %d x %d (10 m)...", n_features, out_height, out_width)
    class_grid = rasterize(
        shapes_and_values,
        out_shape=(out_height, out_width),
        transform=transform,
        fill=0,
        dtype="uint8",
    )
    # Agregação exata das 25 x 25 subcélulas de 10 m para cada célula de 250 m.
    blocks = class_grid.reshape(len(ys), SUBCELLS, len(xs), SUBCELLS)
    total = float(SUBCELLS * SUBCELLS)
    mapped = (blocks > 0).sum(axis=(1, 3)).astype(float)
    channels: dict[str, np.ndarray] = {}
    counts: dict[int, np.ndarray] = {}
    for cat_id, name in USO_CATEGORIES.items():
        count = (blocks == cat_id).sum(axis=(1, 3)).astype(float)
        counts[cat_id] = count
        channels[f"uso_{name}_fraction"] = np.divide(count, mapped, out=np.full(count.shape, np.nan), where=mapped > 0)
    # Cobertura mapeada nas células totalmente dentro do município (referência).
    coverage = mapped / total
    mapped_counts = {
        USO_CATEGORIES[cat]: int(count.sum()) for cat, count in counts.items()
    }
    meta = {
        "features": n_features,
        "classes": {USO_CATEGORIES[cat]: props for cat, props in category_props.items()},
        "mapped_cell_fraction_mean": round(float(coverage[np.isfinite(coverage)].mean()), 4) if np.any(coverage > 0) else 0.0,
        "pixel_counts": mapped_counts,
    }
    return channels, meta


# ---------------------------------------------------------------------------
# ESA WorldCover 2021 (10 m, S3 público)
# ---------------------------------------------------------------------------


def _download_worldcover(settings: Settings, *, offline: bool = False, client: httpx.Client | None = None) -> Path:
    out_dir = settings.landcover_raw_dir / "worldcover"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "ESA_WorldCover_10m_2021_v200_S24W045_Map.tif"
    if path.exists() and path.stat().st_size > 10_000_000:
        return path
    if offline:
        raise LandcoverError(f"Tile WorldCover ausente em {path}. Rode `uv run ilhas cobertura` com internet.")
    own_client = client is None
    http = client or httpx.Client(timeout=300.0, follow_redirects=True)
    tmp = path.with_suffix(".part")
    try:
        logger.info("Baixando ESA WorldCover 2021 (S24W045)...")
        with http.stream("GET", WORLDCOVER_2021_URL) as response:
            response.raise_for_status()
            with tmp.open("wb") as handle:
                for chunk in response.iter_bytes():
                    handle.write(chunk)
        tmp.replace(path)
    except httpx.HTTPError as exc:
        tmp.unlink(missing_ok=True)
        raise LandcoverError(f"Falha ao baixar o WorldCover: {type(exc).__name__}") from exc
    finally:
        if own_client:
            http.close()
    return path


def _worldcover_fractions(
    path: Path,
    xs: np.ndarray,
    ys: np.ndarray,
    spacing_m: float,
) -> tuple[dict[str, np.ndarray], dict]:
    x_min, y_min, x_max, y_max = _grid_bounds(xs, ys, spacing_m)
    sub_res = spacing_m / SUBCELLS
    width = len(xs) * SUBCELLS
    height = len(ys) * SUBCELLS
    transform = Affine(sub_res, 0.0, x_min, 0.0, -sub_res, y_max)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
        with rasterio.open(path) as src:
            with WarpedVRT(
                src,
                crs=CRS_UTM,
                transform=transform,
                width=width,
                height=height,
                resampling=Resampling.nearest,
                nodata=0,
            ) as vrt:
                classes = vrt.read(1)
    blocks = classes.reshape(len(ys), SUBCELLS, len(xs), SUBCELLS)
    valid = np.isin(classes, list(WORLDCOVER_VALID))
    mapped = np.isin(classes, list(WORLDCOVER_VALID)).reshape(len(ys), SUBCELLS, len(xs), SUBCELLS).sum(axis=(1, 3)).astype(float)
    out: dict[str, np.ndarray] = {}
    for name, values in (
        ("wc_built_fraction", WORLDCOVER_BUILT),
        ("wc_tree_fraction", WORLDCOVER_TREE),
        ("wc_water_fraction", WORLDCOVER_WATER),
    ):
        count = np.isin(blocks, list(values)).sum(axis=(1, 3)).astype(float)
        out[name] = np.divide(count, mapped, out=np.full(count.shape, np.nan), where=mapped > 0)
    counts = np.bincount(classes[valid], minlength=256)
    meta = {
        "valid_pixel_fraction": round(float(valid.mean()), 4),
        "class_pixel_fraction": {
            str(int(code)): round(float(counts[int(code)] / max(1, int(counts.sum()))), 4)
            for code in sorted(WORLDCOVER_VALID)
            if counts[int(code)] > 0
        },
    }
    return out, meta


# ---------------------------------------------------------------------------
# NDVI Sentinel-2 L2A (Earth Search / AWS)
# ---------------------------------------------------------------------------


def _ndvi_dir(settings: Settings) -> Path:
    return settings.landcover_raw_dir / "ndvi"


def _search_sentinel2(settings: Settings, start: datetime, end: datetime, client: httpx.Client) -> list[dict]:
    geo = load_geo_context(settings.reference_dir)
    west, south, east, north = _bbox_wgs84(geo)
    body = {
        "collections": ["sentinel-2-l2a"],
        "bbox": [west, south, east, north],
        "datetime": f"{start.isoformat().replace('+00:00', 'Z')}/{end.isoformat().replace('+00:00', 'Z')}",
        "query": {"eo:cloud_cover": {"lt": 60}},
        "limit": 200,
    }
    try:
        response = client.post(EARTH_SEARCH_STAC_URL, json=body)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise LandcoverError(f"Falha ao consultar o Sentinel-2 (Earth Search): {type(exc).__name__}") from exc
    features = payload.get("features", [])
    return [f for f in features if all(k in f.get("assets", {}) for k in ("red", "nir", "scl"))]


def _select_ndvi_scenes(features: list[dict], max_scenes: int) -> list[dict]:
    """Equilibra os meses: uma cena por mês e as demais pelas menores nuvens."""
    by_month: dict[str, list[dict]] = {}
    for feature in features:
        date_text = str(feature.get("properties", {}).get("datetime") or "")
        month = date_text[:7]
        if not month:
            continue
        by_month.setdefault(month, []).append(feature)
    for items in by_month.values():
        items.sort(key=lambda f: float(f.get("properties", {}).get("eo:cloud_cover") or 999))
    selected = [items[0] for _, items in sorted(by_month.items())]
    rest = [item for _, items in sorted(by_month.items()) for item in items[1:]]
    rest.sort(key=lambda f: float(f.get("properties", {}).get("eo:cloud_cover") or 999))
    selected.extend(rest[: max(0, max_scenes - len(selected))])
    return selected[:max_scenes]


def _read_asset_window(dataset, window: Window, out_width: int, out_height: int, resampling: Resampling) -> tuple[np.ndarray, Affine]:
    data = dataset.read(1, window=window, out_shape=(out_height, out_width), resampling=resampling)
    transform = dataset.window_transform(window) * Affine.scale(window.width / out_width, window.height / out_height)
    return data, transform


def _process_ndvi_scene(
    settings: Settings,
    feature: dict,
    xs: np.ndarray,
    ys: np.ndarray,
    spacing_m: float,
) -> tuple[Path, dict]:
    item_id = str(feature["id"])
    scene_dir = _ndvi_dir(settings) / "scenes"
    scene_dir.mkdir(parents=True, exist_ok=True)
    out_path = scene_dir / f"{item_id}.npz"
    props = feature.get("properties", {})
    meta = {
        "id": item_id,
        "datetime": props.get("datetime"),
        "cloud_cover": props.get("eo:cloud_cover"),
        "grid": props.get("grid:code"),
        "processing_baseline": props.get("s2:processing_baseline"),
    }
    if out_path.exists():
        return out_path, meta

    assets = feature["assets"]
    x_min, y_min, x_max, y_max = _grid_bounds(xs, ys, spacing_m)
    env = rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
        VSI_CACHE="TRUE",
        VSI_CACHE_SIZE=64 * 1024 * 1024,
    )
    try:
        with env, rasterio.open(assets["red"]["href"]) as red_ds:
            if str(red_ds.crs) not in (CRS_UTM, "EPSG:32723"):
                # Sentinel-2 L2A em UTM 23S (WGS84) é equivalente à grade SIRGAS 2000 em 250 m.
                logger.warning("Sentinel-2 %s em CRS %s (esperado %s).", item_id, red_ds.crs, CRS_UTM)
            window = from_bounds(x_min, y_min, x_max, y_max, transform=red_ds.transform)
            window = window.round_offsets().round_lengths()
            out_width = max(1, int(round(window.width * red_ds.res[0] / NDVI_RESOLUTION_M)))
            out_height = max(1, int(round(window.height * red_ds.res[1] / NDVI_RESOLUTION_M)))
            red, transform = _read_asset_window(red_ds, window, out_width, out_height, Resampling.bilinear)
        with env, rasterio.open(assets["nir"]["href"]) as nir_ds:
            nir, _ = _read_asset_window(nir_ds, window, out_width, out_height, Resampling.bilinear)
        with env, rasterio.open(assets["scl"]["href"]) as scl_ds:
            scl, _ = _read_asset_window(scl_ds, window, out_width, out_height, Resampling.nearest)
    except rasterio.errors.RasterioError as exc:
        raise LandcoverError(f"Falha ao ler a cena Sentinel-2 {item_id}: {type(exc).__name__}") from exc

    red_f = red.astype(np.float32)
    nir_f = nir.astype(np.float32)
    denominator = nir_f + red_f
    valid = np.isin(scl, list(SCL_VALID)) & (denominator > 0) & (nir > 0) & (red > 0)
    ndvi = np.zeros_like(red_f)
    np.divide(nir_f - red_f, denominator, out=ndvi, where=valid)
    ndvi = np.clip(ndvi, -1.0, 1.0)
    sums, valid_counts, totals = _aggregate_points_to_grid(
        xs, ys, spacing_m, transform, ndvi, valid.astype(np.float32)
    )
    np.savez_compressed(
        out_path,
        ndvi_sum=sums.astype(np.float32),
        valid_count=valid_counts.astype(np.float32),
        total_count=totals.astype(np.float32),
    )
    meta["valid_pixel_fraction"] = round(float(valid.mean()), 4)
    return out_path, meta


def _compose_ndvi(
    scene_paths: list[Path],
    xs: np.ndarray,
    ys: np.ndarray,
    spacing_m: float,
) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    if not scene_paths:
        shape = (len(ys), len(xs))
        return np.full(shape, np.nan), np.zeros(shape), []
    per_cell_means: list[np.ndarray] = []
    valid_fractions: list[np.ndarray] = []
    for path in scene_paths:
        with np.load(path) as data:
            sums = data["ndvi_sum"].astype(float)
            counts = data["valid_count"].astype(float)
            totals = data["total_count"].astype(float)
        valid_fraction = np.divide(counts, totals, out=np.zeros_like(counts), where=totals > 0)
        mean = np.divide(sums, counts, out=np.full(sums.shape, np.nan), where=counts > 0)
        mean[valid_fraction < NDVI_MIN_VALID_FRACTION] = np.nan
        per_cell_means.append(mean)
        valid_fractions.append(valid_fraction)
    stack = np.stack(per_cell_means, axis=0)
    with np.errstate(all="ignore"):
        ndvi = np.nanmedian(stack, axis=0)
    n_used = np.sum(np.isfinite(stack), axis=0)
    ndvi_valid = np.divide(n_used, float(stack.shape[0]), out=np.zeros_like(ndvi), where=np.ones_like(ndvi, dtype=bool))
    ndvi_valid = np.where(np.isfinite(ndvi), ndvi_valid, 0.0)
    return ndvi, ndvi_valid, [{"valid_fraction_mean": round(float(np.mean(v)), 4)} for v in valid_fractions]


# ---------------------------------------------------------------------------
# Montagem da referência
# ---------------------------------------------------------------------------


def _probe_mapbiomas(settings: Settings, client: httpx.Client) -> dict:
    checked_at = _utc_now()
    try:
        response = client.get(MAPBIOMAS_BRASIL_C10_URL, headers={"Range": "bytes=0-1023", "User-Agent": settings.user_agent})
        status = response.status_code
        available = status in (200, 206)
        return {
            "url": MAPBIOMAS_BRASIL_C10_URL,
            "status": "disponivel" if available else f"bloqueado_http_{status}",
            "http_status": status,
            "available": available,
            "used": False,
            "checked_at": checked_at,
            "note": (
                "MapBiomas Brasil Coleção 10 (30 m, 2024)."
                if available
                else "Acesso anônimo ao bucket público negado; documentado em docs/FONTES.md."
            ),
        }
    except httpx.HTTPError as exc:
        return {
            "url": MAPBIOMAS_BRASIL_C10_URL,
            "status": f"erro_{type(exc).__name__}",
            "http_status": None,
            "available": False,
            "used": False,
            "checked_at": checked_at,
            "note": "Falha de rede ao testar o MapBiomas; não foi usado.",
        }


def _corr(a: np.ndarray, b: np.ndarray) -> float | None:
    mask = np.isfinite(a) & np.isfinite(b)
    if int(mask.sum()) < 10 or float(np.std(a[mask])) == 0 or float(np.std(b[mask])) == 0:
        return None
    return round(float(np.corrcoef(a[mask], b[mask])[0, 1]), 3)


def build_reference_landcover(
    settings: Settings,
    spacing_m: float = 250.0,
    *,
    offline: bool = False,
    max_ndvi_scenes: int = NDVI_DEFAULT_SCENES,
    client: httpx.Client | None = None,
) -> LandcoverReference:
    """Gera data/reference/rio_cobertura_250m.npz + metadados."""
    reference_dir = settings.reference_dir
    geo = load_geo_context(reference_dir)
    xs, ys = build_grid_axes(geo.boundary_utm, spacing_m)
    own_client = client is None
    http = client or httpx.Client(timeout=60.0, follow_redirects=True, headers={"User-Agent": settings.user_agent})
    warnings: list[str] = []
    try:
        if offline:
            mapbiomas_meta = {
                "url": MAPBIOMAS_BRASIL_C10_URL,
                "available": False,
                "used": False,
                "status": "nao_testado_offline",
                "note": "Sonda não executada em modo offline.",
            }
        else:
            mapbiomas_meta = _probe_mapbiomas(settings, http)
        if not offline and mapbiomas_meta.get("available"):
            # O produto existe, mas a referência usa o uso do solo municipal (1:10.000)
            # e o WorldCover por serem as fontes efetivamente disponíveis e homogêneas.
            mapbiomas_meta["note"] += " Disponível, porém não incorporado nesta versão; ver docs/FONTES.md."

        # 1) Uso do Solo 2019 (fonte principal) com fallback para o WorldCover.
        uso_channels: dict[str, np.ndarray] | None = None
        uso_meta: dict | None = None
        uso_error: str | None = None
        try:
            pages = _download_uso_solo_pages(settings, offline=offline, client=http)
            uso_channels, uso_meta = _rasterize_uso_solo(pages, xs, ys, spacing_m)
        except LandcoverError as exc:
            uso_error = str(exc)
            warnings.append(f"Uso do Solo 2019 indisponível ({exc}); usando WorldCover como cobertura principal.")
            logger.warning("%s", uso_error)

        # 2) WorldCover 2021 (conferência / fallback).
        wc_path = _download_worldcover(settings, offline=offline, client=http)
        wc_channels, wc_meta = _worldcover_fractions(wc_path, xs, ys, spacing_m)

        # 3) NDVI Sentinel-2.
        ndvi_dir = _ndvi_dir(settings)
        ndvi_dir.mkdir(parents=True, exist_ok=True)
        items_path = ndvi_dir / "items.json"
        ndvi_meta: dict = {"provider": "Sentinel-2 L2A (Copernicus, Earth Search / AWS)", "resolution_m": NDVI_RESOLUTION_M}
        scene_paths: list[Path] = []
        scene_meta: list[dict] = []
        if offline:
            cached_items = orjson.loads(items_path.read_bytes()) if items_path.exists() else []
            scene_meta = cached_items
            for item in cached_items:
                path = ndvi_dir / "scenes" / f"{item['id']}.npz"
                if path.exists():
                    scene_paths.append(path)
            if not scene_paths:
                warnings.append("Nenhuma cena NDVI em cache; canal ndvi_mean ficará ausente.")
        else:
            now = datetime.now(tz=UTC)
            start = now - timedelta(days=NDVI_WINDOW_DAYS)
            features = _search_sentinel2(settings, start, now, http)
            selected = _select_ndvi_scenes(features, max_ndvi_scenes)
            if not selected:
                warnings.append("Nenhuma cena Sentinel-2 encontrada para o NDVI.")
            for feature in selected:
                try:
                    path, meta = _process_ndvi_scene(settings, feature, xs, ys, spacing_m)
                except LandcoverError as exc:
                    warnings.append(f"Cena Sentinel-2 {feature.get('id')} ignorada: {exc}")
                    continue
                scene_paths.append(path)
                scene_meta.append(meta)
            ndvi_meta["window"] = [start.date().isoformat(), now.date().isoformat()]
            ndvi_meta["available_scenes"] = len(features)
            ndvi_meta["selected_scenes"] = len(selected)
            items_path.write_bytes(orjson.dumps(scene_meta, option=orjson.OPT_INDENT_2))
        ndvi_mean, ndvi_valid, ndvi_scene_stats = _compose_ndvi(scene_paths, xs, ys, spacing_m)
        for meta, stats in zip(scene_meta, ndvi_scene_stats, strict=True):
            meta.update(stats)
        ndvi_meta["scenes"] = scene_meta
        ndvi_meta["scenes_used"] = len(scene_paths)
        ndvi_meta["min_valid_fraction"] = NDVI_MIN_VALID_FRACTION

    except httpx.HTTPError as exc:
        raise LandcoverError(f"Falha de rede ao gerar a cobertura: {type(exc).__name__}") from exc
    finally:
        if own_client:
            http.close()

    # Canais finais (fonte principal = Uso do Solo 2019; fallback = WorldCover).
    channels: dict[str, np.ndarray] = {}
    if uso_channels is not None:
        channels["urban_fraction"] = uso_channels["uso_urban_fraction"]
        channels["tree_fraction"] = uso_channels["uso_tree_fraction"]
        channels["herbaceous_fraction"] = uso_channels["uso_herbaceous_fraction"]
        channels["water_fraction"] = uso_channels["uso_water_fraction"]
        channels["bare_fraction"] = uso_channels["uso_bare_fraction"]
        channels["other_fraction"] = uso_channels["uso_other_fraction"]
        primary_source = "Uso do Solo 2019 (data.rio / IPP)"
    else:
        built = wc_channels["wc_built_fraction"]
        tree = wc_channels["wc_tree_fraction"]
        water = wc_channels["wc_water_fraction"]
        channels["urban_fraction"] = built
        channels["tree_fraction"] = tree
        channels["water_fraction"] = water
        channels["herbaceous_fraction"] = np.clip(1.0 - built - tree - water, 0, 1)
        channels["bare_fraction"] = np.full_like(built, np.nan)
        channels["other_fraction"] = np.full_like(built, np.nan)
        primary_source = "ESA WorldCover 2021 (fallback)"
    channels["ndvi_mean"] = ndvi_mean.astype(np.float32)
    channels["ndvi_valid_fraction"] = ndvi_valid.astype(np.float32)
    channels["wc_built_fraction"] = wc_channels["wc_built_fraction"]
    channels["wc_tree_fraction"] = wc_channels["wc_tree_fraction"]
    channels["wc_water_fraction"] = wc_channels["wc_water_fraction"]

    agreement = {
        "urban_vs_worldcover_built_r": _corr(channels["urban_fraction"], channels["wc_built_fraction"]),
        "tree_vs_worldcover_tree_r": _corr(channels["tree_fraction"], channels["wc_tree_fraction"]),
    }

    out_path = settings.landcover_reference_file
    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_path,
        xs=xs,
        ys=ys,
        spacing_m=np.array([spacing_m]),
        **{key: channels[key] for key in LANDCOVER_CHANNELS},
    )
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    metadata = {
        "source": primary_source,
        "attribution": LANDCOVER_ATTRIBUTION,
        "reference_spacing_m": spacing_m,
        "crs_grid": CRS_UTM,
        "grid_shape": [int(len(ys)), int(len(xs))],
        "channels": list(LANDCOVER_CHANNELS),
        "generated_at": _utc_now(),
        "file_sha256": digest,
        "sources": {
            "mapbiomas": mapbiomas_meta,
            "uso_solo_2019": {
                "url": USO_SOLO_2019_URL,
                "license": "Dados públicos da Prefeitura do Rio de Janeiro / data.rio (Ipp)",
                "year": 2019,
                "scale": "1:10.000",
                "available": uso_channels is not None,
                "error": uso_error,
                **(uso_meta or {}),
            },
            "worldcover_2021": {
                "url": WORLDCOVER_2021_URL,
                "license": "ESA WorldCover 2021 v200 — CC BY 4.0",
                "year": 2021,
                "resolution_m": 10,
                **(wc_meta or {}),
                "agreement": agreement,
            },
            "ndvi": ndvi_meta,
        },
        "stats": {
            "inside_urban_fraction_mean": None,
            "primary_source": primary_source,
        },
        "warnings": warnings,
        "note": (
            "Raster de referência alinhado à grade IDW (250 m, EPSG:31983). "
            "urban_fraction/tree_fraction vêm do Uso do Solo 2019; WorldCover 2021 é conferência independente. "
            "NDVI é a mediana de cenas Sentinel-2 L2A com máscara SCL. "
            "MapBiomas C10 não foi usado porque o bucket público negou acesso anônimo (HTTP 403 em 27/12/2026)."
        ),
    }
    # Estatística descritiva dentro do município.
    from shapely import contains_xy

    grid_x, grid_y = np.meshgrid(xs, ys)
    inside = contains_xy(geo.boundary_utm, grid_x, grid_y)
    urban_inside = channels["urban_fraction"][inside]
    metadata["stats"]["inside_urban_fraction_mean"] = (
        round(float(np.nanmean(urban_inside)), 4) if np.isfinite(urban_inside).any() else None
    )
    metadata["stats"]["inside_tree_fraction_mean"] = (
        round(float(np.nanmean(channels["tree_fraction"][inside])), 4)
        if np.isfinite(channels["tree_fraction"][inside]).any()
        else None
    )
    metadata["stats"]["inside_ndvi_mean"] = (
        round(float(np.nanmean(channels["ndvi_mean"][inside])), 4)
        if np.isfinite(channels["ndvi_mean"][inside]).any()
        else None
    )
    settings.landcover_meta_file.write_bytes(orjson.dumps(metadata, option=orjson.OPT_INDENT_2))
    return LandcoverReference(xs=xs, ys=ys, channels=channels, spacing_m=spacing_m, metadata=metadata)


def load_reference_landcover(settings: Settings) -> LandcoverReference:
    path = settings.landcover_reference_file
    if not path.exists():
        raise LandcoverError(
            f"Cobertura de referência ausente em {path}. Rode `uv run ilhas cobertura` (com internet)."
        )
    try:
        with np.load(path) as data:
            xs = data["xs"].astype(float)
            ys = data["ys"].astype(float)
            spacing = float(data["spacing_m"][0])
            channels = {key: data[key].astype(float) for key in LANDCOVER_CHANNELS if key in data}
    except (OSError, KeyError, ValueError) as exc:
        raise LandcoverError(f"Cobertura de referência inválida em {path}: {exc}") from exc
    metadata: dict = {}
    if settings.landcover_meta_file.exists():
        try:
            metadata = orjson.loads(settings.landcover_meta_file.read_bytes())
        except orjson.JSONDecodeError:
            metadata = {}
    return LandcoverReference(xs=xs, ys=ys, channels=channels, spacing_m=spacing, metadata=metadata)


def resample_landcover_channel(
    ref: LandcoverReference,
    array: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
) -> np.ndarray:
    """Reamostra um canal para outra grade (bilinear; NaNs preservados)."""
    if len(xs) == len(ref.xs) and len(ys) == len(ref.ys) and np.allclose(xs, ref.xs) and np.allclose(ys, ref.ys):
        return np.asarray(array, dtype=float).copy()
    from .dem import bilinear_sample_grid

    grid_x, grid_y = np.meshgrid(np.asarray(xs, float), np.asarray(ys, float))
    finite = np.isfinite(array)
    filled = np.where(finite, array, 0.0)
    sampled = bilinear_sample_grid(ref.xs, ref.ys, filled, grid_x, grid_y)
    weight = bilinear_sample_grid(ref.xs, ref.ys, finite.astype(float), grid_x, grid_y)
    return np.divide(sampled, weight, out=np.full(sampled.shape, np.nan), where=weight > 0)


def landcover_for_grid(ref: LandcoverReference, xs: np.ndarray, ys: np.ndarray) -> dict[str, np.ndarray]:
    """Canais de cobertura na grade do IDW (mesma resolução ou reamostrados)."""
    return {key: resample_landcover_channel(ref, value, xs, ys) for key, value in ref.channels.items()}


def landcover_summary(metadata: dict) -> dict:
    """Resumo compacto para o manifesto (sem listas longas)."""
    sources = metadata.get("sources", {})
    ndvi = sources.get("ndvi", {})
    return {
        "source": metadata.get("source"),
        "attribution": metadata.get("attribution"),
        "reference_spacing_m": metadata.get("reference_spacing_m"),
        "generated_at": metadata.get("generated_at"),
        "channels": metadata.get("channels", []),
        "mapbiomas": {
            "status": sources.get("mapbiomas", {}).get("status"),
            "used": False,
        },
        "uso_solo_2019": {
            "available": sources.get("uso_solo_2019", {}).get("available"),
            "year": sources.get("uso_solo_2019", {}).get("year"),
        },
        "worldcover_2021": {
            "year": 2021,
            "agreement": sources.get("worldcover_2021", {}).get("agreement"),
        },
        "ndvi": {
            "provider": ndvi.get("provider"),
            "window": ndvi.get("window"),
            "scenes_used": ndvi.get("scenes_used", 0),
            "resolution_m": ndvi.get("resolution_m"),
        },
        "stats": metadata.get("stats", {}),
        "warnings": metadata.get("warnings", []),
        "note": metadata.get("note"),
    }


def load_landcover_summary(settings: Settings) -> dict | None:
    if not settings.landcover_meta_file.exists():
        return None
    try:
        metadata = orjson.loads(settings.landcover_meta_file.read_bytes())
    except orjson.JSONDecodeError:
        return None
    return landcover_summary(metadata)


# Reexporta para uso em testes e no pipeline.
__all__ = [
    "LandcoverError",
    "LandcoverReference",
    "build_reference_landcover",
    "fill_nan_nearest",
    "landcover_for_grid",
    "landcover_summary",
    "load_landcover_summary",
    "load_reference_landcover",
    "resample_landcover_channel",
]
