from __future__ import annotations

import os
from datetime import UTC, datetime

import httpx
import pytest

from ilhas_calor.config import Settings
from ilhas_calor.sources.redemet import (
    NOAA_PROVIDER,
    REDEMET_PROVIDER,
    fetch_aerodrome_bulletins,
    fetch_metar_observations,
    parse_metar_raw,
    parse_noaa_payload,
    parse_redemet_payload,
    parse_status_payload,
    parse_taf,
    relative_humidity_from_dewpoint,
    split_status_text,
)

NOAA_SAMPLE = [
    {
        "icaoId": "SBGL",
        "obsTime": 1798401600,  # 2026-12-27T20:00:00Z
        "temp": 33,
        "dewp": 25,
        "rawOb": "METAR SBGL 272000Z 24011KT 9999 FEW030 33/25 Q1011",
    },
    {
        "icaoId": "SBRJ",
        "obsTime": 1798401600,
        "temp": 32,
        "dewp": 25,
        "rawOb": "METAR SBRJ 272000Z 20014KT 9999 FEW030 SCT060 32/25 Q1010",
    },
    {"icaoId": "XXXX", "obsTime": 1798401600, "temp": 20, "rawOb": "METAR XXXX 272000Z 00000KT 20/10 Q1010"},
]

REDEMET_SAMPLE = {
    "status": True,
    "message": 200,
    "data": {
        "data": [
            {
                "id_localidade": "SBGL",
                "validade_inicial": "2026-12-27 20:00:00",
                "mens": "METAR SBGL 272000Z 24011KT 9999 FEW030 33/25 Q1011=",
            },
            {
                "id_localidade": "SBAF",
                "validade_inicial": "2026-12-27 20:00:00",
                "mens": "METAR SBAF 272000Z 21011KT 9999 FEW030 32/28 Q1011=",
            },
        ]
    },
}


def test_parse_metar_raw_reads_utc_time_temperature_and_speci() -> None:
    anchor = datetime(2026, 12, 27, 20, 5, tzinfo=UTC)
    report = parse_metar_raw("METAR SBGL 272000Z 24011KT 9999 FEW030 33/25 Q1011=", anchor)
    assert report is not None
    assert report.icao == "SBGL"
    assert report.observed_at == datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
    assert report.temperature_c == 33.0
    assert report.kind == "METAR"

    speci = parse_metar_raw("SPECI SBJR 271945Z 23008KT 9999 FEW015 M02/M05 Q1011=", anchor)
    assert speci is not None
    assert speci.kind == "SPECI"
    assert speci.temperature_c == -2.0
    assert speci.observed_at == datetime(2026, 12, 27, 19, 45, tzinfo=UTC)

    missing = parse_metar_raw("METAR SBGL 272000Z 24011KT 9999 FEW030 ///// Q1011=", anchor)
    assert missing is not None
    assert missing.temperature_c is None
    assert parse_metar_raw("mensagem inválida", anchor) is None


def test_parse_noaa_and_redemet_payloads_filter_unknown_stations() -> None:
    reports = parse_noaa_payload(NOAA_SAMPLE, {"SBGL", "SBRJ", "SBJR", "SBSC", "SBAF"})
    assert [report.icao for report in reports] == ["SBGL", "SBRJ"]
    assert reports[0].observed_at == datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
    assert reports[0].temperature_c == 33.0

    redemet = parse_redemet_payload(REDEMET_SAMPLE, {"SBGL", "SBAF", "SBRJ"})
    assert [report.icao for report in redemet] == ["SBAF", "SBGL"]
    assert all(report.observed_at == datetime(2026, 12, 27, 20, 0, tzinfo=UTC) for report in redemet)
    assert redemet[1].temperature_c == 33.0
    assert parse_redemet_payload({"status": False}, {"SBGL"}) == []


