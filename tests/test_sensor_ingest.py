from __future__ import annotations

import csv
import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from ilhas_calor.api import create_app
from ilhas_calor.config import Settings
from ilhas_calor.pipeline import BuildOptions, build_snapshots
from ilhas_calor.sources.sensors import load_sensor_observations


def _payload(
    *,
    station_id: str = "esp32-01",
    observed_at: str = "2026-12-28T16:00:00-03:00",
    temperature_c: float = 31.4,
    humidity_pct: float | None = 62.0,
    name: str | None = "ESP32 fake (USB)",
    latitude: float = -22.9068,
    longitude: float = -43.1729,
) -> dict:
    body = {
        "station_id": station_id,
        "latitude": latitude,
        "longitude": longitude,
        "observed_at": observed_at,
        "temperature_c": temperature_c,
    }
    if humidity_pct is not None:
        body["humidity_pct"] = humidity_pct
    if name is not None:
        body["name"] = name
    return body


def test_sensor_ingest_disabled_without_token(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    response = client.post("/api/sensors/observations", json=_payload())
    assert response.status_code == 503
    assert "ILHAS_SENSOR_TOKEN" in response.json()["detail"]
    health = client.get("/api/health").json()
    assert health["sensor_ingest"]["enabled"] is False
    assert health["sensor_ingest"]["auth"] == "disabled"
    assert not settings.sensors_file.exists()


def test_sensor_ingest_shared_token_creates_dedupes_and_updates_csv(settings: Settings) -> None:
    settings.sensor_token = "token-compartilhado-seguro-123"
    client = TestClient(create_app(settings))

    assert client.post("/api/sensors/observations", json=_payload()).status_code == 401
    wrong = client.post(
        "/api/sensors/observations",
        json=_payload(),
        headers={"Authorization": "Bearer token-errado"},
    )
    assert wrong.status_code == 401
    malformed = client.post(
        "/api/sensors/observations",
        json=_payload(),
        headers={"Authorization": "Basic abc"},
    )
    assert malformed.status_code == 401

    headers = {"Authorization": "Bearer token-compartilhado-seguro-123"}
    created = client.post("/api/sensors/observations", json=_payload(), headers=headers)
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "created"
    assert body["station_id"] == "esp32-01"
    assert body["observed_at"] == "2026-12-28T19:00:00Z"
    assert body["temperature_c"] == 31.4
    assert body["humidity_pct"] == 62.0
    assert body["duplicate"] is False

    # Mesmo payload (via X-Sensor-Token) é idempotente e não duplica a linha.
    duplicate = client.post(
        "/api/sensors/observations",
        json=_payload(),
        headers={"X-Sensor-Token": "token-compartilhado-seguro-123"},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["status"] == "duplicate"
    assert duplicate.json()["duplicate"] is True

    # Mesma estação/instante com valor corrigido: acrescenta e o último vence na leitura.
    updated = client.post(
        "/api/sensors/observations",
        json=_payload(temperature_c=32.7, humidity_pct=58.5),
        headers=headers,
    )
    assert updated.status_code == 201
    assert updated.json()["status"] == "updated"

    with settings.sensors_file.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 2
    assert list(rows[0]) == [
        "station_id",
        "name",
        "latitude",
        "longitude",
        "observed_at",
        "temperature_c",
        "humidity_pct",
    ]
    assert rows[0]["observed_at"] == "2026-12-28T19:00:00Z"
    assert rows[1]["temperature_c"] == "32.7"

    loaded = load_sensor_observations(settings)
    assert loaded.status["mode"] == "csv"
    assert loaded.status["stations_with_temperature"] == 1
    assert len(loaded.observations) == 1
    observation = loaded.observations[0]
    assert observation.station.id == "sensor:esp32-01"
    assert observation.station.name == "ESP32 fake (USB)"
    assert observation.temperature_c == 32.7
    assert observation.humidity_pct == 58.5
    assert observation.is_demo is False

    health = client.get("/api/health").json()
    assert health["sensor_ingest"]["enabled"] is True
    assert health["sensor_ingest"]["auth"] == "shared"
    assert health["sensor_ingest"]["rate_limit_per_minute"] == 120


def test_sensor_ingest_per_station_tokens_isolate_stations(settings: Settings) -> None:
    settings.sensor_tokens = "esp32-01:tok-estacao-01-abcdef, esp32-02:tok-estacao-02-abcdef"
    client = TestClient(create_app(settings))

    ok = client.post(
        "/api/sensors/observations",
        json=_payload(station_id="esp32-01"),
        headers={"X-Sensor-Token": "tok-estacao-01-abcdef"},
    )
    assert ok.status_code == 201
    cross = client.post(
        "/api/sensors/observations",
        json=_payload(station_id="esp32-02"),
        headers={"X-Sensor-Token": "tok-estacao-01-abcdef"},
    )
    assert cross.status_code == 401
    ok2 = client.post(
        "/api/sensors/observations",
        json=_payload(station_id="esp32-02", observed_at="2026-12-28T16:05:00-03:00"),
        headers={"Authorization": "Bearer tok-estacao-02-abcdef"},
    )
    assert ok2.status_code == 201
    health = client.get("/api/health").json()
    assert health["sensor_ingest"]["auth"] == "per_station"
    assert health["sensor_ingest"]["stations_configured"] == ["esp32-01", "esp32-02"]


def test_sensor_ingest_validates_payload_schema_and_future(settings: Settings) -> None:
    settings.sensor_token = "token-compartilhado-seguro-123"
    client = TestClient(create_app(settings))
    headers = {"X-Sensor-Token": "token-compartilhado-seguro-123"}

    invalid_payloads = [
        _payload(temperature_c=60.0),
        _payload(humidity_pct=150.0),
        _payload(latitude=100.0),
        _payload(longitude=-200.0),
        _payload(station_id="com espaço"),
        _payload(observed_at="ontem"),
        {**_payload(), "extra": 1},
    ]
    for payload in invalid_payloads:
        response = client.post("/api/sensors/observations", json=payload, headers=headers)
        assert response.status_code == 422, payload

    missing = _payload()
    del missing["temperature_c"]
    assert client.post("/api/sensors/observations", json=missing, headers=headers).status_code == 422

    future = (datetime.now(tz=UTC) + timedelta(hours=1)).isoformat()
    response = client.post("/api/sensors/observations", json=_payload(observed_at=future), headers=headers)
    assert response.status_code == 422
    assert "futuro" in response.json()["detail"]

    # Sem offset, observed_at é interpretado como America/Sao_Paulo (UTC-3).
    naive = client.post(
        "/api/sensors/observations",
        json=_payload(observed_at="2026-12-28T09:00:00"),
        headers=headers,
    )
    assert naive.status_code == 201
    assert naive.json()["observed_at"] == "2026-12-28T12:00:00Z"
    # Sem nome, usa o station_id.
    no_name = client.post(
        "/api/sensors/observations",
        json=_payload(station_id="esp32-sem-nome", name=None, observed_at="2026-12-28T16:10:00-03:00"),
        headers=headers,
    )
    assert no_name.status_code == 201
    assert settings.sensors_file.exists()
    assert "esp32-sem-nome,esp32-sem-nome" in settings.sensors_file.read_text(encoding="utf-8")


def test_sensor_ingest_rate_limit_returns_429_with_retry_after(settings: Settings) -> None:
    settings.sensor_token = "token-compartilhado-seguro-123"
    settings.sensor_rate_limit_per_minute = 2
    client = TestClient(create_app(settings))
    headers = {"X-Sensor-Token": "token-compartilhado-seguro-123"}
    for minute in (0, 1):
        response = client.post(
            "/api/sensors/observations",
            json=_payload(observed_at=f"2026-12-28T16:0{minute}:00-03:00"),
            headers=headers,
        )
        assert response.status_code == 201
    limited = client.post(
        "/api/sensors/observations",
        json=_payload(observed_at="2026-12-28T16:02:00-03:00"),
        headers=headers,
    )
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1


def test_sensor_ingest_rejects_invalid_existing_csv_header(settings: Settings) -> None:
    settings.sensor_token = "token-compartilhado-seguro-123"
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.sensors_file.write_text("station_id,name\nx,y\n", encoding="utf-8")
    client = TestClient(create_app(settings))
    response = client.post(
        "/api/sensors/observations",
        json=_payload(),
        headers={"X-Sensor-Token": "token-compartilhado-seguro-123"},
    )
    assert response.status_code == 409
    assert "Cabeçalho inválido" in response.json()["detail"]


def test_ingested_sensor_readings_flow_into_map_build(settings: Settings) -> None:
    settings.sensor_token = "token-compartilhado-seguro-123"
    client = TestClient(create_app(settings))
    headers = {"X-Sensor-Token": "token-compartilhado-seguro-123"}
    for index, station_id in enumerate(("esp32-centro", "esp32-tijuca", "esp32-iraja")):
        response = client.post(
            "/api/sensors/observations",
            json=_payload(
                station_id=station_id,
                name=f"Sensor {station_id}",
                latitude=-22.9068 - index * 0.01,
                longitude=-43.1729 - index * 0.01,
                observed_at="2026-12-28T16:00:00-03:00",
                temperature_c=30.0 + index,
                humidity_pct=60.0,
            ),
            headers=headers,
        )
        assert response.status_code == 201

    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=False, use_open_meteo=False),
    )
    latest = manifest["snapshots"][-1]
    assert latest["id"] == "20261228T1600"
    assert latest["source_counts"] == {"sensor": 3}
    assert latest["city_real_station_count"] == 3
    assert latest["demo_station_count"] == 0
    sensor_status = next(s for s in manifest["build"]["sources_status"] if s.get("id") == "sensor")
    assert sensor_status["mode"] == "csv"
    assert sensor_status["stations_with_temperature"] == 3
    assert sensor_status["observations"] == 3
    stations = json.loads(
        (settings.processed_dir / "snapshots" / latest["id"] / "stations.geojson").read_text(encoding="utf-8")
    )
    assert {feature["properties"]["source"] for feature in stations["features"]} == {"sensor"}
    assert {feature["properties"]["source_label"] for feature in stations["features"]} == {"Sensor próprio"}
