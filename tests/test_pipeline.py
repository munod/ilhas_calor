from __future__ import annotations

import json
import shutil
from datetime import datetime

import pytest
from conftest import alerta_page_html
from sounding_data import redemet_temp_payload

from ilhas_calor.config import Settings, bands_spec
from ilhas_calor.geo import load_geo_context
from ilhas_calor.models import Observation, Station
from ilhas_calor.pipeline import (
    DEMO_FILL_TARGET,
    BuildError,
    BuildOptions,
    _select_demo_observations,
    build_snapshots,
)
from ilhas_calor.sources.demo_sensors import demo_stations
from ilhas_calor.timeutil import LOCAL_TZ


def seed_alerta_cache(settings: Settings, stations: dict[str, list[tuple[str, str]]]) -> None:
    cache_dir = settings.raw_dir / "alerta" / "20261227"
    cache_dir.mkdir(parents=True, exist_ok=True)
    for station_id, rows in stations.items():
        html = alerta_page_html([("27/12/2026", time_text, temp, "75") for time_text, temp in rows])
        (cache_dir / f"{station_id}.html").write_text(html, encoding="utf-8")


def standard_seed(settings: Settings) -> None:
    seed_alerta_cache(
        settings,
        {
            "19": [("15:00:00", "32,0"), ("16:00:00", "33,8")],
            "20": [("15:00:00", "29,5"), ("16:00:00", "30,4")],
            "22": [("15:00:00", "28,2"), ("16:00:00", "29,0")],
        },
    )