def test_parse_metar_extracts_dewpoint_pressure_wind_visibility_and_weather() -> None:
    anchor = datetime(2026, 12, 27, 20, 50, tzinfo=UTC)
    report = parse_metar_raw("METAR SBGL 272000Z 24011KT 9999 FEW030 33/25 Q1011=", anchor)
    assert report is not None
    assert report.temperature_c == 33.0
    assert report.dewpoint_c == 25.0
    assert report.pressure_hpa == 1011.0
    assert report.wind_dir_deg == 240
    assert report.wind_speed_kt == 11.0
    assert report.visibility_m == 9999
    assert report.weather is None
    assert relative_humidity_from_dewpoint(33.0, 25.0) == pytest.approx(62.9, abs=0.2)
    assert relative_humidity_from_dewpoint(20.0, 20.0) == 100.0

    speci = parse_metar_raw("SPECI SBJR 271945Z 23008KT 6000 -TSRA BKN015 FEW035CB M02/M05 Q1011=", anchor)
    assert speci is not None
    assert speci.kind == "SPECI"
    assert speci.temperature_c == -2.0
    assert speci.dewpoint_c == -5.0
    assert speci.wind_dir_deg == 230
    assert speci.wind_speed_kt == 8.0
    assert speci.visibility_m == 6000
    assert speci.weather == "-TSRA"
    assert speci.pressure_hpa == 1011.0

    cavok = parse_metar_raw("METAR SBRJ 272000Z VRB03KT CAVOK 28/22 Q1010=", anchor)
    assert cavok is not None
    assert cavok.wind_dir_deg is None
    assert cavok.visibility_m == 10000


def test_parse_taf_extracts_validity_and_tx_tn_including_hour_24() -> None:
    anchor = datetime(2026, 12, 27, 20, 50, tzinfo=UTC)
    taf = parse_taf(
        "TAF SBGL 271500Z 2718/2824 20010KT 9999 FEW025 TX36/2718Z TN26/2807Z "
        "BECMG 2800/2802 28005KT FEW020 RMK PHD=",
        anchor,
    )
    assert taf is not None
    assert taf.valid_from == datetime(2026, 12, 27, 18, 0, tzinfo=UTC)
    assert taf.valid_to == datetime(2026, 12, 29, 0, 0, tzinfo=UTC)
    assert taf.max_c == 36.0
    assert taf.max_at == datetime(2026, 12, 27, 18, 0, tzinfo=UTC)
    assert taf.min_c == 26.0
    assert taf.min_at == datetime(2026, 12, 28, 7, 0, tzinfo=UTC)

    # TN29/2724Z: hora 24 normalizada para 28/12 00Z.
    taf_jr = parse_taf(
        "TAF SBJR 271500Z 2718/2806 22005KT 9999 FEW025 TX40/2718Z TN29/2724Z "
        "BECMG 2722/2724 27005KT RMK PHD=",
        anchor,
    )
    assert taf_jr is not None
    assert taf_jr.max_c == 40.0
    assert taf_jr.min_c == 29.0
    assert taf_jr.min_at == datetime(2026, 12, 28, 0, 0, tzinfo=UTC)
    assert parse_taf("texto qualquer", anchor) is None


