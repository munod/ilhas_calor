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
    def dem_reference_file(self) -> Path:
        return self.reference_dir / "rio_dem_250m.npz"

    @property
    def dem_tiles_dir(self) -> Path:
        return self.raw_dir / "dem" / "skadi"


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
