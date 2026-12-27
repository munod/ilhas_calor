from __future__ import annotations

from datetime import datetime

from ilhas_calor.config import Settings
from ilhas_calor.sources.demo_sensors import (
    DEMO_SPECS,
    demo_stations,
    generate_demo_observations,
)
from ilhas_calor.sources.sensors import load_sensor_observations
from ilhas_calor.timeutil import LOCAL_TZ, to_utc


def test_sensor_csv_import_deduplicates_and_reports_invalid_rows(settings: Settings) -> None:
    settings.sensors_file.write_text(
        "station_id,name,latitude,longitude,observed_at,temperature_c,humidity_pct\n"
        "iraja-01,Irajá,-22.8340,-43.3233,2026-12-27T16:00:00-03:00,33.8,62\n"
        "iraja-01,Irajá,-22.8340,-43.3233,2026-12-27T16:00:00-03:00,34.1,60\n"
        "tijuca-01,Tijuca,-22.9250,-43.2350,2026-12-27T16:05:00,29.5,65\n"
        "bad-01,Inválida,999,-43.2,2026-12-27T16:00:00-03:00,30,50\n"
        "bad-02,Sem hora,-22.9,-43.2,ontem,30,50\n"
        "bad-03,Temp extrema,-22.9,-43.2,2026-12-27T16:00:00-03:00,99,50\n",
        encoding="utf-8",
    )
    result = load_sensor_observations(settings)
    assert result.status["mode"] == "csv"
    assert result.status["stations_with_temperature"] == 2
    assert len(result.observations) == 2
    assert len(result.warnings) == 3

    iraja = next(obs for obs in result.observations if obs.station.id == "sensor:iraja-01")
    assert iraja.temperature_c == 34.1  # última leitura válida para o mesmo instante
    assert iraja.observed_at == datetime(2026, 12, 27, 16, 0, tzinfo=LOCAL_TZ)
    assert iraja.station.source == "sensor"
    assert iraja.is_demo is False

    tijuca = next(obs for obs in result.observations if obs.station.id == "sensor:tijuca-01")
    assert tijuca.observed_at == datetime(2026, 12, 27, 16, 5, tzinfo=LOCAL_TZ)
    assert tijuca.humidity_pct == 65.0


def test_sensor_csv_missing_file_is_not_an_error(settings: Settings) -> None:
    result = load_sensor_observations(settings)
    assert result.observations == []
    assert result.status["mode"] == "ausente"
    assert result.status["ok"] is True


def test_sensor_csv_missing_headers_is_reported(settings: Settings) -> None:
    settings.sensors_file.write_text("station_id,name\nx,y\n", encoding="utf-8")
    result = load_sensor_observations(settings)
    assert result.observations == []
    assert result.status["ok"] is False
    assert "cabeçalhos" in result.status["message"]


def test_demo_sensors_are_flagged_and_follow_diurnal_curve() -> None:
    refs = [
        datetime(2026, 12, 27, 4, 0, tzinfo=LOCAL_TZ),
        datetime(2026, 12, 27, 15, 0, tzinfo=LOCAL_TZ),
    ]
    observations = generate_demo_observations(refs)
    assert len(DEMO_SPECS) == len(demo_stations()) == 7
    assert len(observations) == 14
    assert all(obs.is_demo for obs in observations)
    assert all(obs.station.is_demo and obs.station.source == "demo" for obs in observations)
    assert all(obs.station.id.startswith("demo-") for obs in observations)
    for ref in refs:
        temperatures = [obs.temperature_c for obs in observations if to_utc(obs.observed_at) == to_utc(ref)]
        assert len(temperatures) == 7
        assert all(15.0 <= value <= 45.0 for value in temperatures)
    # Os sensores de demonstração não são perfeitamente iguais entre si.
    assert len({obs.temperature_c for obs in observations}) > 2
