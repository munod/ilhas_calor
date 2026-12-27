from __future__ import annotations

from datetime import datetime

from ilhas_calor.sources.open_meteo import parse_open_meteo_payload
from ilhas_calor.timeutil import LOCAL_TZ


def test_parse_open_meteo_payload_returns_local_hourly_mapping() -> None:
    payload = {
        "hourly": {
            "time": ["2026-12-27T15:00", "2026-12-27T16:00", "2026-12-27T17:00"],
            "temperature_2m": [30.4, 31.0, None],
        }
    }
    parsed = parse_open_meteo_payload(payload)
    assert parsed == {
        datetime(2026, 12, 27, 15, 0, tzinfo=LOCAL_TZ): 30.4,
        datetime(2026, 12, 27, 16, 0, tzinfo=LOCAL_TZ): 31.0,
    }
    assert parse_open_meteo_payload(None) == {}
    assert parse_open_meteo_payload({"hourly": {"time": [], "temperature_2m": []}}) == {}
