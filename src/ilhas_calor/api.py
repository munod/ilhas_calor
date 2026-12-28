"""API FastAPI: manifesto, GeoJSONs, build estático e refresh automático em background."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import math
import os
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import orjson
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import __version__
from .config import Settings
from .logging_setup import settings_redactor
from .pipeline import SNAPSHOT_ID_RE
from .sensors_store import SensorStoreError, SlidingWindowRateLimiter, append_sensor_reading
from .timeutil import LOCAL_TZ

logger = logging.getLogger(__name__)

SNAPSHOT_ARTIFACTS = {
    "surface.geojson": "application/geo+json",
    "surface-anomaly.geojson": "application/geo+json",
    "stations.geojson": "application/geo+json",
    "bairros.json": "application/json",
}
NO_CACHE = {"Cache-Control": "no-cache"}
SENSOR_MAX_FUTURE_MINUTES = 10


class SensorObservationIn(BaseModel):
    """Leitura enviada por um sensor próprio via POST /api/sensors/observations."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

    station_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    name: str | None = Field(default=None, max_length=120)
    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    observed_at: datetime
    temperature_c: float = Field(ge=-10.0, le=55.0)
    humidity_pct: float | None = Field(default=None, ge=0.0, le=100.0)

    @field_validator("observed_at")
    @classmethod
    def _ensure_timezone(cls, value: datetime) -> datetime:
        # Sem offset, vale o horário de Brasília (mesma regra do CSV de sensores).
        if value.tzinfo is None:
            return value.replace(tzinfo=LOCAL_TZ)
        return value.astimezone(UTC)


def _utc_iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _extract_sensor_token(authorization: str | None, x_sensor_token: str | None) -> str | None:
    if authorization:
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()
        return None
    if x_sensor_token:
        return x_sensor_token.strip() or None
    return None


def _sensor_authorized(settings: Settings, station_id: str, token: str) -> bool:
    """Confere o token contra o mapa por estação e/ou o token compartilhado (tempo constante)."""
    presented = token.encode("utf-8")
    per_station = settings.sensor_token_map().get(station_id)
    if per_station and hmac.compare_digest(presented, per_station.encode("utf-8")):
        return True
    shared = str(settings.sensor_token or "").strip()
    return bool(shared) and hmac.compare_digest(presented, shared.encode("utf-8"))


def _sensor_auth_mode(settings: Settings) -> str:
    has_shared = bool(str(settings.sensor_token or "").strip())
    has_map = bool(settings.sensor_token_map())
    if has_shared and has_map:
        return "shared+per_station"
    if has_map:
        return "per_station"
    if has_shared:
        return "shared"
    return "disabled"


def _read_manifest(settings: Settings, *, retries: int = 3) -> dict | None:
    path = settings.processed_dir / "manifest.json"
    for attempt in range(retries):
        if path.exists():
            try:
                return orjson.loads(path.read_bytes())
            except orjson.JSONDecodeError:
                logger.exception("Manifesto inválido em %s", path)
                return None
        # Durante a troca atômica do diretório processado o arquivo pode sumir por instantes.
        if attempt + 1 < retries:
            time.sleep(0.06)
    return None


def _manifest_age_seconds(settings: Settings) -> float | None:
    manifest = _read_manifest(settings, retries=1)
    if manifest is None:
        return None
    generated_at = manifest.get("generated_at")
    if not generated_at:
        return None
    try:
        moment = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None
    return max(0.0, (datetime.now(tz=UTC) - moment).total_seconds())