def test_split_status_text_and_parse_status_payload() -> None:
    anchor = datetime(2026, 12, 27, 20, 50, tzinfo=UTC)
    text_ok = (
        "METAR SBGL 272000Z 24011KT 9999 FEW030 33/25 Q1011=\n\n"
        "TAF SBGL 271500Z 2718/2824 20010KT 9999 FEW025 TX36/2718Z TN26/2807Z "
        "BECMG 2800/2802 28005KT FEW020 RMK PHD=\n\n"
        "Não há aviso para a localidade SBGL"
    )
    metar_raw, taf_raw, warnings = split_status_text(text_ok, "SBGL")
    assert metar_raw == "METAR SBGL 272000Z 24011KT 9999 FEW030 33/25 Q1011="
    assert taf_raw is not None and taf_raw.startswith("TAF SBGL 271500Z") and taf_raw.endswith("RMK PHD=")
    assert warnings == ()

    text_warn = (
        "METAR SBAF 272000Z 21011KT 9999 FEW030 32/28 Q1011=\n\n"
        "TAF SBAF 271500Z 2718/2806 23003KT 9999 FEW030 TX32/2718Z TN26/2805Z "
        "PROB30 2718/2722 22009G25KT 6000 -TSRA SCT030 FEW035CB RMK PAA=\n\n"
        "Aviso de aeródromo: rajadas e trovoada entre 18Z e 22Z."
    )
    payload = {
        "status": True,
        "data": [
            ["SBGL", "Aeroporto Galeão", "-22.8089", "-43.2436", "g", text_ok],
            ["SBAF", "Base Aérea dos Afonsos", "-22.875", "-43.3844", "g", text_warn],
            ["XXXX", "Fora do cadastro", "0", "0", "g", "METAR XXXX 272000Z 00000KT 9999 20/10 Q1010="],
        ],
    }
    bulletins = parse_status_payload(payload, anchor)
    assert set(bulletins) == {"SBGL", "SBAF", "XXXX"}
    sbgl = bulletins["SBGL"]
    assert sbgl.category == "g"
    assert sbgl.metar_raw is not None and sbgl.taf_raw is not None
    assert sbgl.taf is not None and sbgl.taf.max_c == 36.0
    assert sbgl.warnings == ()
    sbaf = bulletins["SBAF"]
    assert sbaf.warnings == ("Aviso de aeródromo: rajadas e trovoada entre 18Z e 22Z.",)
    assert sbaf.taf is not None and sbaf.taf.max_c == 32.0 and sbaf.taf.min_c == 26.0
    assert parse_status_payload({"status": False}, anchor) == {}


