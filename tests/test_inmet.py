from __future__ import annotations

from datetime import date, datetime

import httpx

from ilhas_calor.config import Settings
from ilhas_calor.sources.inmet import fetch_inmet_observations, parse_station_payload
from ilhas_calor.timeutil import LOCAL_TZ


def test_parse_station_payload_converts_utc_to_local_and_skips_invalid() -> None:
    payload = [
        {"DT_MEDICAO": "2026-12-27", "HR_MEDICAO": "1900", "TEM_INS": "31.4", "UMD_INS": "70"},
        {"DT_MEDICAO": "2026-12-27", "HR_MEDICAO": "1900", "TEM_INS": "9999"},  # sentinela de falha
        {"DT_MEDICAO": "2026-12-27", "HR_MEDICAO": "1800", "TEM_INS": None, "TEM_MED": "30,2"},
        {"DT_MEDICAO": "data-ruim", "HR_MEDICAO": "1900", "TEM_INS": "30"},
    ]
    readings = parse_station_payload(payload)
    assert len(readings) == 3
    first = readings[0]
    assert first == (datetime(2026, 12, 27, 15, 0, tzinfo=LOCAL_TZ), 30.2)
    at_16 = [value for moment, value in readings if moment == datetime(2026, 12, 27, 16, 0, tzinfo=LOCAL_TZ)]
    assert set(at_16) == {31.4, None}
    assert parse_station_payload("CHAVE INVÁLIDA!") == []


def test_fetch_inmet_skips_without_token(settings: Settings) -> None:
    settings.inmet_token = ""
    result = fetch_inmet_observations(settings, date(2026, 12, 27), date(2026, 12, 27))
    assert result.observations == []
    assert result.status["mode"] == "sem_token"
    assert result.status["catalogued_stations"] == 6  # 4 no município + 2 de borda
    assert "INMET_TOKEN" in result.status["message"]


def test_fetch_inmet_with_token_and_invalid_station_does_not_leak_token(settings: Settings) -> None:
    settings.inmet_token = "segredo-super-secreto"
    payload = [{"DT_MEDICAO": "2026-12-27", "HR_MEDICAO": "1900", "TEM_INS": "31.4"}]

    def handler(request: httpx.Request) -> httpx.Response:
        if "A621" in str(request.url):
            return httpx.Response(200, text="CHAVE INVÁLIDA!")
        assert "segredo-super-secreto" in str(request.url)
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = fetch_inmet_observations(
            settings, date(2026, 12, 27), date(2026, 12, 27), client=client
        )
    finally:
        client.close()

    assert result.status["mode"] == "online"
    assert result.status["stations_with_temperature"] == 5  # 6 catálogo - A621 inválida
    assert len(result.observations) == 5
    assert result.observations[0].observed_at == datetime(2026, 12, 27, 16, 0, tzinfo=LOCAL_TZ)
    assert any("A621" in error for error in result.status["errors"])
    assert "segredo-super-secreto" not in repr(result.status)
    assert all("segredo-super-secreto" not in obs.station.name for obs in result.observations)
    cache = settings.raw_dir / "inmet" / "2026-12-27_2026-12-27"
    assert (cache / "A652.json").exists()
    assert not (cache / "A621.json").exists()

    # Em modo offline, o cache das três estações válidas é reutilizado.
    offline = fetch_inmet_observations(
        settings, date(2026, 12, 27), date(2026, 12, 27), offline=True
    )
    assert offline.status["mode"] == "cache"
    assert len(offline.observations) == 5