def _utc_now_iso() -> str:
    return datetime.now(tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _refresh_once(settings: Settings) -> dict:
    from .pipeline import BuildOptions, build_snapshots

    return build_snapshots(
        settings,
        BuildOptions(
            offline=False,
            demo_sensors=settings.demo_sensors,
            use_open_meteo=True,
        ),
    )


def _new_refresh_state(settings: Settings) -> dict:
    return {
        "enabled": settings.refresh_minutes > 0,
        "interval_minutes": settings.refresh_minutes,
        "in_progress": False,
        "last_attempt_at": None,
        "last_success_at": None,
        "last_duration_s": None,
        "last_error": None,
        "last_snapshot_id": None,
    }


async def _perform_refresh(settings: Settings, state: dict) -> None:
    """Executa um ciclo de refresh, registrando estado e logs (testável isoladamente)."""
    started = time.monotonic()
    state.update({"in_progress": True, "last_attempt_at": _utc_now_iso(), "last_error": None})
    logger.info("Refresh automático iniciado (intervalo=%s min)", settings.refresh_minutes)
    try:
        manifest = await asyncio.to_thread(_refresh_once, settings)
    except asyncio.CancelledError:
        state["in_progress"] = False
        raise
    except Exception as exc:
        elapsed = time.monotonic() - started
        state.update(
            {
                "in_progress": False,
                "last_duration_s": round(elapsed, 2),
                "last_error": settings_redactor(settings).redact(f"{type(exc).__name__}: {exc}"),
            }
        )
        logger.exception("Falha no refresh automático do mapa após %.2fs; mantendo o build anterior", elapsed)
    else:
        elapsed = time.monotonic() - started
        state.update(
            {
                "in_progress": False,
                "last_duration_s": round(elapsed, 2),
                "last_success_at": _utc_now_iso(),
                "last_error": None,
                "last_snapshot_id": manifest.get("latest_snapshot_id"),
            }
        )
        logger.info(
            "Refresh automático concluído em %.2fs: %d snapshot(s), último=%s",
            elapsed,
            len(manifest.get("snapshots", [])),
            manifest.get("latest_snapshot_id"),
        )


async def _refresh_loop(settings: Settings, state: dict) -> None:
    interval = max(60, int(settings.refresh_minutes * 60))
    while True:
        age = _manifest_age_seconds(settings)
        if age is not None and age < interval:
            await asyncio.sleep(interval - age)
        await _perform_refresh(settings, state)
        await asyncio.sleep(interval)


def _configured_origins(settings: Settings) -> list[str]:
    origins = ["http://localhost:5173", "http://127.0.0.1:5173"]
    if settings.cors_origins.strip():
        origins.extend(origin.strip() for origin in settings.cors_origins.split(",") if origin.strip())
    return origins


def _not_built() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="Mapa ainda não foi gerado. Execute `uv run ilhas build` e recarregue a página.",
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    refresh_state = _new_refresh_state(settings)
    sensor_rate_limiter = SlidingWindowRateLimiter(settings.sensor_rate_limit_per_minute)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task: asyncio.Task | None = None
        if settings.refresh_minutes > 0:
            task = asyncio.create_task(_refresh_loop(settings, refresh_state), name="ilhas-refresh")
            logger.info("Refresh automático ativo a cada %s min", settings.refresh_minutes)
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(
        title="Ilhas de Calor — Rio de Janeiro",
        version=__version__,
        description=(
            "API de temperatura do ar interpolada por IDW com correção altimétrica, "
            "faixas térmicas absolutas e anomalia em relação à média da cidade."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_configured_origins(settings),
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict:
        manifest = _read_manifest(settings, retries=1)
        log_path = settings.log_file_path
        return {
            "status": "ok",
            "version": __version__,
            "refresh_minutes": settings.refresh_minutes,
            "generated_at": manifest.get("generated_at") if manifest else None,
            "latest_snapshot_id": manifest.get("latest_snapshot_id") if manifest else None,
            "refresh": dict(refresh_state),
            "log_file": str(log_path) if log_path is not None else None,
            "sensor_ingest": {
                "enabled": settings.sensor_ingest_enabled(),
                "auth": _sensor_auth_mode(settings),
                "stations_configured": sorted(settings.sensor_token_map().keys()),
                "rate_limit_per_minute": settings.sensor_rate_limit_per_minute,
                "max_future_minutes": SENSOR_MAX_FUTURE_MINUTES,
            },
        }

    @app.post(
        "/api/sensors/observations",
        status_code=201,
        summary="Recebe uma leitura de sensor próprio",
        responses={
            200: {"description": "Leitura idêntica já existente (duplicata idempotente)."},
            401: {"description": "Token ausente ou inválido."},
            422: {"description": "Leitura inválida."},
            429: {"description": "Limite de requisições por minuto excedido."},
            503: {"description": "Ingestão de sensores desativada (nenhum token configurado)."},
        },
    )
    def ingest_sensor_observation(
        payload: SensorObservationIn,
        authorization: str | None = Header(default=None),
        x_sensor_token: str | None = Header(default=None, alias="X-Sensor-Token"),
    ) -> JSONResponse:
        if not settings.sensor_ingest_enabled():
            raise HTTPException(
                status_code=503,
                detail="Ingestão de sensores desativada. Configure ILHAS_SENSOR_TOKEN no servidor.",
            )
        token = _extract_sensor_token(authorization, x_sensor_token)
        if not token:
            raise HTTPException(
                status_code=401,
                detail="Token do sensor ausente. Envie Authorization: Bearer <token> ou X-Sensor-Token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not _sensor_authorized(settings, payload.station_id, token):
            logger.warning(
                "Leitura de sensor rejeitada: token inválido para station_id=%s", payload.station_id
            )
            raise HTTPException(
                status_code=401,
                detail="Token do sensor inválido.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        observed_utc = payload.observed_at.astimezone(UTC)
        now = datetime.now(tz=UTC)
        if observed_utc > now + timedelta(minutes=SENSOR_MAX_FUTURE_MINUTES):
            raise HTTPException(
                status_code=422,
                detail=(
                    "observed_at está no futuro (além de "
                    f"{SENSOR_MAX_FUTURE_MINUTES} min de tolerância)."
                ),
            )

        token_fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
        allowed, retry_after = sensor_rate_limiter.allow(f"{token_fingerprint}:{payload.station_id}")
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Limite de leituras por minuto excedido para esta estação.",
                headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
            )

        name = (payload.name or "").strip() or payload.station_id
        reading = {
            "station_id": payload.station_id,
            "name": name,
            "latitude": float(payload.latitude),
            "longitude": float(payload.longitude),
            "observed_at": observed_utc,
            "temperature_c": float(payload.temperature_c),
            "humidity_pct": None if payload.humidity_pct is None else float(payload.humidity_pct),
        }
        try:
            status, _details = append_sensor_reading(settings, reading)
        except SensorStoreError as exc:
            logger.error("Falha ao armazenar leitura de sensor de %s: %s", payload.station_id, exc)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OSError as exc:  # pragma: no cover - disco/permissão
            logger.error(
                "Falha de E/S ao armazenar leitura de sensor de %s: %s",
                payload.station_id,
                type(exc).__name__,
            )
            raise HTTPException(status_code=500, detail="Não foi possível armazenar a leitura.") from exc

        http_status = 200 if status == "duplicate" else 201
        logger.info(
            "Leitura de sensor recebida: station_id=%s observed_at=%s temperature_c=%.2f status=%s",
            payload.station_id,
            _utc_iso(observed_utc),
            reading["temperature_c"],
            status,
        )
        return JSONResponse(
            status_code=http_status,
            content={
                "status": status,
                "station_id": payload.station_id,
                "observed_at": _utc_iso(observed_utc),
                "temperature_c": round(reading["temperature_c"], 2),
                "humidity_pct": None
                if reading["humidity_pct"] is None
                else round(reading["humidity_pct"], 2),
                "duplicate": status == "duplicate",
            },
        )

    @app.get("/api/manifest")
    def manifest() -> Response:
        path = settings.processed_dir / "manifest.json"
        if not path.exists():
            raise _not_built()
        return Response(content=path.read_bytes(), media_type="application/json", headers=NO_CACHE)

    @app.get("/api/snapshots/{snapshot_id}/{artifact}")
    def snapshot_artifact(snapshot_id: str, artifact: str) -> FileResponse:
        if not SNAPSHOT_ID_RE.match(snapshot_id) or artifact not in SNAPSHOT_ARTIFACTS:
            raise HTTPException(status_code=404, detail="Artefato não encontrado.")
        current = _read_manifest(settings)
        if current is None:
            raise _not_built()
        valid_ids = {snap["id"] for snap in current.get("snapshots", [])}
        if snapshot_id not in valid_ids:
            raise HTTPException(status_code=404, detail="Snapshot não encontrado.")
        path: Path = settings.processed_dir / "snapshots" / snapshot_id / artifact
        if not path.exists():
            raise HTTPException(status_code=404, detail="Snapshot não encontrado.")
        return FileResponse(path, media_type=SNAPSHOT_ARTIFACTS[artifact], headers=NO_CACHE)

    def _reference_file(name: str) -> FileResponse:
        path = settings.processed_dir / name
        if not path.exists():
            raise _not_built()
        return FileResponse(path, media_type="application/geo+json", headers=NO_CACHE)

    @app.get("/api/bairros.geojson")
    def bairros() -> FileResponse:
        return _reference_file("bairros.geojson")

    @app.get("/api/municipio.geojson")
    def municipio() -> FileResponse:
        return _reference_file("municipio.geojson")

    web_dir = settings.web_dir
    index_file = web_dir / "index.html"
    if index_file.exists():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    else:

        @app.get("/")
        def root_placeholder() -> dict:
            return {
                "name": "Ilhas de Calor — Rio de Janeiro",
                "api": "/api/manifest",
                "frontend": f"Build do frontend não encontrado em {web_dir}. Execute `cd web && npm run build`.",
            }

    return app


_startup_settings = Settings()
if os.environ.get("ILHAS_CONFIGURE_LOGGING") == "1":
    # Subprocesso do `ilhas serve --reload`: reconfigura os handlers ao importar a API.
    from .logging_setup import configure_logging

    configure_logging(_startup_settings)
app = create_app(_startup_settings)
