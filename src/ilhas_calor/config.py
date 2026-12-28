from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Limites das faixas térmicas absolutas em °C. O primeiro e o último intervalo são abertos.
BAND_THRESHOLDS: tuple[float, ...] = (22.0, 24.0, 26.0, 28.0, 30.0, 32.0, 34.0, 36.0)

# Paleta sequencial de alto contraste para fundo escuro (azul = frio, vermelho = quente).
BAND_COLORS: tuple[str, ...] = (
    "#3b5bdb",
    "#2b8aed",
    "#1fb6c9",
    "#4cc9a0",
    "#f2cf4a",
    "#ffb020",
    "#ff7a2f",
    "#ef4444",
    "#c81e4a",
)

# Anomalia em relação à média da área municipal: faixas de 1 °C, paleta divergente.
ANOMALY_THRESHOLDS: tuple[float, ...] = (-3.0, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0)
ANOMALY_COLORS: tuple[str, ...] = (
    "#1d4ed8",
    "#3b82f6",
    "#38bdf8",
    "#7c8aa0",
    "#fbbf24",
    "#fb923c",
    "#f43f5e",
    "#b91c1c",
)

DEM_TILES: tuple[str, ...] = ("S23W043", "S23W044", "S24W043", "S24W044")
DEM_ATTRIBUTION = (
    "SRTM / Skadi Terrain Tiles (Mapzen) via AWS Open Data · "
    "https://registry.opendata.aws/terrain-tiles/ · tiles: S23W043, S23W044, S24W043, S24W044"
)

SOURCE_LABELS: dict[str, str] = {
    "alerta_rio": "Alerta Rio",
    "inmet": "INMET",
    "metar": "METAR",
    "sensor": "Sensor próprio",
    "demo": "Sensor de demonstração",
}

# Sondagem TEMP do Galeão (estação sinótica WMO 83746), usada como diagnóstico e no
# modo experimental de lapse `sounding`.
SOUNDING_STATION = "83746"
SOUNDING_STATION_NAME = "Galeão — Aeroporto Internacional"
# Janela em que o gradiente da sondagem pode ser aplicado no modo `sounding`.
SOUNDING_APPLY_WINDOW_HOURS = 12

# Cobertura da terra, NDVI e covariáveis (além da altitude) na grade de 250 m.
# O MapBiomas Brasil (coleção 10) é tentado primeiro, mas o bucket público passou a
# responder HTTP 403 para acesso anônimo em 27/12/2026; o comando `ilhas cobertura`
# registra a tentativa e usa Uso do Solo 2019 (data.rio/IPP) + ESA WorldCover 2021.
MAPBIOMAS_BRASIL_C10_URL = (
    "https://storage.googleapis.com/mapbiomas-public/initiatives/brasil/"
    "collection_10/lulc/coverage/brazil_coverage_2024.tif"
)
USO_SOLO_2019_URL = "https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Cartografia/Uso_do_Solo/MapServer/10"
SIG_FLORESTA_2018_URL = (
    "https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Meio_Ambiente/SIG_Floresta_2018/MapServer/0"
)
WORLDCOVER_2021_URL = (
    "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
    "ESA_WorldCover_10m_2021_v200_S24W045_Map.tif"
)
EARTH_SEARCH_STAC_URL = "https://earth-search.aws.element84.com/v1/search"
EARTH_SEARCH_SENTINEL2_COLLECTION = "https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a"
PLANETARY_COMPUTER_STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
PLANETARY_COMPUTER_LANDSAT_COLLECTION = (
    "https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2"
)
PLANETARY_COMPUTER_LANDSAT_TOKEN_URL = (
    "https://planetarycomputer.microsoft.com/api/sas/v1/token/landsateuwest/landsat-c2"
)

# Canais do raster de referência rio_cobertura_250m.npz.
LANDCOVER_CHANNELS: tuple[str, ...] = (
    "urban_fraction",
    "tree_fraction",
    "herbaceous_fraction",
    "water_fraction",
    "bare_fraction",
    "other_fraction",
    "ndvi_mean",
    "ndvi_valid_fraction",
    "wc_built_fraction",
    "wc_tree_fraction",
    "wc_water_fraction",
)
LANDCOVER_ATTRIBUTION = (
    "Uso do Solo 2019 (data.rio / IPP, 1:10.000) · ESA WorldCover 2021 v200 (10 m, CC BY 4.0) · "
    "Sentinel-2 L2A NDVI (Copernicus, Earth Search AWS)"
)
NDVI_WINDOW_DAYS = 365
NDVI_DEFAULT_SCENES = 12