def test_build_offline_generates_snapshots_surface_and_manifest(settings: Settings) -> None:
    standard_seed(settings)
    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False),
    )

    assert manifest["schema_version"] == 2
    assert manifest["interpolation"]["method"] == "IDW + lapse rate"
    assert manifest["elevation"]["enabled"] is True
    assert manifest["elevation"]["default_lapse_rate_c_per_km"] == 6.5
    assert manifest["interpolation"]["power"] == 2.0
    assert manifest["interpolation"]["grid_spacing_m"] == 250.0
    assert manifest["interpolation"]["crs"] == "EPSG:31983"
    assert len(manifest["bands"]) == len(bands_spec()) == 9
    assert [snap["id"] for snap in manifest["snapshots"]] == ["20261227T1500", "20261227T1600"]
    assert manifest["latest_snapshot_id"] == "20261227T1600"
    assert manifest["build"]["mode"] == "offline"

    latest = manifest["snapshots"][-1]
    assert latest["label_time"] == "16:00"
    assert latest["station_count"] == 10
    assert latest["real_station_count"] == 3
    assert latest["demo_station_count"] == 7
    assert latest["source_counts"] == {"alerta_rio": 3, "demo": 7}
    assert latest["station_min_c"] == pytest.approx(29.0)
    assert latest["station_max_c"] == pytest.approx(34.1)  # Irajá (demo) é a máxima
    assert latest["validation"]["n"] == 3
    assert latest["validation"]["mae_c"] is not None
    assert latest["model_reference_c"] is None
    assert latest["max_distance_km"] > 0

    processed = settings.processed_dir
    assert (processed / "manifest.json").exists()
    assert (processed / "bairros.geojson").exists()
    assert (processed / "municipio.geojson").exists()

    surface = json.loads((processed / "snapshots" / "20261227T1600" / "surface.geojson").read_text())
    stations = json.loads((processed / "snapshots" / "20261227T1600" / "stations.geojson").read_text())
    assert surface["type"] == "FeatureCollection"
    assert len(surface["features"]) >= 2
    areas = []
    for feature in surface["features"]:
        props = feature["properties"]
        assert 0 <= props["band"] <= 8
        assert props["area_km2"] > 0
        assert props["color"].startswith("#")
        assert feature["geometry"]["type"] in {"Polygon", "MultiPolygon"}
        areas.append(props["area_km2"])
    geo = load_geo_context(settings.reference_dir)
    total_area_km2 = geo.boundary_utm.area / 1_000_000
    # As faixas recortadas cobrem o município (pequena perda por simplificação).
    assert sum(areas) == pytest.approx(total_area_km2, rel=0.02)

    # Histórico de builds em JSONL (rastreabilidade) e logs estruturados.
    history_lines = settings.build_history_file.read_text(encoding="utf-8").splitlines()
    entry = json.loads(history_lines[-1])
    assert entry["status"] == "ok"
    assert entry["mode"] == "offline"
    assert entry["snapshots"] == 2
    assert entry["latest_snapshot_id"] == "20261227T1600"
    assert entry["generated_at"] == manifest["generated_at"]
    assert entry["duration_s"] >= 0
    source_ids = {source["id"] for source in entry["sources"]}
    assert {"alerta_rio", "redemet", "open_meteo"} <= source_ids
    assert entry["warnings_count"] == len(manifest["build"]["warnings"])

    # Nenhuma coordenada das faixas pode estar grosseiramente fora do bounding box do Rio.
    west, south, east, north = geo.bounds_wgs84
    def walk(coords):
        if isinstance(coords[0], (int, float)):
            lon, lat = coords
            assert west - 0.01 <= lon <= east + 0.01
            assert south - 0.01 <= lat <= north + 0.01
        else:
            for child in coords:
                walk(child)
    for feature in surface["features"]:
        walk(feature["geometry"]["coordinates"])

    assert len(stations["features"]) == 10
    by_source = {}
    for feature in stations["features"]:
        props = feature["properties"]
        by_source[props["source"]] = by_source.get(props["source"], 0) + 1
        assert props["neighborhood"]
        assert "temperature_c" in props
        assert props["is_demo"] == (props["source"] == "demo")
        assert props["source_label"]
        assert props["role"] == "city"
        assert isinstance(props["elevation_m"], (int, float))
        assert props["anomaly_c"] == pytest.approx(round(props["temperature_c"] - latest["city_mean_c"], 1), abs=0.11)
        assert props["lag_minutes"] == 0
    assert by_source == {"alerta_rio": 3, "demo": 7}
    demo_feature = next(f for f in stations["features"] if f["properties"]["is_demo"])
    assert "sintético" in demo_feature["properties"]["description"].lower()

    # Lapse + anomalia
    assert latest["city_real_station_count"] == 3
    assert latest["border_station_count"] == 0
    assert latest["city_total_station_count"] == 10
    assert latest["elevation_adjusted"] is True
    assert latest["lapse_rate_c_per_km"] == 6.5
    assert latest["lapse_source"] == "fixed"
    assert manifest["context"]["aerodrome_bulletins"] == {"provider": None, "aerodromes": {}}
    assert manifest["context"]["sounding"] is None
    assert latest["validation"]["n"] == 3
    assert latest["validation"]["baseline_mae_c"] is not None
    assert latest["validation"]["elevation_adjusted"] is True
    assert latest["surface_min_c"] <= latest["station_min_c"] + 0.2
    assert latest["anomaly_min_c"] < 0 < latest["anomaly_max_c"]

    anomaly = json.loads(
        (processed / "snapshots" / "20261227T1600" / "surface-anomaly.geojson").read_text()
    )
    assert anomaly["mode"] == "anomaly"
    assert len(anomaly["features"]) >= 2
    anomaly_areas = []
    for feature in anomaly["features"]:
        props = feature["properties"]
        assert 0 <= props["band"] <= len(manifest["anomaly"]["bands"]) - 1
        assert props["area_km2"] > 0
        assert props["label"]
        assert "°C" in props["label"]
        anomaly_areas.append(props["area_km2"])
    assert sum(anomaly_areas) == pytest.approx(total_area_km2, rel=0.02)
    assert list(latest["anomaly_area_km2"].keys()) == [str(f["properties"]["band"]) for f in anomaly["features"]]
    assert manifest["anomaly"]["baseline"] == "mean_area_weighted_surface_c"
    assert [band["short"] for band in manifest["anomaly"]["bands"]][0] == "<−3"
    assert manifest["elevation"]["tiles"] == ["S23W043", "S23W044", "S24W043", "S24W044"]