def test_fetch_aerodrome_bulletins_sem_chave_cache_e_forca_refresh(settings: Settings) -> None:
    now = datetime(2026, 12, 27, 20, 50, tzinfo=UTC)
    settings.redemet_api_key = ""
    without_key = fetch_aerodrome_bulletins(settings, now=now)
    assert without_key.aerodromes == {}
    assert without_key.status["id"] == "redemet_taf"
    assert without_key.status["mode"] == "sem_chave"

    settings.redemet_api_key = "chave-status-secreta"
    calls: list[str] = []
    payload = {
        "status": True,
        "data": [
            [
                "SBGL",
                "Aeroporto Galeão",
                "-22.8089",
                "-43.2436",
                "g",
                "METAR SBGL 272000Z 24011KT 9999 FEW030 33/25 Q1011=\n\n"
                "TAF SBGL 271500Z 2718/2824 20010KT 9999 FEW025 TX36/2718Z TN26/2807Z RMK PHD=\n\n"
                "Não há aviso para a localidade SBGL",
            ]
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert "/aerodromos/status/localidades/" in str(request.url)
        assert "SBGL" in str(request.url) and "SBRJ" in str(request.url)
        assert "chave-status-secreta" in str(request.url)
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        first = fetch_aerodrome_bulletins(settings, client=client, now=now)
        assert first.status["mode"] == "online"
        assert set(first.aerodromes) == {"SBGL"}
        bulletin = first.aerodromes["SBGL"]
        assert bulletin.taf is not None and bulletin.taf.max_c == 36.0
        assert len(calls) == 1
        cache_path = settings.raw_dir / "redemet" / "status" / "latest.json"
        assert cache_path.exists()
        os.utime(cache_path, (now.timestamp(), now.timestamp()))
        assert "chave-status-secreta" not in repr(first.status)

        cached = fetch_aerodrome_bulletins(settings, client=client, now=now.replace(minute=55))
        assert cached.status["mode"] == "cache"
        assert len(calls) == 1

        fetch_aerodrome_bulletins(settings, client=client, now=now.replace(minute=55), force_refresh=True)
        assert len(calls) == 2
    finally:
        client.close()

    offline = fetch_aerodrome_bulletins(settings, offline=True, now=now.replace(hour=23))
    assert offline.status["mode"] == "cache"
    assert set(offline.aerodromes) == {"SBGL"}


def test_fetch_metar_uses_noaa_fallback_without_key_and_caches_within_ttl(settings: Settings) -> None:
    settings.redemet_api_key = ""
    calls: list[str] = []
    now = datetime(2026, 12, 27, 20, 10, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert "aviationweather.gov" in str(request.url)
        return httpx.Response(200, json=NOAA_SAMPLE)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        first = fetch_metar_observations(settings, client=client, now=now)
        assert first.provider == NOAA_PROVIDER
        assert len(first.observations) == 2
        statuses = {status["id"]: status for status in first.statuses}
        assert statuses["redemet"]["mode"] == "sem_chave"
        assert statuses["metar_noaa"]["mode"] == "online"
        assert len(calls) == 1
        cache_path = settings.raw_dir / "metar" / "noaa" / "latest.json"
        assert cache_path.exists()
        # Fixa o mtime no instante simulado para o teste de TTL ser determinístico.
        os.utime(cache_path, (now.timestamp(), now.timestamp()))
        assert {obs.provider for obs in first.observations} == {NOAA_PROVIDER}
        assert first.observations[0].station.id == "metar-SBGL"

        # Dentro do TTL (15 min), o cache é reutilizado sem nova chamada de rede.
        fresh = fetch_metar_observations(settings, client=client, now=now.replace(minute=20))
        assert fresh.provider == NOAA_PROVIDER
        assert len(calls) == 1
        assert {status["id"]: status for status in fresh.statuses}["metar_noaa"]["mode"] == "cache"

        # Com force_refresh, busca de novo mesmo dentro do TTL.
        fetch_metar_observations(settings, client=client, now=now.replace(minute=20), force_refresh=True)
        assert len(calls) == 2
    finally:
        client.close()

    # Offline usa o cache local.
    offline = fetch_metar_observations(settings, offline=True, now=now.replace(hour=23))
    assert offline.provider == NOAA_PROVIDER
    assert len(offline.observations) == 2


def test_fetch_metar_prefers_redemet_and_falls_back_to_noaa_on_failure(settings: Settings) -> None:
    settings.redemet_api_key = "chave-redemet-secreta"
    now = datetime(2026, 12, 27, 20, 10, tzinfo=UTC)

    def redemet_ok(request: httpx.Request) -> httpx.Response:
        assert "api-redemet.decea.mil.br" in str(request.url)
        assert "chave-redemet-secreta" in str(request.url)
        return httpx.Response(200, json=REDEMET_SAMPLE)

    client = httpx.Client(transport=httpx.MockTransport(redemet_ok))
    try:
        result = fetch_metar_observations(settings, client=client, now=now)
    finally:
        client.close()
    assert result.provider == REDEMET_PROVIDER
    assert len(result.observations) == 2
    statuses = {status["id"]: status for status in result.statuses}
    assert statuses["redemet"]["mode"] == "online"
    assert statuses["metar_noaa"]["mode"] == "nao_usado"
    assert {obs.provider for obs in result.observations} == {REDEMET_PROVIDER}
    assert "chave-redemet-secreta" not in repr(result.statuses)

    # Nova instância sem cache: REDEMET falha e o fallback NOAA é usado.
    for path in (settings.raw_dir / "metar").rglob("*.json"):
        path.unlink()

    def redemet_fail_noaa_ok(request: httpx.Request) -> httpx.Response:
        if "api-redemet.decea.mil.br" in str(request.url):
            return httpx.Response(503, json={"message": "indisponível"})
        return httpx.Response(200, json=NOAA_SAMPLE)

    client = httpx.Client(transport=httpx.MockTransport(redemet_fail_noaa_ok))
    try:
        fallback = fetch_metar_observations(settings, client=client, now=now)
    finally:
        client.close()
    assert fallback.provider == NOAA_PROVIDER
    statuses = {status["id"]: status for status in fallback.statuses}
    assert statuses["redemet"]["mode"] == "indisponivel"
    assert any("HTTP 503" in error for error in statuses["redemet"]["errors"])
    assert all("chave-redemet-secreta" not in str(error) for error in fallback.errors)
    assert "chave-redemet-secreta" not in repr(fallback.statuses)
