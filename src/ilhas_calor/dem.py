"""Modelo digital de elevação (SRTM/Skadi) para a correção altimétrica.

Os tiles HGT de 1 arco-segundo (~30 m) são baixados uma única vez para
data/raw/dem/skadi. O build usa um raster de referência de 250 m alinhado à
grade do IDW (data/reference/rio_dem_250m.npz), que pode ser reamostrado para
outros espaçamentos sem acesso à rede.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import orjson

from .config import DEM_ATTRIBUTION, DEM_TILES, Settings
from .geo import CRS_UTM, TO_WGS84, build_grid_axes, load_geo_context

logger = logging.getLogger(__name__)

SKADI_BASE_URL = "https://s3.amazonaws.com/elevation-tiles-prod/skadi"
SKADI_BAND_URL = SKADI_BASE_URL + "/{band}/{tile}.hgt.gz"
HGT_SIZE = 3601
HGT_PIXELS_PER_DEGREE = 3600.0


class DemError(RuntimeError):
    """Erro ao baixar, ler ou amostrar o DEM."""


@dataclass
class DemReference:
    xs: np.ndarray
    ys: np.ndarray
    elevation_m: np.ndarray
    spacing_m: float
    metadata: dict


def download_dem_tiles(settings: Settings, *, offline: bool = False, client: httpx.Client | None = None) -> list[Path]:
    tiles_dir = settings.dem_tiles_dir
    tiles_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    own_client = client is None
    http = client or httpx.Client(timeout=180.0, follow_redirects=True)
    try:
        for tile in DEM_TILES:
            path = tiles_dir / f"{tile}.hgt.gz"
            if path.exists() and path.stat().st_size > 10_000:
                paths.append(path)
                continue
            if offline:
                raise DemError(
                    f"Tile DEM ausente em {path}. Rode `uv run ilhas dem` com internet ou remova --offline."
                )
            url = SKADI_BAND_URL.format(band=tile[:3], tile=tile)
            logger.info("Baixando tile DEM %s...", tile)
            try:
                with http.stream("GET", url) as response:
                    response.raise_for_status()
                    with path.open("wb") as handle:
                        for chunk in response.iter_bytes():
                            handle.write(chunk)
            except httpx.HTTPError as exc:
                path.unlink(missing_ok=True)
                raise DemError(f"Falha ao baixar o tile {tile}: {type(exc).__name__}") from exc
            paths.append(path)
    finally:
        if own_client:
            http.close()
    return paths


def load_hgt(path: Path) -> np.ndarray:
    try:
        with gzip.open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise DemError(f"Não foi possível ler {path}: {exc}") from exc
    expected = HGT_SIZE * HGT_SIZE * 2
    if len(raw) < expected:
        raise DemError(f"Tile HGT inválido ({path}): {len(raw)} bytes, esperado {expected}.")
    array = np.frombuffer(raw[:expected], dtype=">i2").reshape(HGT_SIZE, HGT_SIZE).astype(np.float32)
    # Sem dados/oceano: valores muito negativos viram 0 m (nível do mar).
    array[array < -100.0] = 0.0
    array[array < 0.0] = 0.0
    return array


def _tile_name(lat_floor: int, lon_floor: int) -> str:
    ns = "N" if lat_floor >= 0 else "S"
    ew = "E" if lon_floor >= 0 else "W"
    return f"{ns}{abs(lat_floor):02d}{ew}{abs(lon_floor):03d}"


def sample_dem_lonlat(tiles: dict[str, np.ndarray], lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    """Amostragem bilinear vetorizada em tiles HGT (grade regular de 1°)."""
    lon_arr, lat_arr = np.broadcast_arrays(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    lon_flat = lon_arr.ravel()
    lat_flat = lat_arr.ravel()
    result = np.empty(lon_flat.shape[0], dtype=np.float64)

    lat_floor = np.floor(lat_flat).astype(int)
    lon_floor = np.floor(lon_flat).astype(int)
    keys = np.array([_tile_name(int(la), int(lo)) for la, lo in zip(lat_floor, lon_floor, strict=True)])

    for key in np.unique(keys):
        if key not in tiles:
            raise DemError(f"O ponto consultado cai no tile {key}, que não está em data/raw/dem/skadi.")
        tile = tiles[key]
        selection = keys == key
        tile_lat = lat_floor[selection]
        tile_lon = lon_floor[selection]
        # HGT: linha 0 = borda norte (lat_floor + 1), coluna 0 = borda oeste (lon_floor).
        row = (tile_lat + 1.0 - lat_flat[selection]) * HGT_PIXELS_PER_DEGREE
        col = (lon_flat[selection] - tile_lon) * HGT_PIXELS_PER_DEGREE
        row = np.clip(row, 0.0, HGT_SIZE - 1.0)
        col = np.clip(col, 0.0, HGT_SIZE - 1.0)
        r0 = np.floor(row).astype(int)
        c0 = np.floor(col).astype(int)
        r1 = np.minimum(r0 + 1, HGT_SIZE - 1)
        c1 = np.minimum(c0 + 1, HGT_SIZE - 1)
        fr = row - r0
        fc = col - c0
        v00 = tile[r0, c0]
        v01 = tile[r0, c1]
        v10 = tile[r1, c0]
        v11 = tile[r1, c1]
        value = (v00 * (1 - fc) + v01 * fc) * (1 - fr) + (v10 * (1 - fc) + v11 * fc) * fr
        result[selection] = value
    return np.maximum(result, 0.0).reshape(lon_arr.shape)


def bilinear_sample_grid(xs: np.ndarray, ys: np.ndarray, grid: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Interpola bilinearmente um raster regular (xs, ys, grid) em pontos UTM."""
    x_arr, y_arr = np.broadcast_arrays(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    x_flat = x_arr.ravel()
    y_flat = y_arr.ravel()
    dx = float(xs[1] - xs[0])
    dy = float(ys[1] - ys[0])
    fx = np.clip((x_flat - xs[0]) / dx, 0.0, len(xs) - 1.0)
    fy = np.clip((y_flat - ys[0]) / dy, 0.0, len(ys) - 1.0)
    i0 = np.floor(fx).astype(int)
    j0 = np.floor(fy).astype(int)
    i1 = np.minimum(i0 + 1, len(xs) - 1)
    j1 = np.minimum(j0 + 1, len(ys) - 1)
    tx = fx - i0
    ty = fy - j0
    v00 = grid[j0, i0]
    v01 = grid[j0, i1]
    v10 = grid[j1, i0]
    v11 = grid[j1, i1]
    values = (v00 * (1 - tx) + v01 * tx) * (1 - ty) + (v10 * (1 - tx) + v11 * tx) * ty
    return values.reshape(x_arr.shape)


def compute_dem_on_grid(
    xs_utm: np.ndarray,
    ys_utm: np.ndarray,
    tiles: dict[str, np.ndarray],
) -> np.ndarray:
    grid_x, grid_y = np.meshgrid(np.asarray(xs_utm, float), np.asarray(ys_utm, float))
    lon, lat = TO_WGS84.transform(grid_x, grid_y)
    elevation = sample_dem_lonlat(tiles, lon, lat)
    return np.round(elevation, 1).astype(np.float32)


def build_reference_dem(settings: Settings, spacing_m: float = 250.0, *, offline: bool = False) -> DemReference:
    """Baixa os tiles (se preciso) e grava data/reference/rio_dem_250m.npz + metadados."""
    geo = load_geo_context(settings.reference_dir)
    xs, ys = build_grid_axes(geo.boundary_utm, spacing_m)
    paths = download_dem_tiles(settings, offline=offline)
    tiles = {path.name.split(".")[0]: load_hgt(path) for path in paths}
    elevation = compute_dem_on_grid(xs, ys, tiles)
    out_path = settings.dem_reference_file
    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out_path, xs=xs, ys=ys, elevation_m=elevation, spacing_m=np.array([spacing_m]))
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    metadata = {
        "source": "SRTM / Skadi Terrain Tiles (Mapzen) via AWS Open Data",
        "url": "https://s3.amazonaws.com/elevation-tiles-prod/skadi/",
        "attribution": DEM_ATTRIBUTION,
        "tiles": list(DEM_TILES),
        "reference_spacing_m": spacing_m,
        "crs_grid": CRS_UTM,
        "grid_shape": [int(len(ys)), int(len(xs))],
        "elevation_min_m": round(float(elevation.min()), 1),
        "elevation_max_m": round(float(elevation.max()), 1),
        "file_sha256": digest,
        "generated_at": datetime.now(tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "note": "Raster de referência alinhado à grade IDW; reamostrado bilinearmente para outros espaçamentos.",
    }
    meta_path = settings.reference_dir / "rio_dem_250m_meta.json"
    meta_path.write_bytes(orjson.dumps(metadata, option=orjson.OPT_INDENT_2))
    return DemReference(xs=xs, ys=ys, elevation_m=elevation, spacing_m=spacing_m, metadata=metadata)


def load_reference_dem(settings: Settings) -> DemReference:
    path = settings.dem_reference_file
    if not path.exists():
        raise DemError(
            f"DEM de referência ausente em {path}. Rode `uv run ilhas dem` (com internet) "
            "ou use --lapse-rate 0 para desativar a correção altimétrica."
        )
    try:
        with np.load(path) as data:
            xs = data["xs"].astype(float)
            ys = data["ys"].astype(float)
            elevation = data["elevation_m"].astype(float)
            spacing = float(data["spacing_m"][0])
    except (OSError, KeyError, ValueError) as exc:
        raise DemError(f"DEM de referência inválido em {path}: {exc}") from exc
    meta_path = path.with_name("rio_dem_250m_meta.json")
    metadata: dict = {}
    if meta_path.exists():
        metadata = orjson.loads(meta_path.read_bytes())
    metadata.setdefault("attribution", DEM_ATTRIBUTION)
    metadata.setdefault("tiles", list(DEM_TILES))
    return DemReference(xs=xs, ys=ys, elevation_m=elevation, spacing_m=spacing, metadata=metadata)


def elevation_for_grid(dem: DemReference, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Elevação na grade do IDW: usa o raster de referência direto ou reamostra."""
    if len(xs) == len(dem.xs) and len(ys) == len(dem.ys) and np.allclose(xs, dem.xs) and np.allclose(ys, dem.ys):
        return dem.elevation_m.copy()
    grid_x, grid_y = np.meshgrid(np.asarray(xs, float), np.asarray(ys, float))
    return bilinear_sample_grid(dem.xs, dem.ys, dem.elevation_m, grid_x, grid_y).astype(float)


def elevation_for_points(dem: DemReference, points_xy: np.ndarray) -> np.ndarray:
    points = np.asarray(points_xy, dtype=float).reshape(-1, 2)
    return bilinear_sample_grid(dem.xs, dem.ys, dem.elevation_m, points[:, 0], points[:, 1])


def dem_is_ready(settings: Settings) -> bool:
    return settings.dem_reference_file.exists()