def test_build_offline_without_demo_sensors_keeps_only_real_points(settings: Settings) -> None:
    standard_seed(settings)
    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=False, use_open_meteo=False),
    )
    latest = manifest["snapshots"][-1]
    assert latest["station_count"] == 3
    assert latest["real_station_count"] == 3
    assert latest["demo_station_count"] == 0
    assert "demo" not in latest["source_counts"]
    stations = json.loads(
        (settings.processed_dir / "snapshots" / "20261227T1600" / "stations.geojson").read_text()
    )
    assert all(not feature["properties"]["is_demo"] for feature in stations["features"])
    assert any("meta é 12 a 15" in warning for warning in latest["warnings"])


def test_build_with_own_sensor_csv_and_demo_fill_cap(settings: Settings) -> None:
    standard_seed(settings)
    # 3 reais do Alerta + 1 sensor próprio = 4 reais; demonstração completa até 12 (8 necessários, mas só há 7).
    settings.sensors_file.write_text(
        "station_id,name,latitude,longitude,observed_at,temperature_c,humidity_pct\n"
        "meu-iraja,Irajá própria,-22.8340,-43.3233,2026-12-27T16:00:00-03:00,34.5,60\n",
        encoding="utf-8",
    )
    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False),
    )
    latest = manifest["snapshots"][-1]
    assert latest["station_count"] == 11
    assert latest["real_station_count"] == 4
    assert latest["demo_station_count"] == 7
    assert latest["source_counts"]["sensor"] == 1
    stations = json.loads(
        (settings.processed_dir / "snapshots" / "20261227T1600" / "stations.geojson").read_text()
    )
    own = next(f for f in stations["features"] if f["properties"]["source"] == "sensor")
    assert own["properties"]["name"] == "Irajá própria"
    assert own["properties"]["is_demo"] is False
    assert own["properties"]["source_label"] == "Sensor próprio"


def test_border_stations_support_idw_but_do_not_count_toward_city_target(settings: Settings) -> None:
    standard_seed(settings)
    inmet_dir = settings.raw_dir / "inmet" / "2026-12-27_2026-12-27"
    inmet_dir.mkdir(parents=True, exist_ok=True)
    for code in ("A652", "A636", "A621", "A602", "A603", "A601"):
        payload = [{"DT_MEDICAO": "2026-12-27", "HR_MEDICAO": "1900", "TEM_INS": "31.0"}]
        (inmet_dir / f"{code}.json").write_text(json.dumps(payload), encoding="utf-8")

    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False),
    )
    latest = manifest["snapshots"][-1]
    assert latest["label_time"] == "16:00"
    assert latest["city_real_station_count"] == 7  # 3 Alerta + 4 INMET no município
    assert latest["border_station_count"] == 2  # A603 Xerém + A601 Seropédica
    assert latest["demo_station_count"] == 5  # completa 12 no município
    assert latest["city_total_station_count"] == 12
    assert latest["station_count"] == 14  # 12 no município + 2 de borda no IDW
    assert latest["real_station_count"] == 9  # 7 no município + 2 de borda
    assert latest["source_counts"]["inmet"] == 6
    assert latest["source_counts"]["demo"] == 5
    assert latest["validation"]["n"] == 7  # LOO só nas reais do município
    assert manifest["build"]["has_border_stations"] is True

    earlier = manifest["snapshots"][0]
    assert earlier["label_time"] == "15:00"
    assert earlier["city_real_station_count"] == 3
    assert earlier["border_station_count"] == 0
    assert earlier["demo_station_count"] == 7

    stations = json.loads(
        (settings.processed_dir / "snapshots" / "20261227T1600" / "stations.geojson").read_text()
    )
    border = [f for f in stations["features"] if f["properties"]["role"] == "border"]
    assert {f["properties"]["operator_id"] for f in border} == {"A603", "A601"}
    assert all(f["properties"]["source"] == "inmet" and not f["properties"]["is_demo"] for f in border)
    assert all("borda" in f["properties"]["name"].lower() for f in border)
    border_geo = [f for f in stations["features"] if f["properties"]["role"] == "city"]
    assert len(border_geo) == 12


