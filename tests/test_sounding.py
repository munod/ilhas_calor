from __future__ import annotations

import os
from datetime import UTC, datetime

import httpx
import pytest
from sounding_data import TTAA_12Z, TTAA_INVERSION, TTBB_12Z, redemet_temp_payload

from ilhas_calor.config import Settings
from ilhas_calor.sources.temp_sounding import (
    decode_temp_message,
    fetch_sounding,
)

VALID_12Z = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 20, 50, tzinfo=UTC)


def test_decode_real_12z_sounding_levels_lapse_and_profile() -> None:
    sounding = decode_temp_message(
        {"A": TTAA_12Z, "B": TTBB_12Z}, VALID_12Z, station_elevation_m=9.0
    )
    assert sounding is not None
    # Superfície: 99009 → 1009 hPa; 33862 → 33,8 °C, depressão 12 °C → Td 21,8 °C.
    assert sounding["surface_pressure_hpa"] == 1009.0
    assert sounding["surface_temperature_c"] == 33.8
    assert sounding["inversion"] is False
    assert sounding["inversion_depth_m"] is None

    # Níveis obrigatórios: 850 hPa a 1537 m com 24,6 °C; 700 hPa a 3201 m com 12,4 °C.
    by_pressure = {level["pressure_hpa"]: level for level in sounding["levels"] if level["kind"] == "mandatory"}
    assert by_pressure[850.0]["height_m"] == 1537.0
    assert by_pressure[850.0]["temperature_c"] == 24.6
    assert by_pressure[850.0]["dewpoint_c"] == 14.6
    assert by_pressure[700.0]["height_m"] == 3201.0
    assert by_pressure[700.0]["temperature_c"] == 12.4
    assert by_pressure[1000.0]["height_m"] == 88.0
    assert by_pressure[1000.0]["temperature_c"] == 33.2

    # Níveis significativos de TTBB recebem altura interpolada em ln(pressão).
    significant = [level for level in sounding["levels"] if level["kind"] == "significant"]
    assert significant
    level_946 = next(level for level in significant if level["pressure_hpa"] == 946.0)
    assert 500.0 < level_946["height_m"] < 700.0
    assert level_946["temperature_c"] == 29.6

    # Regressão superfície–850 hPa: ~5,6 °C/km com R² alto.
    assert sounding["lapse_c_per_km"] == pytest.approx(5.58, abs=0.1)
    assert sounding["lapse_r2"] is not None and sounding["lapse_r2"] > 0.9
    assert sounding["profile_top_pressure_hpa"] == 700.0
    assert sounding["profile_top_height_m"] == 3201.0
    assert len(sounding["levels"]) == 8


def test_decode_detects_surface_inversion_in_lowest_600m() -> None:
    sounding = decode_temp_message({"A": TTAA_INVERSION}, VALID_12Z, station_elevation_m=9.0)
    assert sounding is not None
    assert sounding["surface_pressure_hpa"] == 1010.0
    assert sounding["surface_temperature_c"] == 31.2
    assert sounding["inversion"] is True
    assert sounding["inversion_depth_m"] == 71.0  # 80 m - 9 m de altitude da estação
    assert sounding["inversion_strength_c"] == 2.0


def test_decode_rejects_garbage_and_missing_ttaa() -> None:
    assert decode_temp_message({"A": "TTAA inválida"}, VALID_12Z, station_elevation_m=9.0) is None
    assert decode_temp_message({"B": TTBB_12Z}, VALID_12Z, station_elevation_m=9.0) is None
    without_surface = TTAA_12Z.replace("33862", "/////").replace("33262", "/////")
    assert decode_temp_message({"A": without_surface}, VALID_12Z, station_elevation_m=9.0) is None
    # Com superfície, mas sem níveis obrigatórios, não há gradiente nem inversão.
    broken = decode_temp_message({"A": "TTAA 77121 83746 99009 33862 08002"}, VALID_12Z, station_elevation_m=9.0)
    assert broken is not None
    assert broken["lapse_c_per_km"] is None
    assert broken["inversion"] is False


def test_fetch_sounding_requires_key_reports_sem_chave(settings: Settings) -> None:
    settings.redemet_api_key = ""
    result = fetch_sounding(settings, now=NOW)
    assert result.sounding is None
    assert result.status["id"] == "redemet_temp"
    assert result.status["mode"] == "sem_chave"


def test_fetch_sounding_online_cache_ttl_force_and_offline(settings: Settings) -> None:
    settings.redemet_api_key = "chave-temp-secreta"
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert "/mensagens/temp" in str(request.url)
        assert "estacao=83746" in str(request.url)
        assert "chave-temp-secreta" in str(request.url)
        return httpx.Response(200, json=redemet_temp_payload())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        first = fetch_sounding(settings, client=client, now=NOW)
        assert first.sounding is not None
        assert first.status["mode"] == "online"
        assert first.sounding["lapse_c_per_km"] == pytest.approx(5.58, abs=0.1)
        assert first.status["sounding_time"] == "2026-12-27T12:00:00Z"
        assert first.status["sounding_time_local"] == "2026-12-27T09:00:00-03:00"
        assert first.status["inversion"] is False
        assert len(calls) == 1
        cache_path = settings.raw_dir / "redemet" / "temp" / "latest.json"
        assert cache_path.exists()
        os.utime(cache_path, (NOW.timestamp(), NOW.timestamp()))
        assert "chave-temp-secreta" not in repr(first.status)

        # Dentro do TTL de 6 h, usa cache sem chamar a rede.
        cached = fetch_sounding(settings, client=client, now=NOW.replace(hour=21))
        assert cached.status["mode"] == "cache"
        assert cached.sounding is not None
        assert len(calls) == 1

        # force_refresh ignora o cache.
        fetch_sounding(settings, client=client, now=NOW.replace(hour=21), force_refresh=True)
        assert len(calls) == 2
    finally:
        client.close()

    offline = fetch_sounding(settings, offline=True, now=NOW.replace(hour=23))
    assert offline.status["mode"] == "cache"
    assert offline.sounding is not None
    assert offline.sounding["station"] == "83746"


def test_fetch_sounding_does_not_use_future_or_incomplete_sounding(settings: Settings) -> None:
    settings.redemet_api_key = "chave"
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=redemet_temp_payload())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        # 12Z ainda não tinha 15 min completos às 12:10Z → nenhuma sondagem utilizável.
        result = fetch_sounding(settings, client=client, now=datetime(2026, 12, 27, 12, 10, tzinfo=UTC))
    finally:
        client.close()
    assert calls == 1
    assert result.sounding is None
    assert result.status["ok"] is False
    assert "Nenhuma sondagem utilizável" in result.status["message"]
