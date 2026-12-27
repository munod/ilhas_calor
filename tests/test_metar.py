from __future__ import annotations

import os
from datetime import UTC, datetime

import httpx

from ilhas_calor.config import Settings
from ilhas_calor.sources.redemet import (
    NOAA_PROVIDER,
    REDEMET_PROVIDER,
    fetch_metar_observations,
    parse_metar_raw,
    parse_noaa_payload,
    parse_redemet_payload,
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
