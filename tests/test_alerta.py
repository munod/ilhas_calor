from __future__ import annotations

from datetime import datetime
from pathlib import Path

from conftest import alerta_page_html

from ilhas_calor.config import Settings
from ilhas_calor.sources.alerta import (
    fetch_alerta_observations,
    parse_decimal,
    parse_station_page,
)
from ilhas_calor.timeutil import LOCAL_TZ


def test_parse_decimal_accepts_brazilian_format_and_missing_values() -> None:
    assert parse_decimal("33,8") == 33.8
    assert parse_decimal(" 85,0 ") == 85.0
    assert parse_decimal("-") is None
    assert parse_decimal("ND") is None
    assert parse_decimal("") is None


def test_parse_station_page_extracts_15_minute_rows() -> None:
    html = alerta_page_html(
        [
            ("27/12/2026", "16:00:00", "33,8", "85"),
            ("27/12/2026", "15:45:00", "33,3", "85,0"),
            ("27/12/2026", "15:30:00", "-", "84"),
            ("27/12/2026", "15:15:00", "34,2", "-"),
            ("27/12/2026", "16:00:00", "99,9", "10"),  # duplicata: deve ser ignorada
            ("lixo", "16:00:00", "30,0", "50"),
        ]
    )
    readings = parse_station_page(html)
    assert len(readings) == 4
    assert readings[0].local_time == datetime(2026, 12, 27, 15, 15, tzinfo=LOCAL_TZ)
    assert readings[0].temperature_c == 34.2
    assert readings[0].humidity_pct is None
    assert readings[1].temperature_c is None
    assert readings[2].temperature_c == 33.3
    assert readings[-1].temperature_c == 33.8
    assert readings[-1].humidity_pct == 85.0


def test_fetch_alerta_offline_uses_cache_and_skips_stations_without_temperature(settings: Settings) -> None:
    cache_dir: Path = settings.raw_dir / "alerta" / "20261227"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "19.html").write_text(
        alerta_page_html(
            [
                ("27/12/2026", "16:00:00", "33,8", "85"),
                ("27/12/2026", "15:00:00", "32,0", "80"),
            ]
        ),
        encoding="utf-8",
    )
    (cache_dir / "20.html").write_text(
        alerta_page_html([("27/12/2026", "16:00:00", "30,4", "99,4")]), encoding="utf-8"
    )
    (cache_dir / "1.html").write_text(
        alerta_page_html([("27/12/2026", "16:00:00", "-", "70")]), encoding="utf-8"
    )

    result = fetch_alerta_observations(settings, offline=True)
    assert result.status["mode"] == "cache"
    assert result.status["pages_read"] == 3
    assert result.status["stations_with_temperature"] == 2
    assert len(result.observations) == 3
    first = next(obs for obs in result.observations if obs.station.id == "alerta-19" and obs.observed_at.hour == 16)
    assert first.station.name == "Barra/Riocentro"
    assert first.temperature_c == 33.8
    assert first.humidity_pct == 85.0
    assert first.is_demo is False
