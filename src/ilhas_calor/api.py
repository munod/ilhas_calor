"""API FastAPI: manifesto, GeoJSONs, build estático e refresh automático em background."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import orjson
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import Settings
from .pipeline import SNAPSHOT_ID_RE

logger = logging.getLogger(__name__)

SNAPSHOT_ARTIFACTS = {
    "surface.geojson": "application/geo+json",
    "surface-anomaly.geojson": "application/geo+json",
    "stations.geojson": "application/geo+json",
    "bairros.json": "application/json",
}
NO_CACHE = {"Cache-Control": "no-cache"}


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


def _refresh_once(settings: Settings) -> None:
    from .pipeline import BuildOptions, build_snapshots

    build_snapshots(
        settings,
        BuildOptions(
            offline=False,
            demo_sensors=settings.demo_sensors,
            use_open_meteo=True,
        ),
    )


async def _refresh_loop(settings: Settings) -> None:
    interval = max(60, int(settings.refresh_minutes * 60))
    while True:
        age = _manifest_age_seconds(settings)
        if age is not None and age < interval:
            await asyncio.sleep(interval - age)
        try:
            await asyncio.to_thread(_refresh_once, settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Falha no refresh automático do mapa; mantendo o build anterior")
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

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        task: asyncio.Task | None = None
        if settings.refresh_minutes > 0:
            task = asyncio.create_task(_refresh_loop(settings), name="ilhas-refresh")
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
        return {
            "status": "ok",
            "version": __version__,
            "refresh_minutes": settings.refresh_minutes,
            "generated_at": manifest.get("generated_at") if manifest else None,
            "latest_snapshot_id": manifest.get("latest_snapshot_id") if manifest else None,
        }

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


app = create_app()