def test_select_demo_observations_prefers_far_from_real_points_and_never_exceeds_needed() -> None:
    ref = datetime(2026, 12, 27, 16, 0, tzinfo=LOCAL_TZ)
    candidates = [
        Observation(station=station, observed_at=ref, temperature_c=30.0, is_demo=True)
        for station in demo_stations()
    ]
    selected = _select_demo_observations([], candidates, needed=4)
    assert len(selected) == 4
    assert len({obs.station.id for obs in selected}) == 4
    assert _select_demo_observations([], candidates, needed=0) == []
    assert len(_select_demo_observations([], candidates, needed=99)) == len(candidates)

    # Uma estação real exatamente em cima de Irajá (demo) faz Irajá perder prioridade.
    near = Station(
        id="alerta-x",
        name="Perto de Irajá",
        latitude=-22.8339,
        longitude=-43.3233,
        source="sensor",
    )
    real = Observation(station=near, observed_at=ref, temperature_c=32.0)
    chosen = _select_demo_observations([real], candidates, needed=6)
    assert len(chosen) == 6
    assert "demo-iraja" not in {obs.station.id for obs in chosen}
    assert DEMO_FILL_TARGET == 12


def test_lapse_mode_sounding_applies_only_within_12h_window_and_falls_back(settings: Settings) -> None:
    # 07:00 local (10:00 UTC) é anterior à sondagem 12Z; 15:00 e 16:00 (18:00/19:00 UTC) estão na janela.
    seed_alerta_cache(
        settings,
        {
            "19": [("07:00:00", "27,0"), ("15:00:00", "32,0"), ("16:00:00", "33,8")],
            "20": [("07:00:00", "24,0"), ("15:00:00", "29,5"), ("16:00:00", "30,4")],
            "22": [("07:00:00", "23,0"), ("15:00:00", "28,2"), ("16:00:00", "29,0")],
        },
    )
    cache_path = settings.raw_dir / "redemet" / "temp" / "latest.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(redemet_temp_payload()), encoding="utf-8")

    manifest = build_snapshots(
        settings,
        BuildOptions(
            offline=True,
            demo_sensors=True,
            use_open_meteo=False,
            lapse_mode="sounding",
        ),
    )
    snaps = {snap["label_time"]: snap for snap in manifest["snapshots"]}
    assert set(snaps) == {"07:00", "15:00", "16:00"}
    assert snaps["07:00"]["lapse_source"] == "fixed"
    assert snaps["07:00"]["lapse_rate_c_per_km"] == 6.5
    for label in ("15:00", "16:00"):
        assert snaps[label]["lapse_source"] == "sounding"
        assert snaps[label]["lapse_rate_c_per_km"] == pytest.approx(5.58, abs=0.05)
    assert manifest["elevation"]["lapse_mode"] == "sounding"
    assert manifest["context"]["sounding"] is not None
    assert manifest["context"]["sounding"]["lapse_c_per_km"] == pytest.approx(5.58, abs=0.05)
    assert manifest["context"]["sounding"]["inversion"] is False
    # Status da sondagem em cache offline.
    statuses = {status["id"]: status for status in manifest["build"]["sources_status"]}
    assert statuses["redemet_temp"]["mode"] == "cache"

    # Sem cache de sondagem, o modo sounding cai no Γ fixo (fallback) e não quebra o build.
    cache_path.unlink()
    fallback_manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False, lapse_mode="sounding"),
    )
    assert all(snap["lapse_source"] == "fixed" for snap in fallback_manifest["snapshots"])
    assert all(snap["lapse_rate_c_per_km"] == 6.5 for snap in fallback_manifest["snapshots"])
    assert fallback_manifest["context"]["sounding"] is None


