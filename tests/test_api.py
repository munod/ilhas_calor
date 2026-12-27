from __future__ import annotations

import json

from fastapi.testclient import TestClient

from ilhas_calor.api import create_app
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


def test_api_rejects_unknown_snapshot_and_arbitrary_artifacts(settings: Settings) -> None:
    seed_processed(settings)
    # Um arquivo que não deve ser exposto pelo endpoint de snapshots.
    (settings.processed_dir / "snapshots" / "20261227T1600" / "manifest.json").write_text("{}")
    client = TestClient(create_app(settings))

    assert client.get("/api/snapshots/20261227T9999/surface.geojson").status_code == 404
    assert client.get("/api/snapshots/20261227T1600/manifest.json").status_code == 404
    assert client.get("/api/snapshots/..%2F..%2Fmanifest.json/surface.geojson").status_code == 404
    assert client.get("/api/snapshots/not-an-id/surface.geojson").status_code == 404
