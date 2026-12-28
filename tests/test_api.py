from __future__ import annotations

import asyncio
import json
import logging

from fastapi.testclient import TestClient

from ilhas_calor import api
from ilhas_calor.api import _new_refresh_state, _perform_refresh, create_app
from ilhas_calor.config import Settings


def seed_processed(settings: Settings) -> None:
    processed = settings.processed_dir
    snapshot_dir = processed / "snapshots" / "20261227T1600"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "generated_at": "2026-12-27T19:20:00Z",
        "snapshots": [
            {
                "id": "20261227T1600",
                "surface_url": "snapshots/20261227T1600/surface.geojson",
                "bairros_url": "snapshots/20261227T1600/bairros.json",
            }
        ],
        "latest_snapshot_id": "20261227T1600",
    }
    (processed / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (snapshot_dir / "surface.geojson").write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    (snapshot_dir / "surface-anomaly.geojson").write_text(
        '{"type":"FeatureCollection","features":[]}', encoding="utf-8"
    )
    (snapshot_dir / "stations.geojson").write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    (snapshot_dir / "bairros.json").write_text('{"snapshot_id":"20261227T1600","bairros":[]}', encoding="utf-8")
    (processed / "bairros.geojson").write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    (processed / "municipio.geojson").write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")


def test_api_returns_503_before_first_build(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    assert client.get("/api/health").status_code == 200
    response = client.get("/api/manifest")
    assert response.status_code == 503
    assert "ilhas build" in response.json()["detail"]
    assert client.get("/api/snapshots/20261227T1600/surface.geojson").status_code == 503
    root = client.get("/")
    assert root.status_code == 200
    assert "frontend" in root.json()


def test_api_serves_manifest_snapshots_and_geojson(settings: Settings) -> None:
    seed_processed(settings)
    client = TestClient(create_app(settings))

    manifest = client.get("/api/manifest")
    assert manifest.status_code == 200
    assert manifest.json()["latest_snapshot_id"] == "20261227T1600"
    assert manifest.headers["cache-control"] == "no-cache"

    surface = client.get("/api/snapshots/20261227T1600/surface.geojson")
    assert surface.status_code == 200
    assert surface.headers["content-type"].startswith("application/geo+json")
    assert surface.json()["type"] == "FeatureCollection"

    anomaly = client.get("/api/snapshots/20261227T1600/surface-anomaly.geojson")
    assert anomaly.status_code == 200
    assert anomaly.headers["content-type"].startswith("application/geo+json")
    assert anomaly.json()["type"] == "FeatureCollection"

    stations = client.get("/api/snapshots/20261227T1600/stations.geojson")
    assert stations.status_code == 200
    assert stations.json()["features"] == []

    diagnostics = client.get("/api/snapshots/20261227T1600/bairros.json")
    assert diagnostics.status_code == 200
    assert diagnostics.headers["content-type"].startswith("application/json")
    assert diagnostics.json()["snapshot_id"] == "20261227T1600"

    assert client.get("/api/bairros.geojson").status_code == 200
    assert client.get("/api/municipio.geojson").status_code == 200

    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["refresh_minutes"] == 0
    assert health["latest_snapshot_id"] == "20261227T1600"
    refresh = health["refresh"]
    assert refresh["enabled"] is False
    assert refresh["interval_minutes"] == 0
    assert refresh["in_progress"] is False
    assert refresh["last_attempt_at"] is None
    assert refresh["last_success_at"] is None
    assert refresh["last_error"] is None
    assert refresh["last_snapshot_id"] is None
    assert health["log_file"].endswith("logs/ilhas.log")
    assert health["sensor_ingest"]["enabled"] is False
    assert health["sensor_ingest"]["auth"] == "disabled"


def test_api_rejects_unknown_snapshot_and_arbitrary_artifacts(settings: Settings) -> None:
    seed_processed(settings)
    # Um arquivo que não deve ser exposto pelo endpoint de snapshots.
    (settings.processed_dir / "snapshots" / "20261227T1600" / "manifest.json").write_text("{}")
    client = TestClient(create_app(settings))

    assert client.get("/api/snapshots/20261227T9999/surface.geojson").status_code == 404
    assert client.get("/api/snapshots/20261227T1600/manifest.json").status_code == 404
    assert client.get("/api/snapshots/..%2F..%2Fmanifest.json/surface.geojson").status_code == 404
    assert client.get("/api/snapshots/not-an-id/surface.geojson").status_code == 404


def test_perform_refresh_records_success_and_redacted_failure(settings: Settings, monkeypatch, caplog) -> None:
    settings.refresh_minutes = 20
    settings.inmet_token = "token-inmet-secreto"
    state = _new_refresh_state(settings)
    assert state["enabled"] is True

    monkeypatch.setattr(
        api,
        "_refresh_once",
        lambda _settings: {"latest_snapshot_id": "20261227T2015", "snapshots": [1, 2, 3]},
    )
    caplog.set_level(logging.INFO, logger="ilhas_calor.api")
    asyncio.run(_perform_refresh(settings, state))
    assert state["in_progress"] is False
    assert state["last_attempt_at"] is not None
    assert state["last_success_at"] is not None
    assert state["last_error"] is None
    assert state["last_snapshot_id"] == "20261227T2015"
    assert state["last_duration_s"] is not None and state["last_duration_s"] >= 0
    assert "Refresh automático iniciado" in caplog.text
    assert "Refresh automático concluído" in caplog.text

    previous_success = state["last_success_at"]

    def fail(_settings):
        raise RuntimeError("falha em https://apitempo.inmet.gov.br/token/estacao/2026/2026/A652/token-inmet-secreto")

    monkeypatch.setattr(api, "_refresh_once", fail)
    caplog.clear()
    asyncio.run(_perform_refresh(settings, state))
    assert state["in_progress"] is False
    assert state["last_success_at"] == previous_success  # preserva o último sucesso
    assert "RuntimeError" in state["last_error"]
    assert "token-inmet-secreto" not in state["last_error"]
    assert "***" in state["last_error"]
    assert "Falha no refresh automático" in caplog.text