def test_build_without_any_real_data_raises_build_error(settings: Settings) -> None:
    with pytest.raises(BuildError, match="Nenhuma observação real"):
        build_snapshots(settings, BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False))


def test_failed_build_preserves_previous_processed_artifacts(settings: Settings) -> None:
    standard_seed(settings)
    build_snapshots(settings, BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False))
    previous = (settings.processed_dir / "manifest.json").read_bytes()

    # Remove o cache e tenta de novo: deve falhar sem destruir o build anterior.
    shutil.rmtree(settings.raw_dir / "alerta")
    with pytest.raises(BuildError):
        build_snapshots(settings, BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False))
    assert (settings.processed_dir / "manifest.json").read_bytes() == previous
    assert not (settings.data_dir / ".processed.tmp").exists()
    history = [json.loads(line) for line in settings.build_history_file.read_text(encoding="utf-8").splitlines()]
    assert history[0]["status"] == "ok"
    assert history[-1]["status"] == "error"
    assert history[-1]["mode"] == "offline"
    assert "BuildError" in history[-1]["error"]
    assert "Nenhuma observação real" in history[-1]["error"]


def test_build_generates_landcover_diagnostics_and_bairros_artifact(settings: Settings) -> None:
    standard_seed(settings)
    manifest = build_snapshots(
        settings,
        BuildOptions(offline=True, demo_sensors=True, use_open_meteo=False),
    )
    assert manifest["landcover"]["available"] is True
    assert manifest["landcover"]["source"].startswith("Uso do Solo 2019")
    assert manifest["landcover"]["mapbiomas"]["used"] is False
    assert manifest["landcover"]["ndvi"]["scenes_used"] >= 1
    assert manifest["covariate"]["mode"] == "off"
    assert manifest["covariate"]["active_snapshots"] == 0
    assert manifest["interpolation"]["method"] == "IDW + lapse rate"

    latest = manifest["snapshots"][-1]
    assert latest["bairros_url"] == f"snapshots/{latest['id']}/bairros.json"
    diagnostics = latest["diagnostics"]
    assert diagnostics["bairros_count"] >= 150
    correlations = diagnostics["correlations"]
    assert correlations["n_bairros"] >= 150
    assert set(correlations["pearson"]) >= {"urban", "tree", "ndvi", "elevation"}
    assert "partial_controlling_elevation" in correlations
    assert set(diagnostics["strata"]) == {"high_urban", "low_urban", "high_tree", "low_tree"}
    payload = json.loads(
        (settings.processed_dir / "snapshots" / latest["id"] / "bairros.json").read_text(encoding="utf-8")
    )
    assert payload["snapshot_id"] == latest["id"]
    assert payload["correlations"] == correlations
    assert len(payload["bairros"]) == diagnostics["bairros_count"]
    bairro = payload["bairros"][0]
    for field in (
        "name",
        "mean_anomaly_c",
        "mean_temp_c",
        "urban_fraction",
        "tree_fraction",
        "ndvi_mean",
        "mean_elevation_m",
        "area_km2",
    ):
        assert field in bairro
    assert all(0.0 <= (item["urban_fraction"] or 0.0) <= 1.0 for item in payload["bairros"])
    night = manifest["context"]["diagnostics"]["night_cooling"]
    assert night["available"] is False  # só há 15:00 e 16:00 neste teste
    assert latest["covariate"]["active"] is False
    assert latest["covariate"]["mode"] == "off"