# Covariável experimental na interpolação (Regression Kriging simplificado).
COVARIATE_MODES: tuple[str, ...] = ("off", "urban", "ndvi", "both")
COVARIATE_RIDGE_LAMBDA = 1.0
COVARIATE_MAX_EFFECT_C = 4.0
COVARIATE_SMOOTH_RADIUS_M = 500.0
COVARIATE_MIN_REAL_STATIONS = 8
COVARIATE_MIN_CITY_REAL_STATIONS = 3
COVARIATE_MIN_STD: dict[str, float] = {"urban": 0.08, "ndvi": 0.05}
COVARIATE_SIGNS: dict[str, int] = {"urban": 1, "ndvi": -1}
COVARIATE_LABELS: dict[str, str] = {"urban": "cobertura urbana", "ndvi": "NDVI"}
COVARIATE_CHANNELS: dict[str, str] = {"urban": "urban_fraction", "ndvi": "ndvi_mean"}

REFERENCE_POINT = {
    "name": "Centro do Rio de Janeiro",
    "latitude": -22.9035,
    "longitude": -43.1729,
}


def _signed(value: float) -> str:
    if value == 0:
        return "0"
    return f"{value:+g}".replace("-", "−")


class Settings(BaseSettings):
    """Configuração carregada do ambiente e de um eventual arquivo .env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    data_dir: Path = Field(
        default=Path("data"),
        validation_alias=AliasChoices("ILHAS_DATA_DIR", "DATA_DIR"),
    )
    web_dir: Path = Field(
        default=Path("web/dist"),
        validation_alias=AliasChoices("ILHAS_WEB_DIR", "WEB_DIR"),
    )
    demo_sensors: bool = Field(
        default=True,
        validation_alias=AliasChoices("ILHAS_DEMO_SENSORS", "DEMO_SENSORS"),
    )
    inmet_token: str = Field(
        default="",
        validation_alias=AliasChoices("INMET_TOKEN", "ILHAS_INMET_TOKEN"),
    )
    redemet_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("REDEMET_API_KEY", "ILHAS_REDEMET_API_KEY"),
    )
    cors_origins: str = Field(
        default="",
        validation_alias=AliasChoices("ILHAS_CORS_ORIGINS", "CORS_ORIGINS"),
    )
    user_agent: str = "ilhas-calor-rio/0.2 (projeto de monitoramento urbano)"
    request_timeout_s: float = 25.0

    idw_power: float = 2.0
    grid_spacing_m: float = 250.0
    min_stations_for_surface: int = 3
    sensor_window_minutes: int = 8
    # Ingestão HTTP de sensores próprios: token compartilhado ou mapa estação:token.
    sensor_token: str = Field(
        default="",
        validation_alias=AliasChoices("ILHAS_SENSOR_TOKEN", "SENSOR_TOKEN"),
    )
    sensor_tokens: str = Field(
        default="",
        validation_alias=AliasChoices("ILHAS_SENSOR_TOKENS", "SENSOR_TOKENS"),
    )
    sensor_rate_limit_per_minute: int = Field(
        default=120,
        validation_alias=AliasChoices("ILHAS_SENSOR_RATE_LIMIT", "SENSOR_RATE_LIMIT"),
    )

    # Correção altimétrica: Γ em °C/km. "fixed" usa o valor abaixo; "regression" tenta
    # estimar o gradiente local por regressão linear (com salvaguardas).
    lapse_rate_c_per_km: float = Field(
        default=6.5,
        validation_alias=AliasChoices("ILHAS_LAPSE_RATE_C_PER_KM", "LAPSE_RATE_C_PER_KM"),
    )
    lapse_mode: str = Field(
        default="fixed",
        validation_alias=AliasChoices("ILHAS_LAPSE_MODE", "LAPSE_MODE"),
    )
    # Covariável experimental (cobertura urbana/NDVI) na interpolação: "off" mantém
    # apenas altitude + IDW dos resíduos. Valores: off, urban, ndvi, both.
    covariate_mode: str = Field(
        default="off",
        validation_alias=AliasChoices("ILHAS_COVARIATE_MODE", "COVARIATE_MODE"),
    )

    # Cache bruto das fontes (minutos) e intervalo do refresh automático do servidor.
    cache_ttl_minutes: int = Field(
        default=15,
        validation_alias=AliasChoices("ILHAS_CACHE_TTL_MINUTES", "CACHE_TTL_MINUTES"),
    )
    sounding_cache_minutes: int = Field(
        default=360,
        validation_alias=AliasChoices("ILHAS_SOUNDING_CACHE_MINUTES", "SOUNDING_CACHE_MINUTES"),
    )
    refresh_minutes: int = Field(
        default=20,
        validation_alias=AliasChoices("ILHAS_REFRESH_MINUTES", "REFRESH_MINUTES"),
    )
    # Logs: nível, arquivo (relativo a data_dir; vazio/"-"/"none"/"off" desativa) e rotação.
    log_level: str = Field(
        default="INFO",
        validation_alias=AliasChoices("ILHAS_LOG_LEVEL", "LOG_LEVEL"),
    )
    log_file: str = Field(
        default="logs/ilhas.log",
        validation_alias=AliasChoices("ILHAS_LOG_FILE", "LOG_FILE"),
    )
    log_max_mb: int = Field(
        default=10,
        validation_alias=AliasChoices("ILHAS_LOG_MAX_MB", "LOG_MAX_MB"),
    )
    log_backups: int = Field(
        default=5,
        validation_alias=AliasChoices("ILHAS_LOG_BACKUPS", "LOG_BACKUPS"),
    )
    metar_hours: int = Field(
        default=18,
        validation_alias=AliasChoices("ILHAS_METAR_HOURS", "METAR_HOURS"),
    )
    metar_noaa_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("ILHAS_METAR_NOAA_ENABLED", "METAR_NOAA_ENABLED"),
    )

    @property
    def reference_dir(self) -> Path:
        return self.data_dir / "reference"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def sensors_file(self) -> Path:
        return self.data_dir / "sensors.csv"

    @property
    def sensors_lock_file(self) -> Path:
        return self.data_dir / ".sensors.lock"

    def sensor_token_map(self) -> dict[str, str]:
        """Mapa estação → token a partir de ILHAS_SENSOR_TOKENS ("id:token,id2:token2")."""
        mapping: dict[str, str] = {}
        raw = str(self.sensor_tokens or "").replace(";", ",").replace("\n", ",")
        for part in raw.split(","):
            item = part.strip()
            if not item:
                continue
            if ":" in item:
                station, token = item.split(":", 1)
            elif "=" in item:
                station, token = item.split("=", 1)
            else:
                continue
            station, token = station.strip(), token.strip()
            if station and token:
                mapping[station] = token
        return mapping

    def sensor_ingest_enabled(self) -> bool:
        return bool(str(self.sensor_token or "").strip() or self.sensor_token_map())

    def sensor_secret_values(self) -> list[str]:
        """Valores de token de sensor que nunca devem aparecer em logs/histórico."""
        values = [str(self.sensor_token or "").strip(), *self.sensor_token_map().values()]
        return [value for value in values if value]

    @property
    def dem_reference_file(self) -> Path:
        return self.reference_dir / "rio_dem_250m.npz"

    @property
    def dem_tiles_dir(self) -> Path:
        return self.raw_dir / "dem" / "skadi"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def log_file_path(self) -> Path | None:
        """Caminho absoluto do arquivo de log, ou None quando o log em arquivo está desativado."""
        value = str(self.log_file or "").strip()
        if value.lower() in ("", "-", "none", "off", "false", "0"):
            return None
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = self.data_dir / path
        return path

    @property
    def build_history_file(self) -> Path:
        return self.logs_dir / "builds.jsonl"

    @property
    def landcover_reference_file(self) -> Path:
        return self.reference_dir / "rio_cobertura_250m.npz"

    @property
    def landcover_meta_file(self) -> Path:
        return self.reference_dir / "rio_cobertura_250m_meta.json"

    @property
    def landcover_raw_dir(self) -> Path:
        return self.raw_dir / "cobertura"

    @property
    def lst_reference_file(self) -> Path:
        return self.reference_dir / "rio_lst_250m.npz"

    @property
    def lst_meta_file(self) -> Path:
        return self.reference_dir / "rio_lst_250m_meta.json"

    @property
    def lst_validation_file(self) -> Path:
        return self.reference_dir / "rio_lst_validation.json"

    @property
    def lst_raw_dir(self) -> Path:
        return self.raw_dir / "lst"


def bands_spec() -> list[dict]:
    """Faixas térmicas absolutas com rótulo, rótulo curto e cor."""
    edges = [None, *BAND_THRESHOLDS, None]
    bands: list[dict] = []
    for index, color in enumerate(BAND_COLORS):
        low, high = edges[index], edges[index + 1]
        if low is None:
            label = f"< {high:g} °C"
            short = f"<{high:g}"
        elif high is None:
            label = f"≥ {low:g} °C"
            short = f"≥{low:g}"
        else:
            label = f"{low:g}–{high:g} °C"
            short = f"{low:g}–{high:g}"
        bands.append(
            {
                "index": index,
                "min_c": low,
                "max_c": high,
                "label": label,
                "short": short,
                "color": color,
            }
        )
    return bands


def anomaly_bands_spec() -> list[dict]:
    """Faixas de anomalia em relação à média da área municipal."""
    edges = [None, *ANOMALY_THRESHOLDS, None]
    bands: list[dict] = []
    for index, color in enumerate(ANOMALY_COLORS):
        low, high = edges[index], edges[index + 1]
        if low is None:
            label = f"< {_signed(high)} °C"
            short = f"<{_signed(high)}"
        elif high is None:
            label = f"≥ {_signed(low)} °C"
            short = f"≥{_signed(low)}"
        else:
            label = f"{_signed(low)} a {_signed(high)} °C"
            short = f"{_signed(low)} a {_signed(high)}"
        bands.append(
            {
                "index": index,
                "min_c": low,
                "max_c": high,
                "label": label,
                "short": short,
                "color": color,
            }
        )
    return bands
