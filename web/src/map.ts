import {
  AttributionControl,
  type AddLayerObject,
  type GeoJSONSource,
  Map as MlMap,
  type MapOptions,
  NavigationControl,
  type PaddingOptions,
  Popup,
  setWorkerUrl,
} from "maplibre-gl";
import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { getBairros, type StationsCollection, type SurfaceCollection } from "./api";
import { bandForTemperature, escapeHtml, fmt1, fmtInt, fmtSigned, formatDayHour, formatHour } from "./format";
import { overlayScale, overlayValueLabel, type ThematicOverlay } from "./overlays";
import type { BairrosDiagnostics, BairroStats, Band, Manifest, MapMode, StationProperties } from "./types";

const CARTO_DARK_STYLE_URL = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";
const FALLBACK_GLYPHS_URL = "https://tiles.basemaps.cartocdn.com/v/20261118-01/fonts/{fontstack}/{range}.pbf";
const LABEL_FONT = ["Montserrat SemiBold", "Open Sans Bold", "Noto Sans Regular"];
const MOBILE_BREAKPOINT = 900;

// O MapLibre 6 procura o worker em ./maplibre-gl-worker.mjs relativo ao bundle.
setWorkerUrl(maplibreWorkerUrl);

type MapStyle = NonNullable<MapOptions["style"]>;

const EMPTY_FC = { type: "FeatureCollection", features: [] } as const;

export interface MapCallbacks {
  onBandSelect?: (band: number | null) => void;
}

export interface MapController {
  map: MlMap;
  applySnapshot: (
    surface: SurfaceCollection,
    stations: StationsCollection,
    mode: MapMode,
    absoluteBands: Band[],
    anomalyBands: Band[],
    cityMeanC: number,
  ) => void;
  setStationsVisible: (visible: boolean) => void;
  setBairrosVisible: (visible: boolean) => void;
  setOverlay: (overlay: ThematicOverlay, diagnostics: BairrosDiagnostics | null) => void;
  fitToMunicipality: (animate?: boolean) => void;
  destroy: () => void;
}

function fallbackStyle(): MapStyle {
  return {
    version: 8,
    glyphs: FALLBACK_GLYPHS_URL,
    sources: {},
    layers: [
      {
        id: "background",
        type: "background",
        paint: { "background-color": "#08101b" },
      },
    ],
  } as unknown as MapStyle;
}

async function fetchBaseStyle(): Promise<MapStyle> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(CARTO_DARK_STYLE_URL, { signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return (await response.json()) as MapStyle;
  } catch {
    // Sem o estilo externo o mapa continua funcional sobre um fundo escuro local.
    return fallbackStyle();
  } finally {
    window.clearTimeout(timer);
  }
}

function bandColorExpression(bands: Band[]): unknown[] {
  const expression: unknown[] = ["match", ["get", "band"]];
  for (const band of bands) expression.push(band.index, band.color);
  expression.push(bands[bands.length - 1]?.color ?? "#94a3b8");
  return expression;
}

function valueColorExpression(bands: Band[], field: string): unknown[] {
  const expression: unknown[] = ["step", ["get", field], bands[0]?.color ?? "#94a3b8"];
  for (let index = 1; index < bands.length; index += 1) {
    expression.push(bands[index - 1].max_c, bands[index].color);
  }
  return expression;
}

function visibility(visible: boolean): "visible" | "none" {
  return visible ? "visible" : "none";
}

export async function createMapController(
  container: HTMLElement,
  panel: HTMLElement,
  manifest: Manifest,
  callbacks: MapCallbacks = {},
): Promise<MapController> {
  const baseStyle = await fetchBaseStyle();
  const map = new MlMap({
    container,
    style: baseStyle,
    center: manifest.municipality.center,
    zoom: 9.15,
    minZoom: 8,
    maxZoom: 15.5,
    attributionControl: false,
    dragRotate: false,
    pitchWithRotate: false,
  });
  map.touchZoomRotate.disableRotation();
  if (window.location.hash.includes("debug")) {
    // Gancho opcional para testes/depuração: abra a página com #debug.
    (window as unknown as { __ilhasMap?: MlMap }).__ilhasMap = map;
  }

  map.addControl(new NavigationControl({ showCompass: false, visualizePitch: false }), "top-right");
  map.addControl(
    new AttributionControl({
      compact: true,
      customAttribution:
        'Temperatura: Alerta Rio, METAR (REDEMET/NOAA), INMET, Open-Meteo, SRTM e data.rio · Interpolação IDW + lapse própria · <a href="https://maplibre.org/" target="_blank" rel="noreferrer">MapLibre</a>',
    }),
    "top-right",
  );
  const attributionElement = container.querySelector<HTMLDetailsElement>(".maplibregl-ctrl-attrib");
  if (attributionElement) {
    // O MapLibre 6 inicia o atributo compacto aberto; deixamos apenas o botão (i).
    attributionElement.open = false;
    attributionElement.classList.remove("maplibregl-compact-show");
  }

  await new Promise<void>((resolve) => {
    if (map.loaded()) resolve();
    else map.once("load", () => resolve());
  });

  const absoluteBands = manifest.bands;
  const initialTemperatureColor = valueColorExpression(absoluteBands, "temperature_c") as never;

  map.addSource("bairros", { type: "geojson", data: EMPTY_FC as never });
  map.addSource("surface", { type: "geojson", data: EMPTY_FC as never, promoteId: "band" });
  map.addSource("municipio", { type: "geojson", data: EMPTY_FC as never });
  map.addSource("stations", { type: "geojson", data: EMPTY_FC as never });

  map.addLayer({
    id: "bairros-fill",
    type: "fill",
    source: "bairros",
    layout: { visibility: "none" },
    paint: {
      "fill-color": "#475569" as never,
      "fill-opacity": 0.82,
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "bairros-line",
    type: "line",
    source: "bairros",
    layout: { visibility: "none" },
    paint: {
      "line-color": "rgba(226, 232, 240, 0.34)",
      "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.55, 12, 1.0],
      "line-dasharray": [2, 2],
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "surface-fill",
    type: "fill",
    source: "surface",
    paint: {
      "fill-color": bandColorExpression(absoluteBands) as never,
      "fill-opacity": ["case", ["boolean", ["feature-state", "selected"], false], 0.95, 0.82] as never,
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "surface-outline",
    type: "line",
    source: "surface",
    layout: { "line-join": "round", "line-cap": "round" },
    paint: {
      "line-color": "rgba(5, 11, 20, 0.55)",
      "line-width": 0.8,
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "municipio-line",
    type: "line",
    source: "municipio",
    paint: {
      "line-color": "rgba(241, 245, 249, 0.62)",
      "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.8, 12, 1.5],
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "stations-halo",
    type: "circle",
    source: "stations",
    paint: {
      "circle-color": initialTemperatureColor,
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 10, 12, 17] as never,
      "circle-opacity": 0.22,
      "circle-blur": 0.55,
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "stations-demo-ring",
    type: "circle",
    source: "stations",
    filter: ["==", ["get", "is_demo"], true] as never,
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 9.5, 12, 13] as never,
      "circle-color": "rgba(0, 0, 0, 0)",
      "circle-stroke-color": "#fbbf24",
      "circle-stroke-width": 1.4,
      "circle-stroke-opacity": 0.95,
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "stations-border-ring",
    type: "circle",
    source: "stations",
    filter: ["==", ["get", "role"], "border"] as never,
    paint: {
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 9, 12, 14] as never,
      "circle-color": "rgba(0, 0, 0, 0)",
      "circle-stroke-color": "#e2e8f0",
      "circle-stroke-width": 1.2,
      "circle-stroke-opacity": 0.75,
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "stations-circle",
    type: "circle",
    source: "stations",
    paint: {
      "circle-color": initialTemperatureColor,
      "circle-radius": ["case", ["==", ["get", "is_demo"], true], 5.1, 6.2] as never,
      "circle-stroke-color": ["case", ["==", ["get", "is_demo"], true], "#fbbf24", "#ffffff"] as never,
      "circle-stroke-width": 2,
    },
  } as unknown as AddLayerObject);

  map.addLayer({
    id: "stations-label",
    type: "symbol",
    source: "stations",
    minzoom: 9.6,
    layout: {
      "text-field": ["get", "temp_label"] as never,
      "text-font": LABEL_FONT,
      "text-size": ["interpolate", ["linear"], ["zoom"], 9.6, 9.5, 12, 12] as never,
      "text-offset": [0, -1.35] as never,
      "text-anchor": "bottom",
      "text-allow-overlap": true,
      "text-ignore-placement": true,
    },
    paint: {
      "text-color": "#f8fafc",
      "text-halo-color": "rgba(5, 11, 20, 0.92)",
      "text-halo-width": 2.2,
    },
  } as unknown as AddLayerObject);

  const stationClickLayers = [
    "stations-circle",
    "stations-label",
    "stations-demo-ring",
    "stations-border-ring",
    "stations-halo",
  ];

  void Promise.all([
    getBairros()
      .then((data) => {
        baseBairros = data;
        refreshBairroSource();
      })
      .catch(() => undefined),
    fetch("/api/municipio.geojson")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (data) (map.getSource("municipio") as GeoJSONSource | undefined)?.setData(data as never);
      })
      .catch(() => undefined),
  ]);

  const popup: Popup = new Popup({
    closeButton: true,
    closeOnClick: false,
    offset: 14,
    maxWidth: "320px",
    className: "heat-popup",
  });

  let selectedBand: number | null = null;
  let totalSurfaceArea = 0;
  let activeMode: MapMode = "absolute";
  let activeBands: Band[] = absoluteBands;
  let cityMeanC = 0; // sobrescrito no primeiro applySnapshot
  let baseBairros: Awaited<ReturnType<typeof getBairros>> | null = null;
  let diagnostics: BairrosDiagnostics | null = null;
  let overlay: ThematicOverlay = "none";
  let bairrosVisible = false;

  function overlayActive(): boolean {
    return overlay !== "none" && diagnostics !== null;
  }

  function overlayColorExpressionFor(): unknown {
    if (overlay === "none") return "#475569";
    const scale = overlayScale(overlay, manifest);
    const step: unknown[] = ["step", ["get", "overlay_value"], scale.colors[0]];
    for (let index = 1; index < scale.colors.length; index += 1) {
      step.push(scale.thresholds[index - 1], scale.colors[index]);
    }
    return ["case", ["boolean", ["get", "overlay_missing"], true], "#475569", step];
  }

  function refreshBairroSource(): void {
    const source = map.getSource("bairros") as GeoJSONSource | undefined;
    if (!baseBairros || !source) return;
    const statsByName = new Map<string, BairroStats>();
    if (diagnostics) {
      for (const bairro of diagnostics.bairros) statsByName.set(bairro.name, bairro);
    }
    const scale = overlay !== "none" ? overlayScale(overlay, manifest) : null;
    const features = baseBairros.features.map((feature) => {
      const name = String((feature.properties as { nome?: string } | null)?.nome ?? "");
      const stats = statsByName.get(name);
      const raw = scale && stats ? stats[scale.field] : null;
      const value = typeof raw === "number" && Number.isFinite(raw) ? raw : null;
      return {
        ...feature,
        properties: { ...feature.properties, overlay_value: value, overlay_missing: value === null },
      };
    });
    source.setData({ ...baseBairros, features } as never);
  }

  function clearBandSelection(): void {
    if (selectedBand === null) return;
    const band = selectedBand;
    selectedBand = null;
    try {
      map.setFeatureState({ source: "surface", id: band }, { selected: false });
    } catch {
      // fonte ainda não carregada
    }
    callbacks.onBandSelect?.(null);
  }

  function closePopup(): void {
    if (popup.isOpen()) popup.remove();
  }

  popup.on("close", () => clearBandSelection());

  function stationPopupHtml(props: StationProperties): string {
    const demo = Boolean(props.is_demo);
    const border = props.role === "border";
    const anomaly = typeof props.anomaly_c === "number" ? props.anomaly_c : null;
    const anomalyMode = activeMode === "anomaly" && anomaly !== null;
    const activeValue = anomalyMode ? (anomaly as number) : props.temperature_c;
    const band = bandForTemperature(activeValue, activeBands);
    const humidity =
      typeof props.humidity_pct === "number"
        ? `${fmt1(props.humidity_pct)}%${props.humidity_estimated ? " (est.)" : ""}`
        : "—";
    const elevation = typeof props.elevation_m === "number" ? `${fmtInt(Math.round(props.elevation_m))} m` : "—";
    const pressure = typeof props.pressure_hpa === "number" ? `${fmtInt(Math.round(props.pressure_hpa))} hPa` : "—";
    const wind =
      typeof props.wind_speed_kmh === "number"
        ? `${fmtInt(Math.round(props.wind_speed_kmh))} km/h${typeof props.wind_dir_deg === "number" ? ` · ${props.wind_dir_deg}°` : ""}`
        : "—";
    const lag = typeof props.lag_minutes === "number" ? props.lag_minutes : 0;
    const reading = `${formatHour(props.observed_at)}${lag > 0 ? ` · −${lag} min` : ""}`;
    const weather = typeof props.weather === "string" && props.weather ? ` · ${props.weather}` : "";
    const source = `${escapeHtml(props.source_label)}${demo ? " · sintético" : ""}${escapeHtml(weather)}`;
    const primary = anomalyMode ? fmtSigned(activeValue) : fmt1(activeValue);
    const secondary = anomalyMode
      ? `${fmt1(props.temperature_c)} °C absoluta`
      : anomaly !== null
        ? `${fmtSigned(anomaly)} °C em relação à média da cidade`
        : "";

    const tafParts: string[] = [];
    if (typeof props.taf_max_c === "number") {
      const when = props.taf_max_at ? ` · ${formatDayHour(props.taf_max_at)}` : "";
      tafParts.push(`<strong>Máx. ${fmt1(props.taf_max_c)} °C</strong>${when}`);
    }
    if (typeof props.taf_min_c === "number") {
      const when = props.taf_min_at ? ` · ${formatDayHour(props.taf_min_at)}` : "";
      tafParts.push(`Mín. ${fmt1(props.taf_min_c)} °C${when}`);
    }
    const tafBlock = tafParts.length
      ? `<div class="popup-taf"><span class="kicker">Previsão TAF (REDEMET) · não é medição</span><p>${tafParts.join(" &nbsp;|&nbsp; ")}</p></div>`
      : "";
    const warnings = Array.isArray(props.aerodrome_warnings) ? props.aerodrome_warnings : [];
    const warningBlock = warnings.length
      ? `<p class="popup-warning"><strong>Aviso de aeródromo:</strong> ${escapeHtml(warnings.join(" "))}</p>`
      : "";

    return `
      <div class="popup-card">
        <div class="popup-head">
          <span class="popup-swatch" style="background:${escapeHtml(band.color)}"></span>
          <div>
            <span class="popup-kicker">${source}</span>
            <strong class="popup-title">${escapeHtml(props.name)}</strong>
          </div>
        </div>
        <div class="popup-temp${anomalyMode ? " popup-temp--anomaly" : ""}">${primary}<span>°C</span></div>
        ${secondary ? `<p class="popup-alt">${secondary}</p>` : ""}
        <dl class="popup-meta">
          <div><dt>Bairro</dt><dd>${escapeHtml(props.neighborhood ?? "—")}</dd></div>
          <div><dt>Leitura</dt><dd>${escapeHtml(reading)}</dd></div>
          <div><dt>Umidade</dt><dd>${humidity}</dd></div>
          <div><dt>Vento</dt><dd>${wind}</dd></div>
          <div><dt>Pressão</dt><dd>${pressure}</dd></div>
          <div><dt>Altitude</dt><dd>${elevation}</dd></div>
        </dl>
        ${tafBlock}
        ${warningBlock}
        ${
          border
            ? `<p class="popup-role">Estação de borda — fora do município; usada como apoio no IDW.</p>`
            : ""
        }
        ${
          demo
            ? `<p class="popup-demo">${escapeHtml(props.description ?? "Sensor sintético de demonstração — não é uma medição real.")}</p>`
            : ""
        }
      </div>`;
  }

  function bairroPopupHtml(name: string, stats: BairroStats | null): string {
    const scale = overlay !== "none" ? overlayScale(overlay, manifest) : null;
    const title = scale?.title ?? "Diagnóstico por bairro";
    const color = scale ? scale.colors[Math.min(scale.colors.length - 1, 3)] : "#94a3b8";
    if (!stats) {
      return `
        <div class="popup-card">
          <div class="popup-head">
            <span class="popup-swatch" style="background:${escapeHtml(color)}"></span>
            <div><span class="popup-kicker">Diagnóstico por bairro</span><strong class="popup-title">${escapeHtml(name || "Bairro")}</strong></div>
          </div>
          <p class="popup-note">Sem estatísticas para este bairro neste horário.</p>
        </div>`;
    }
    const overlayValue = scale ? overlayValueLabel(scale.id, stats[scale.field] as number | null) : "—";
    const anomaly =
      typeof stats.mean_anomaly_c === "number" ? `${fmtSigned(stats.mean_anomaly_c)}<span>°C</span>` : "—";
    const pct = (value: number | null | undefined): string =>
      typeof value === "number" && Number.isFinite(value) ? `${fmtInt(Math.round(value * 100))}%` : "—";
    return `
      <div class="popup-card">
        <div class="popup-head">
          <span class="popup-swatch" style="background:${escapeHtml(color)}"></span>
          <div>
            <span class="popup-kicker">Diagnóstico por bairro · ${escapeHtml(title)}</span>
            <strong class="popup-title">${escapeHtml(stats.name)}</strong>
          </div>
        </div>
        <div class="popup-temp popup-temp--anomaly">${anomaly}</div>
        <p class="popup-alt">anomalia média em relação à cidade</p>
        <dl class="popup-meta">
          <div><dt>${escapeHtml(scale?.title ?? "Camada")}</dt><dd>${escapeHtml(overlayValue)}</dd></div>
          <div><dt>Temp. média</dt><dd>${typeof stats.mean_temp_c === "number" ? `${fmt1(stats.mean_temp_c)} °C` : "—"}</dd></div>
          <div><dt>Urbano</dt><dd>${pct(stats.urban_fraction)}</dd></div>
          <div><dt>Arborização</dt><dd>${pct(stats.tree_fraction)}</dd></div>
          <div><dt>NDVI</dt><dd>${typeof stats.ndvi_mean === "number" ? fmt1(stats.ndvi_mean) : "—"}</dd></div>
          <div><dt>Altitude</dt><dd>${typeof stats.mean_elevation_m === "number" ? `${fmtInt(Math.round(stats.mean_elevation_m))} m` : "—"}</dd></div>
        </dl>
        <p class="popup-note">Média das células de 250 m no bairro (${fmt1(stats.area_km2)} km²). Cobertura: Uso do Solo 2019 (data.rio/IPP); NDVI: Sentinel-2 L2A.</p>
      </div>`;
  }

  function bandPopupHtml(label: string, color: string, areaKm2: number): string {
    const percent = totalSurfaceArea > 0 ? (areaKm2 / totalSurfaceArea) * 100 : 0;
    const anomalyMode = activeMode === "anomaly";
    const kicker = anomalyMode ? "Anomalia térmica estimada" : "Faixa térmica estimada";
    const note = anomalyMode
      ? `${fmtInt(areaKm2)} km² · ${fmt1(percent)}% do município. Desvio em relação à média da cidade (${fmt1(cityMeanC)} °C).`
      : `${fmtInt(areaKm2)} km² · ${fmt1(percent)}% do município. Superfície interpolada por IDW com correção altimétrica; clique em uma estação para ver a leitura observada.`;
    return `
      <div class="popup-card">
        <div class="popup-head">
          <span class="popup-swatch" style="background:${escapeHtml(color)}"></span>
          <div>
            <span class="popup-kicker">${kicker}</span>
            <strong class="popup-title">${escapeHtml(label)}</strong>
          </div>
        </div>
        <p class="popup-note">${note}</p>
      </div>`;
  }

  map.on("click", (event) => {
    const stationHits = map.queryRenderedFeatures(event.point, { layers: stationClickLayers });
    if (stationHits.length > 0) {
      const feature = stationHits[0];
      if (feature.geometry.type !== "Point") return;
      closePopup();
      clearBandSelection();
      const coordinates = feature.geometry.coordinates as [number, number];
      popup
        .setLngLat(coordinates)
        .setHTML(stationPopupHtml(feature.properties as StationProperties))
        .addTo(map);
      return;
    }
    if (overlayActive()) {
      const bairroHits = map.queryRenderedFeatures(event.point, { layers: ["bairros-fill"] });
      if (bairroHits.length > 0) {
        const feature = bairroHits[0];
        const props = (feature.properties ?? {}) as { nome?: string; overlay_value?: number | null };
        const name = String(props.nome ?? "");
        const stats = diagnostics?.bairros.find((item) => item.name === name) ?? null;
        closePopup();
        clearBandSelection();
        popup.setLngLat(event.lngLat).setHTML(bairroPopupHtml(name, stats)).addTo(map);
        return;
      }
      closePopup();
      return;
    }
    const bandHits = map.queryRenderedFeatures(event.point, { layers: ["surface-fill"] });
    if (bandHits.length > 0) {
      const feature = bandHits[0];
      const props = feature.properties ?? {};
      const bandIndex = Number(props.band);
      if (!Number.isFinite(bandIndex)) return;
      closePopup();
      clearBandSelection();
      selectedBand = bandIndex;
      try {
        map.setFeatureState({ source: "surface", id: bandIndex }, { selected: true });
      } catch {
        // ignora estado de feature se a fonte não estiver pronta
      }
      callbacks.onBandSelect?.(bandIndex);
      popup
        .setLngLat(event.lngLat)
        .setHTML(
          bandPopupHtml(String(props.label ?? ""), String(props.color ?? "#94a3b8"), Number(props.area_km2 ?? 0)),
        )
        .addTo(map);
      return;
    }
    closePopup();
  });

  for (const layer of ["surface-fill", "bairros-fill", ...stationClickLayers]) {
    map.on("mouseenter", layer, () => {
      map.getCanvas().style.cursor = "pointer";
    });
    map.on("mouseleave", layer, () => {
      map.getCanvas().style.cursor = "";
    });
  }

  function getMapPadding(): PaddingOptions {
    const panelRect = panel.getBoundingClientRect();
    if (window.innerWidth <= MOBILE_BREAKPOINT) {
      const bottom = Math.max(40, Math.round(panelRect.height) + 14);
      return {
        top: 78,
        bottom: Math.min(bottom, Math.max(40, window.innerHeight - 170)),
        left: 8,
        right: 8,
      };
    }
    return {
      top: 40,
      bottom: 36,
      left: Math.max(400, Math.round(panelRect.right) + 26),
      right: 26,
    };
  }

  function fitToMunicipality(animate = false): void {
    const [west, south, east, north] = manifest.municipality.bounds_wgs84;
    map.fitBounds(
      [
        [west, south],
        [east, north],
      ],
      {
        padding: getMapPadding(),
        duration: animate ? 650 : 0,
        maxZoom: 11.2,
      },
    );
  }

  function refreshMapSize(): void {
    map.resize();
    fitToMunicipality(false);
  }

  let resizeTimer: number | undefined;
  const onWindowResize = (): void => {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(refreshMapSize, 180);
  };
  window.addEventListener("resize", onWindowResize);

  function applySnapshot(
    surface: SurfaceCollection,
    stations: StationsCollection,
    mode: MapMode,
    nextAbsoluteBands: Band[],
    nextAnomalyBands: Band[],
    meanC: number,
  ): void {
    closePopup();
    clearBandSelection();
    activeMode = mode;
    activeBands = mode === "anomaly" ? nextAnomalyBands : nextAbsoluteBands;
    cityMeanC = meanC;

    totalSurfaceArea = surface.features.reduce(
      (sum, feature) => sum + Number(feature.properties?.area_km2 ?? 0),
      0,
    );
    map.setPaintProperty("surface-fill", "fill-color", bandColorExpression(activeBands) as never);
    const stationColor = valueColorExpression(
      activeBands,
      mode === "anomaly" ? "anomaly_c" : "temperature_c",
    ) as never;
    map.setPaintProperty("stations-circle", "circle-color", stationColor);
    map.setPaintProperty("stations-halo", "circle-color", stationColor);

    const enrichedStations: StationsCollection = {
      ...stations,
      features: stations.features.map((feature) => {
        const props = feature.properties;
        const value =
          mode === "anomaly" && typeof props.anomaly_c === "number" ? props.anomaly_c : props.temperature_c;
        const band = bandForTemperature(value, activeBands);
        return {
          ...feature,
          properties: {
            ...props,
            temp_label: mode === "anomaly" ? `${fmtSigned(value)}°` : `${fmt1(value)}°`,
            active_band: band.index,
          },
        };
      }),
    };
    (map.getSource("surface") as GeoJSONSource | undefined)?.setData(surface as never);
    (map.getSource("stations") as GeoJSONSource | undefined)?.setData(enrichedStations as never);
  }

  function setLayerVisibility(layerId: string, visible: boolean): void {
    if (!map.getLayer(layerId)) return;
    map.setLayoutProperty(layerId, "visibility", visibility(visible));
  }

  function setStationsVisible(visible: boolean): void {
    for (const layerId of [
      "stations-halo",
      "stations-demo-ring",
      "stations-border-ring",
      "stations-circle",
      "stations-label",
    ]) {
      setLayerVisibility(layerId, visible);
    }
  }

  function setBairrosVisible(visible: boolean): void {
    bairrosVisible = visible;
    setLayerVisibility("bairros-line", visible || overlayActive());
  }

  function setOverlay(nextOverlay: ThematicOverlay, nextDiagnostics: BairrosDiagnostics | null): void {
    overlay = nextOverlay;
    diagnostics = nextDiagnostics;
    refreshBairroSource();
    const active = overlayActive();
    closePopup();
    clearBandSelection();
    setLayerVisibility("surface-fill", !active);
    setLayerVisibility("surface-outline", !active);
    setLayerVisibility("bairros-fill", active);
    setLayerVisibility("bairros-line", active || bairrosVisible);
    if (active) {
      map.setPaintProperty("bairros-fill", "fill-color", overlayColorExpressionFor() as never);
    }
  }

  fitToMunicipality(false);

  return {
    map,
    applySnapshot,
    setStationsVisible,
    setBairrosVisible,
    setOverlay,
    fitToMunicipality,
    destroy: () => {
      window.removeEventListener("resize", onWindowResize);
      window.clearTimeout(resizeTimer);
      map.remove();
    },
  };
}
