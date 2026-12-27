import "maplibre-gl/dist/maplibre-gl.css";
import "./styles.css";

import {
  ApiError,
  getManifest,
  getSnapshotData,
  type StationsCollection,
  type SurfaceCollection,
} from "./api";
import {
  compactBandLabel,
  dominantBand,
  escapeHtml,
  fmt1,
  fmt2,
  fmtInt,
  fmtSigned,
  formatDateLong,
  formatDateTime,
  formatDayHour,
  formatHour,
  freshnessFor,
} from "./format";
import { createMapController, type MapController } from "./map";
import { overlayScale, type ThematicOverlay } from "./overlays";
import type {
  AerodromeBulletin,
  BairroStats,
  BairrosDiagnostics,
  Band,
  Manifest,
  MapMode,
  Snapshot,
  SoundingInfo,
  SourceStatus,
} from "./types";

interface SnapshotData {
  surface: SurfaceCollection;
  stations: StationsCollection;
  diagnostics: BairrosDiagnostics | null;
}

interface DiagSort {
  key: string;
  dir: 1 | -1;
}

interface AppState {
  manifest: Manifest;
  snapshots: Snapshot[];
  index: number;
  mode: MapMode;
  legendMode: string | null;
  overlay: ThematicOverlay;
  diagnostics: BairrosDiagnostics | null;
  diagSort: DiagSort;
  map: MapController;
  legendTiles: Map<number, HTMLDivElement>;
  selectedBand: number | null;
  requestSeq: number;
  loading: boolean;
  playing: boolean;
  playTimer: number | null;
  sliderTimer: number | null;
  toastTimer: number | null;
  dataCache: Map<string, SnapshotData>;
}

let state: AppState | null = null;
let manifestCheckBusy = false;

function el<T extends HTMLElement>(id: string): T {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Elemento #${id} não encontrado no HTML.`);
  return node as T;
}

function fmtCorr(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${fmt2(Math.abs(value))}`;
}

function fmtPct(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const scaled = value * 100;
  return `${digits > 0 ? fmt1(scaled) : fmtInt(Math.round(scaled))}%`;
}

const dom = {
  loader: el<HTMLDivElement>("boot-loader"),
  loaderText: el<HTMLSpanElement>("boot-loader-text"),
  fatal: el<HTMLDivElement>("fatal"),
  fatalTitle: el<HTMLHeadingElement>("fatal-title"),
  fatalMessage: el<HTMLParagraphElement>("fatal-message"),
  fatalDetail: el<HTMLPreElement>("fatal-detail"),
  fatalRetry: el<HTMLButtonElement>("fatal-retry"),
  panel: el<HTMLElement>("panel"),
  refTime: el<HTMLDivElement>("ref-time"),
  refDate: el<HTMLDivElement>("ref-date"),
  freshnessChip: el<HTMLSpanElement>("freshness-chip"),
  freshnessLabel: el<HTMLSpanElement>("freshness-label"),
  prevBtn: el<HTMLButtonElement>("prev-btn"),
  playBtn: el<HTMLButtonElement>("play-btn"),
  nextBtn: el<HTMLButtonElement>("next-btn"),
  slider: el<HTMLInputElement>("time-slider"),
  timeStart: el<HTMLSpanElement>("time-start"),
  timeCount: el<HTMLSpanElement>("time-count"),
  timeEnd: el<HTMLSpanElement>("time-end"),
  modeAbsolute: el<HTMLButtonElement>("mode-absolute"),
  modeAnomaly: el<HTMLButtonElement>("mode-anomaly"),
  demoBanner: el<HTMLDivElement>("demo-banner"),
  demoTitle: el<HTMLElement>("demo-title"),
  demoText: el<HTMLParagraphElement>("demo-text"),
  statStations: el<HTMLElement>("stat-stations"),
  statStationsSub: el<HTMLSpanElement>("stat-stations-sub"),
  secondStatCard: el<HTMLElement>("second-stat-card"),
  statSecondLabel: el<HTMLSpanElement>("stat-second-label"),
  statAmplitude: el<HTMLElement>("stat-amplitude"),
  statAmplitudeSub: el<HTMLSpanElement>("stat-amplitude-sub"),
  statThirdLabel: el<HTMLSpanElement>("stat-third-label"),
  statBandDot: el<HTMLSpanElement>("stat-band-dot"),
  statBand: el<HTMLSpanElement>("stat-band"),
  statBandSub: el<HTMLSpanElement>("stat-band-sub"),
  coverageCard: el<HTMLElement>("coverage-card"),
  statCoverage: el<HTMLElement>("stat-coverage"),
  statCoverageSub: el<HTMLSpanElement>("stat-coverage-sub"),
  legendHeading: el<HTMLHeadingElement>("legend-heading"),
  legendUnit: el<HTMLSpanElement>("legend-unit"),
  legend: el<HTMLDivElement>("legend"),
  toggleStations: el<HTMLInputElement>("toggle-stations"),
  toggleBairros: el<HTMLInputElement>("toggle-bairros"),
  overlayControl: el<HTMLDivElement>("overlay-control"),
  overlaySelect: el<HTMLSelectElement>("overlay-select"),
  diagnosticsCard: el<HTMLDivElement>("diagnostics-card"),
  diagMini: el<HTMLDivElement>("diag-mini"),
  openDiagnostics: el<HTMLButtonElement>("open-diagnostics"),
  diagnosticsDialog: el<HTMLDialogElement>("diagnostics-dialog"),
  closeDiagnostics: el<HTMLButtonElement>("close-diagnostics"),
  closeDiagnosticsFooter: el<HTMLButtonElement>("close-diagnostics-footer"),
  diagSubtitle: el<HTMLParagraphElement>("diag-subtitle"),
  diagSummary: el<HTMLDivElement>("diag-summary"),
  diagStrata: el<HTMLDivElement>("diag-strata"),
  diagNight: el<HTMLParagraphElement>("diag-night"),
  diagTable: el<HTMLTableElement>("diag-table"),
  diagTableBody: el<HTMLTableSectionElement>("diag-table-body"),
  diagNote: el<HTMLParagraphElement>("diag-note"),
  diagFooterNote: el<HTMLSpanElement>("diag-footer-note"),
  contextCard: el<HTMLDivElement>("context-card"),
  modelRef: el<HTMLDivElement>("model-ref"),
  modelRefName: el<HTMLSpanElement>("model-ref-name"),
  modelRefValue: el<HTMLElement>("model-ref-value"),
  tafRef: el<HTMLDivElement>("taf-ref"),
  tafRefDetail: el<HTMLSpanElement>("taf-ref-detail"),
  tafRefValue: el<HTMLElement>("taf-ref-value"),
  methodLine: el<HTMLParagraphElement>("method-line"),
  dialog: el<HTMLDialogElement>("about-dialog"),
  closeAbout: el<HTMLButtonElement>("close-about"),
  closeAboutFooter: el<HTMLButtonElement>("close-about-footer"),
  sourcesList: el<HTMLUListElement>("sources-list"),
  aboutGrid: el<HTMLSpanElement>("about-grid"),
  aboutCrs: el<HTMLSpanElement>("about-crs"),
  aboutLapseDetail: el<HTMLParagraphElement>("about-lapse-detail"),
  aboutAnomalyDetail: el<HTMLParagraphElement>("about-anomaly-detail"),
  aboutMethodDetail: el<HTMLParagraphElement>("about-method-detail"),
  aboutLandcoverDetail: el<HTMLParagraphElement>("about-landcover-detail"),
  aboutCovariateDetail: el<HTMLParagraphElement>("about-covariate-detail"),
  aboutSounding: el<HTMLDivElement>("about-sounding"),
  aboutLst: el<HTMLDivElement>("about-lst"),
  aboutTaf: el<HTMLDivElement>("about-taf"),
  warningsSection: el<HTMLElement>("warnings-section"),
  buildWarnings: el<HTMLUListElement>("build-warnings"),
  generatedAt: el<HTMLSpanElement>("generated-at"),
  toast: el<HTMLDivElement>("toast"),
};

function bandsFor(manifest: Manifest, mode: MapMode): Band[] {
  return mode === "anomaly" ? manifest.anomaly.bands : manifest.bands;
}

function areaMapFor(snapshot: Snapshot, mode: MapMode): Record<string, number> {
  return mode === "anomaly" ? snapshot.anomaly_area_km2 : snapshot.band_area_km2;
}

function showToast(message: string): void {
  dom.toast.textContent = message;
  dom.toast.classList.add("is-visible");
  if (state?.toastTimer) window.clearTimeout(state.toastTimer);
  const timer = window.setTimeout(() => {
    dom.toast.classList.remove("is-visible");
  }, 4200);
  if (state) state.toastTimer = timer;
}

function hideLoader(): void {
  dom.loader.classList.add("is-hidden");
}

function showFatal(title: string, message: string, detail?: string): void {
  hideLoader();
  dom.fatalTitle.textContent = title;
  dom.fatalMessage.textContent = message;
  if (detail) {
    dom.fatalDetail.textContent = detail;
    dom.fatalDetail.hidden = false;
  } else {
    dom.fatalDetail.hidden = true;
  }
  dom.fatal.hidden = false;
}

function readableError(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Ocorreu um erro inesperado.";
}

function setLoading(loading: boolean): void {
  if (!state) return;
  state.loading = loading;
  dom.panel.classList.toggle("is-loading", loading);
}

function syncModeButtons(): void {
  if (!state) return;
  const buttons: Array<[HTMLButtonElement, MapMode]> = [
    [dom.modeAbsolute, "absolute"],
    [dom.modeAnomaly, "anomaly"],
  ];
  for (const [button, mode] of buttons) {
    const active = state.mode === mode;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  }
}

function updateLegendSelection(): void {
  if (!state) return;
  for (const [bandIndex, tile] of state.legendTiles) {
    tile.classList.toggle("is-selected", state.selectedBand === bandIndex);
  }
}

function handleBandSelect(band: number | null): void {
  if (!state) return;
  state.selectedBand = band;
  updateLegendSelection();
}

function sourceStatusLabel(status: SourceStatus | undefined): string {
  if (!status) return "";
  const pieces: string[] = [];
  if (status.mode) {
    const modes: Record<string, string> = {
      online: "coleta online",
      cache: "cache local",
      sem_token: "sem token",
      sem_chave: "sem chave",
      ausente: "arquivo ausente",
      csv: "CSV importado",
      desativado: "desativado",
      indisponivel: "indisponível",
      nao_usado: "não usado nesta geração",
      erro: "erro",
    };
    pieces.push(modes[status.mode] ?? status.mode);
  }
  if (typeof status.stations_with_temperature === "number") {
    pieces.push(`${status.stations_with_temperature} estação(ões) com temperatura`);
  }
  return pieces.join(" · ");
}

interface PeakTaf {
  icao: string;
  bulletin: AerodromeBulletin;
  maxC: number;
  maxAt: string | null;
}

function peakTafForecast(manifest: Manifest): PeakTaf | null {
  const aerodromes = manifest.context.aerodrome_bulletins?.aerodromes ?? {};
  let best: PeakTaf | null = null;
  for (const icao of Object.keys(aerodromes).sort()) {
    const bulletin = aerodromes[icao];
    const maxC = bulletin.taf?.max_c;
    if (typeof maxC !== "number" || !Number.isFinite(maxC)) continue;
    if (!best || maxC > best.maxC) {
      best = { icao, bulletin, maxC, maxAt: bulletin.taf?.max_at ?? null };
    }
  }
  return best;
}

function renderSoundingChart(sounding: SoundingInfo): string {
  const levels = (sounding.levels ?? [])
    .filter(
      (level) =>
        Number.isFinite(level.height_agl_m) &&
        Number.isFinite(level.temperature_c) &&
        level.height_agl_m >= -50 &&
        level.height_agl_m <= 6000,
    )
    .sort((a, b) => a.height_agl_m - b.height_agl_m);
  if (levels.length < 2) return "";

  const dewLevels = levels.filter(
    (level) => typeof level.dewpoint_c === "number" && Number.isFinite(level.dewpoint_c),
  );
  const allTemps = [
    ...levels.map((level) => level.temperature_c),
    ...dewLevels.map((level) => level.dewpoint_c as number),
  ];
  const minTemp = Math.floor(Math.min(...allTemps) / 2) * 2 - 1;
  const maxTemp = Math.ceil(Math.max(...allTemps) / 2) * 2 + 1;
  const maxHeight = Math.max(1000, Math.ceil(Math.max(...levels.map((level) => level.height_agl_m)) / 500) * 500);
  const width = 320;
  const height = 150;
  const left = 42;
  const right = 12;
  const top = 10;
  const bottom = 24;
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const xFor = (temp: number): number => left + ((temp - minTemp) / (maxTemp - minTemp)) * plotWidth;
  const yFor = (altitude: number): number =>
    top + (1 - Math.min(maxHeight, Math.max(0, altitude)) / maxHeight) * plotHeight;
  const tempPoints = levels
    .map((level) => `${xFor(level.temperature_c).toFixed(1)},${yFor(level.height_agl_m).toFixed(1)}`)
    .join(" ");
  const dewPoints = dewLevels
    .map((level) => `${xFor(level.dewpoint_c as number).toFixed(1)},${yFor(level.height_agl_m).toFixed(1)}`)
    .join(" ");
  const dots = levels
    .map(
      (level) =>
        `<circle cx="${xFor(level.temperature_c).toFixed(1)}" cy="${yFor(level.height_agl_m).toFixed(1)}" r="2.1" fill="#ffb020" />`,
    )
    .join("");
  const yTicks = [0, 0.5, 1].map((fraction) => {
    const altitude = maxHeight * fraction;
    const y = yFor(altitude).toFixed(1);
    return `<line x1="${left}" y1="${y}" x2="${width - right}" y2="${y}" stroke="rgba(255,255,255,.08)" stroke-width="1" /><text x="${left - 6}" y="${(Number(y) + 3).toFixed(1)}" text-anchor="end" font-size="8" fill="#7f93aa" font-family="IBM Plex Mono, monospace">${fmtInt(altitude)} m</text>`;
  });
  const xTicks = [minTemp, (minTemp + maxTemp) / 2, maxTemp].map((value) => {
    const x = xFor(value).toFixed(1);
    return `<text x="${x}" y="${height - 7}" text-anchor="middle" font-size="8" fill="#7f93aa" font-family="IBM Plex Mono, monospace">${fmtInt(Math.round(value))}°C</text>`;
  });
  return `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Perfil vertical da sondagem: temperatura e ponto de orvalho por altitude">${yTicks.join("")}${xTicks.join("")}<polyline points="${tempPoints}" fill="none" stroke="#ffb020" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />${
    dewPoints
      ? `<polyline points="${dewPoints}" fill="none" stroke="#6cc7f5" stroke-width="1.6" stroke-dasharray="4 3" stroke-linejoin="round" stroke-linecap="round" />`
      : ""
  }${dots}</svg>`;
}

function renderAboutSounding(manifest: Manifest): void {
  const sounding = manifest.context.sounding;
  if (!sounding) {
    dom.aboutSounding.hidden = true;
    dom.aboutSounding.innerHTML = "";
    return;
  }
  const gamma =
    typeof sounding.lapse_c_per_km === "number" ? `${fmt1(sounding.lapse_c_per_km)} °C/km` : "n/d";
  const r2 = typeof sounding.lapse_r2 === "number" ? ` · R² ${fmt1(sounding.lapse_r2)}` : "";
  const inversion = sounding.inversion
    ? `Sim · +${fmt1(sounding.inversion_strength_c ?? 0)} °C até ${fmtInt(Math.round(sounding.inversion_depth_m ?? 0))} m`
    : "Não detectada (0–600 m)";
  const mode = manifest.elevation.lapse_mode;
  const modeNote =
    mode === "sounding"
      ? "Modo sounding ativo (experimental): o Γ da sondagem é aplicado aos snapshots entre o lançamento e 12 h depois (se 3–9,5 °C/km); fora dessa janela, usa-se o Γ fixo."
      : mode === "regression"
        ? "Modo regression ativo: o Γ usado vem da regressão entre as estações reais; a sondagem é apenas diagnóstica."
        : `Γ usado no mapa: ${fmt1(manifest.elevation.default_lapse_rate_c_per_km)} °C/km (modo fixed). A sondagem é diagnóstica.`;
  const chart = renderSoundingChart(sounding);
  dom.aboutSounding.hidden = false;
  dom.aboutSounding.innerHTML = `
    <div class="sounding-head">
      <div>
        <span class="kicker">Sondagem TEMP · diagnóstico</span>
        <div class="sounding-title">${escapeHtml(sounding.station_name)} (${escapeHtml(sounding.station)}) · ${formatDayHour(sounding.valid_at)}</div>
      </div>
      <span class="sounding-sub">${escapeHtml(sounding.provider)}<br>${fmt1(sounding.surface_temperature_c)} °C · ${fmtInt(Math.round(sounding.surface_pressure_hpa))} hPa</span>
    </div>
    <div class="sounding-stats">
      <span class="sounding-stat">Γ superfície–850 hPa: <strong>${gamma}</strong>${r2}</span>
      <span class="sounding-stat${sounding.inversion ? " is-warn" : ""}">Inversão: <strong>${inversion}</strong></span>
    </div>
    ${chart ? `<div class="sounding-chart">${chart}</div><div class="sounding-legend"><span><span class="dot" style="background:#ffb020"></span>Temperatura</span><span><span class="dot" style="background:#6cc7f5"></span>Ponto de orvalho</span></div>` : ""}
    <p class="sounding-note">${escapeHtml(modeNote)} Sondagens 00Z/12Z do Galeão; a inversão é avaliada nos primeiros 600 m acima da estação.</p>`;
}

function renderAboutTaf(manifest: Manifest): void {
  const aerodromes = manifest.context.aerodrome_bulletins?.aerodromes ?? {};
  const codes = Object.keys(aerodromes).sort();
  if (codes.length === 0) {
    dom.aboutTaf.hidden = true;
    dom.aboutTaf.innerHTML = "";
    return;
  }
  const items = codes.map((code) => {
    const bulletin = aerodromes[code];
    const taf = bulletin.taf;
    const parts: string[] = [];
    if (taf) {
      if (typeof taf.max_c === "number") {
        parts.push(
          `máx. <strong>${fmt1(taf.max_c)} °C</strong>${taf.max_at ? ` (${formatDayHour(taf.max_at)})` : ""}`,
        );
      }
      if (typeof taf.min_c === "number") {
        parts.push(`mín. ${fmt1(taf.min_c)} °C${taf.min_at ? ` (${formatDayHour(taf.min_at)})` : ""}`);
      }
      if (taf.valid_to) parts.push(`vigente até ${formatDayHour(taf.valid_to)}`);
    }
    const text = parts.length ? parts.join(" · ") : "TAF indisponível";
    const warnings = Array.isArray(bulletin.warnings) && bulletin.warnings.length
      ? ` <span class="taf-warning">Aviso: ${escapeHtml(bulletin.warnings.join(" "))}</span>`
      : "";
    return `<li><strong>${escapeHtml(code)}</strong> ${escapeHtml(bulletin.name)} — ${text}${warnings}</li>`;
  });
  dom.aboutTaf.hidden = false;
  dom.aboutTaf.innerHTML = `<h4>TAF vigente por aeródromo (REDEMET) — previsão, não medição</h4><ul>${items.join("")}</ul>`;
}

function renderAboutLst(manifest: Manifest): void {
  const validation = manifest.context.lst_validation;
  if (!validation) {
    dom.aboutLst.hidden = true;
    dom.aboutLst.innerHTML = "";
    return;
  }
  const bairroCorr = validation.bairro_correlations ?? {};
  const gridCorr = validation.grid_correlations ?? {};
  const tb = validation.top_bottom ?? {};
  const sceneLabel = validation.scene_date_local ?? validation.scene_datetime_utc ?? "—";
  const airLabel = validation.air_snapshot_label
    ? `${validation.air_snapshot_label}${validation.air_snapshot_date ? ` de ${validation.air_snapshot_date}` : ""}`
    : "—";
  const validPct = fmtPct(validation.valid_cell_fraction ?? null);
  const hotCool =
    typeof tb.mean_lst_anomaly_hot_air_c === "number" && typeof tb.mean_lst_anomaly_cool_air_c === "number"
      ? `Bairros mais quentes no ar: LST ${fmtSigned(tb.mean_lst_anomaly_hot_air_c)} °C vs ${fmtSigned(tb.mean_lst_anomaly_cool_air_c)} °C nos mais frios.`
      : "";
  dom.aboutLst.hidden = false;
  dom.aboutLst.innerHTML = `
    <div class="sounding-head">
      <div>
        <span class="kicker">Validação com LST · Landsat 8/9 (USGS / Planetary Computer)</span>
        <div class="sounding-title">Cena de ${escapeHtml(String(sceneLabel))}${validation.overpass_local_time ? ` · passagem ~${escapeHtml(validation.overpass_local_time)} local` : ""} · ar: ${escapeHtml(airLabel)}</div>
      </div>
      <span class="sounding-sub">${validPct} das células válidas<br>nuvens ${validation.cloud_cover !== null && validation.cloud_cover !== undefined ? `${fmt1(validation.cloud_cover)}%` : "—"}</span>
    </div>
    <div class="sounding-stats">
      <span class="sounding-stat">Correlação espacial (Spearman, bairros): <strong>${fmtCorr(bairroCorr.lst_vs_air_spearman)}</strong> · n=${fmtInt(validation.n_bairros ?? 0)}</span>
      <span class="sounding-stat">LST × urbano: <strong>${fmtCorr(gridCorr.lst_vs_urban_spearman)}</strong> · LST × NDVI: <strong>${fmtCorr(gridCorr.lst_vs_ndvi_spearman)}</strong></span>
    </div>
    ${hotCool ? `<p class="sounding-note">${escapeHtml(hotCool)}</p>` : ""}
    <p class="sounding-note">${escapeHtml(validation.note ?? "LST é temperatura de superfície, não do ar a 2 m; a comparação usa a anomalia espacial do ar do snapshot mais próximo ao horário de passagem e é uma corroboração espacial, não uma validação absoluta.")}</p>`;
}

function setupAbout(manifest: Manifest): void {
  dom.aboutGrid.textContent = `${fmtInt(manifest.interpolation.grid_spacing_m)} m`;
  dom.aboutCrs.textContent = manifest.interpolation.crs;
  const defaultLapse = fmt1(manifest.elevation.default_lapse_rate_c_per_km);
  const lapseMode = manifest.elevation.lapse_mode;
  const modeNote =
    lapseMode === "sounding"
      ? "Modo sounding (experimental): snapshots entre o lançamento da sondagem e 12 h depois usam o Γ da sondagem (se 3–9,5 °C/km); fora dessa janela, Γ fixo."
      : lapseMode === "regression"
        ? "Modo regression: usa o Γ empírico das estações reais (n ≥ 6, 3–9,5 °C/km); caso contrário, Γ fixo. A sondagem é diagnóstica."
        : "Modo fixed: Γ fixo; a regressão empírica entre estações e a sondagem do Galeão são apenas diagnósticos.";
  dom.aboutLapseDetail.textContent =
    manifest.elevation.enabled
      ? `Correção altimétrica: Γ padrão = ${defaultLapse} °C/km (modo ${lapseMode}). ` +
        `As estações são reduzidas ao nível do mar (S = T + Γ·z), o IDW interpola os resíduos e a grade recebe −Γ·z(x). ` +
        `DEM: ${manifest.elevation.source}, reamostrado de ${fmtInt(manifest.elevation.reference_spacing_m)} m. ${modeNote}`
      : "Correção altimétrica desativada nesta geração (Γ = 0).";
  dom.aboutAnomalyDetail.textContent =
    "Modo Anomalia: A(x) = T(x) − T̄área, onde T̄área é a média da superfície interpolada ponderada pela área " +
    "das células dentro do município. Faixas de 1 °C, de < −3 °C a ≥ +3 °C, com paleta divergente.";
  dom.aboutMethodDetail.textContent =
    `Parâmetros desta geração: ${manifest.interpolation.name}, expoente p = ${manifest.interpolation.power}, ` +
    `grade de ${fmtInt(manifest.interpolation.grid_spacing_m)} m e recorte pelo limite municipal. ` +
    `Validação: ${manifest.interpolation.validation}. ${manifest.disclaimer}`;
  const landcover = manifest.landcover;
  if (landcover?.available) {
    const stats = landcover.stats ?? {};
    const ndvi = landcover.ndvi ?? {};
    const window = Array.isArray(ndvi.window) ? ndvi.window.join(" a ") : "—";
    const agreement = landcover.worldcover_2021?.agreement ?? {};
    dom.aboutLandcoverDetail.textContent =
      `Cobertura da terra: ${landcover.source ?? "—"}. Médias no município: ${fmtPct(stats.inside_urban_fraction_mean)} urbano, ` +
      `${fmtPct(stats.inside_tree_fraction_mean)} arbóreo, NDVI ${fmt1(stats.inside_ndvi_mean ?? 0)}. ` +
      `NDVI: ${fmtInt(ndvi.scenes_used ?? 0)} cenas Sentinel-2 L2A (${window}). ` +
      `Conferência independente com ESA WorldCover 2021: r urbano ${fmtCorr(agreement.urban_vs_worldcover_built_r)}, ` +
      `r arbóreo ${fmtCorr(agreement.tree_vs_worldcover_tree_r)}. ` +
      `MapBiomas C10: ${landcover.mapbiomas?.status ?? "n/d"} (não usado).`;
  } else {
    dom.aboutLandcoverDetail.textContent =
      "Cobertura da terra não disponível nesta geração (rode `uv run ilhas cobertura`); o diagnóstico por bairro e as camadas temáticas ficam desativados.";
  }
  const covariate = manifest.covariate;
  const covariateMode = covariate?.mode ?? "off";
  if (covariateMode === "off") {
    dom.aboutCovariateDetail.textContent =
      "Covariável na interpolação: desligada (padrão). O modelo é IDW dos resíduos após a correção altimétrica; cobertura da terra e NDVI entram apenas no diagnóstico e nas camadas temáticas.";
  } else {
    const labels: Record<string, string> = { urban: "cobertura urbana", ndvi: "NDVI", both: "cobertura urbana + NDVI" };
    dom.aboutCovariateDetail.textContent =
      `Covariável experimental ativa no modo "${covariateMode}" (${labels[covariateMode] ?? covariateMode}): ` +
      `T(x) = α − Γ·z(x) + Σ β·f(x) + IDW(resíduos). Aplicada em ${fmtInt(covariate?.active_snapshots ?? 0)} de ` +
      `${fmtInt(covariate?.total_snapshots ?? manifest.snapshots.length)} snapshots; nos demais, fallback para o modelo apenas com altitude. ` +
      "O ajuste usa somente estações reais (nunca sensores demo), em buffer de 500 m, com ridge; o LOO é reajustado a cada dobra.";
  }
  renderAboutSounding(manifest);
  renderAboutLst(manifest);
  renderAboutTaf(manifest);
  dom.generatedAt.textContent = formatDateTime(manifest.generated_at);

  const statusById = new Map<string, SourceStatus>();
  for (const status of manifest.build.sources_status) {
    if (status.id) statusById.set(status.id, status);
  }

  dom.sourcesList.innerHTML = manifest.sources
    .map((source) => {
      let statusText = sourceStatusLabel(statusById.get(source.id));
      let errors: string[] = statusById.get(source.id)?.errors ?? [];
      if (source.id === "srtm") {
        statusText = manifest.elevation.enabled
          ? `lapse Γ ${defaultLapse} °C/km (${manifest.elevation.lapse_mode}) · DEM ${fmtInt(manifest.elevation.reference_spacing_m)} m`
          : "correção altimétrica desativada";
        errors = [];
      }
      const errorText = errors.length > 0 ? ` · ${errors.slice(0, 2).join("; ")}` : "";
      const meta = [source.license, statusText ? statusText + errorText : ""].filter(Boolean).join(" · ");
      return `<li>
        <a href="${escapeHtml(source.url)}" target="_blank" rel="noreferrer">${escapeHtml(source.name)} ↗</a>
        ${source.note ? `<p>${escapeHtml(source.note)}</p>` : ""}
        ${meta ? `<span class="source-meta">${escapeHtml(meta)}</span>` : ""}
      </li>`;
    })
    .join("");
}

function buildLegend(bands: Band[]): void {
  if (!state) return;
  dom.legend.innerHTML = "";
  state.legendTiles.clear();
  for (const band of bands) {
    const tile = document.createElement("div");
    tile.className = "legend-item";
    tile.setAttribute("role", "listitem");
    tile.dataset.band = String(band.index);
    tile.innerHTML = `<span class="legend-swatch" style="background:${escapeHtml(band.color)}"></span><span>${escapeHtml(compactBandLabel(band))}</span>`;
    dom.legend.appendChild(tile);
    state.legendTiles.set(band.index, tile);
  }
  state.legendMode = state.mode;
}

function buildOverlayLegend(overlay: Exclude<ThematicOverlay, "none">, manifest: Manifest): void {
  if (!state) return;
  const scale = overlayScale(overlay, manifest);
  dom.legend.innerHTML = "";
  state.legendTiles.clear();
  scale.labels.forEach((label, index) => {
    const tile = document.createElement("div");
    tile.className = "legend-item is-active";
    tile.setAttribute("role", "listitem");
    tile.dataset.band = String(index);
    tile.innerHTML = `<span class="legend-swatch" style="background:${escapeHtml(scale.colors[index])}"></span><span>${escapeHtml(label)}</span>`;
    dom.legend.appendChild(tile);
    state?.legendTiles.set(index, tile);
  });
  state.legendMode = `overlay:${overlay}`;
}

function populateTimeMeta(manifest: Manifest, snapshots: Snapshot[]): void {
  dom.slider.min = "0";
  dom.slider.max = String(Math.max(0, snapshots.length - 1));
  dom.timeStart.textContent = snapshots[0]?.label_time ?? "—";
  dom.timeEnd.textContent = snapshots[snapshots.length - 1]?.label_time ?? "—";
  const count = snapshots.length;
  dom.timeCount.textContent = `${count} ${count === 1 ? "horário" : "horários"}`;
  const interpolation = manifest.elevation.enabled
    ? `IDW + lapse ${fmt1(manifest.elevation.default_lapse_rate_c_per_km)} °C/km`
    : "IDW";
  dom.methodLine.textContent = `${interpolation} · grade ${fmtInt(manifest.interpolation.grid_spacing_m)} m · ${manifest.interpolation.crs}`;
}

function updateLegendForSnapshot(snapshot: Snapshot, bands: Band[], mode: MapMode): void {
  if (!state) return;
  const areaMap = areaMapFor(snapshot, mode);
  for (const band of bands) {
    const tile = state.legendTiles.get(band.index);
    if (!tile) continue;
    const area = areaMap[String(band.index)];
    const active = typeof area === "number" && area > 0;
    tile.classList.toggle("is-active", active);
    tile.classList.toggle("is-muted", !active);
    tile.title = active
      ? `${band.label} · ${fmtInt(area)} km² no município`
      : `${band.label} · faixa não presente neste horário`;
  }
  updateLegendSelection();
}

function updateAboutWarnings(snapshot: Snapshot, manifest: Manifest): void {
  const warnings = [...new Set([...snapshot.warnings, ...manifest.build.warnings])];
  if (warnings.length === 0) {
    dom.warningsSection.hidden = true;
    dom.buildWarnings.innerHTML = "";
    return;
  }
  dom.warningsSection.hidden = false;
  dom.buildWarnings.innerHTML = warnings.map((warning) => `<li>${escapeHtml(warning)}</li>`).join("");
}

function updateTransport(): void {
  if (!state) return;
  const count = state.snapshots.length;
  dom.prevBtn.disabled = state.index <= 0;
  dom.nextBtn.disabled = state.index >= count - 1;
  dom.playBtn.disabled = count < 2;
  dom.playBtn.classList.toggle("is-playing", state.playing);
  dom.playBtn.setAttribute("aria-label", state.playing ? "Pausar sequência de horários" : "Reproduzir sequência de horários");
  dom.playBtn.title = state.playing ? "Pausar sequência" : "Reproduzir sequência";
}

function updateUi(snapshot: Snapshot, diagnostics: BairrosDiagnostics | null = null): void {
  if (!state) return;
  const { manifest, snapshots, index, mode } = state;
  const isLatest = index === snapshots.length - 1;
  const bands = bandsFor(manifest, mode);
  const anomalyMode = mode === "anomaly";

  dom.refTime.textContent = snapshot.label_time;
  dom.refDate.textContent = formatDateLong(snapshot.reference_time);

  const freshness = freshnessFor(snapshot, isLatest);
  dom.freshnessChip.className = `chip chip--${freshness.tone}`;
  dom.freshnessLabel.textContent = freshness.label;

  dom.slider.value = String(index);
  const progress = snapshots.length > 1 ? (index / (snapshots.length - 1)) * 100 : 100;
  dom.slider.style.setProperty("--slider-progress", `${progress}%`);
  dom.timeCount.textContent = `${index + 1} de ${snapshots.length} horários`;

  const demoCount = snapshot.demo_station_count;
  const cityReal = snapshot.city_real_station_count;
  const borderCount = snapshot.border_station_count;
  const cityTotal = snapshot.city_total_station_count;
  if (demoCount > 0) {
    dom.demoBanner.hidden = false;
    dom.demoTitle.textContent = "Modo demonstração ativo";
    dom.demoText.textContent =
      `${demoCount} dos ${cityTotal} pontos no município são sensores sintéticos; ` +
      `${cityReal} ${cityReal === 1 ? "ponto é observação real" : "pontos são observações reais"}.` +
      (borderCount > 0 ? ` +${borderCount} estação(ões) de borda apoiam o IDW.` : "");
  } else {
    dom.demoBanner.hidden = true;
  }

  dom.statStations.textContent = fmtInt(cityTotal);
  dom.statStationsSub.textContent =
    demoCount > 0
      ? `${fmtInt(cityReal)} reais · ${fmtInt(demoCount)} demo`
      : `${fmtInt(cityReal)} estações reais`;
  dom.statStations.parentElement?.setAttribute(
    "title",
    borderCount > 0
      ? `${cityReal} reais no município + ${demoCount} demo; ${borderCount} estação(ões) de borda também entram no IDW.`
      : `${cityReal} pontos reais no município e ${demoCount} sensores de demonstração.`,
  );

  if (anomalyMode) {
    dom.statSecondLabel.textContent = "Média da cidade";
    dom.statAmplitude.textContent = `${fmt1(snapshot.city_mean_c)} °C`;
    dom.statAmplitudeSub.textContent = "média ponderada pela área do município";
    dom.secondStatCard.title = "T̄área: média da superfície interpolada sobre as células de igual área dentro do limite municipal.";
    dom.statThirdLabel.textContent = "Anomalia dominante";
    dom.legendHeading.textContent = "Anomalia térmica";
    dom.legendUnit.textContent = "°C · desvio da média da cidade";
    dom.legend.setAttribute("aria-label", "Legenda de anomalia térmica");
  } else {
    dom.statSecondLabel.textContent = "Amplitude observada";
    dom.statAmplitude.textContent = `${fmt1(snapshot.station_max_c - snapshot.station_min_c)} °C`;
    dom.statAmplitudeSub.textContent = `${fmt1(snapshot.station_min_c)} a ${fmt1(snapshot.station_max_c)} °C nas estações`;
    dom.secondStatCard.title = "Diferença entre a maior e a menor temperatura observada nas estações do município.";
    dom.statThirdLabel.textContent = "Faixa dominante";
    dom.legendHeading.textContent = "Faixas térmicas";
    dom.legendUnit.textContent = "°C · temperatura do ar";
    dom.legend.setAttribute("aria-label", "Legenda de faixas térmicas");
  }

  const dominant = dominantBand(areaMapFor(snapshot, mode), bands);
  if (dominant) {
    dom.statBandDot.style.background = dominant.band.color;
    dom.statBand.textContent = `${compactBandLabel(dominant.band)} °C`;
    dom.statBandSub.textContent = `${fmtInt(dominant.percent)}% do município`;
    dom.statBandSub.title = `${fmt1(dominant.percent)}% da área municipal está nesta faixa`;
  } else {
    dom.statBandDot.style.background = "#94a3b8";
    dom.statBand.textContent = "—";
    dom.statBandSub.textContent = "sem faixa calculada";
  }

  dom.statCoverage.textContent = `${fmt1(snapshot.max_distance_km)} km`;
  dom.statCoverageSub.textContent = "até a estação mais próxima";
  const lowCoverage = snapshot.max_distance_km > 6;
  dom.coverageCard.classList.toggle("is-warn", lowCoverage);
  dom.coverageCard.title = lowCoverage
    ? `Há áreas do município a até ${fmt1(snapshot.max_distance_km)} km de uma estação (média de ${fmt1(snapshot.mean_distance_km)} km). A confiança é menor nessas regiões.`
    : `Distância média de ${fmt1(snapshot.mean_distance_km)} km até a estação mais próxima.`;

  const gammaUsed = snapshot.lapse_rate_c_per_km;
  const lapseText = gammaUsed > 0 ? `IDW + lapse ${fmt1(gammaUsed)} °C/km` : "IDW puro";
  const covariate = snapshot.covariate;
  const covariateText =
    covariate?.active && covariate.terms.length
      ? ` + covariável (${covariate.terms.map((term) => term.label).join(", ")})`
      : "";
  dom.methodLine.textContent = `${lapseText}${covariateText} · grade ${fmtInt(manifest.interpolation.grid_spacing_m)} m · ${manifest.interpolation.crs}`;

  const showModel =
    !anomalyMode && snapshot.model_reference_c !== null && snapshot.model_reference_c !== undefined;
  const peak = anomalyMode ? null : peakTafForecast(manifest);
  const showTaf = peak !== null;
  if (showModel) {
    const fullLocation = manifest.context.open_meteo?.location ?? "Centro";
    const location = fullLocation.startsWith("Centro") ? "Centro" : fullLocation;
    const hour = formatHour(snapshot.model_reference_hour ?? snapshot.reference_time);
    dom.modelRefName.textContent = `${location} · ${hour}`;
    dom.modelRefValue.textContent = `${fmt1(snapshot.model_reference_c as number)} °C`;
  }
  dom.modelRef.hidden = !showModel;
  if (peak) {
    dom.tafRefDetail.textContent = `${peak.icao}${peak.maxAt ? ` · ${formatHour(peak.maxAt)}` : ""}`;
    dom.tafRefValue.textContent = `${fmt1(peak.maxC)} °C`;
  }
  dom.tafRef.hidden = !showTaf;
  const contextCount = Number(showModel) + Number(showTaf);
  dom.contextCard.hidden = contextCount === 0;
  dom.contextCard.classList.toggle("is-single", contextCount === 1);

  const overlayAvailable = manifest.landcover?.available !== false;
  const overlayOn =
    overlayAvailable && diagnostics !== null && state.overlay !== "none";
  dom.overlayControl.hidden = !overlayAvailable;
  dom.overlaySelect.value = overlayAvailable ? state.overlay : "none";
  if (overlayOn) {
    const overlay = state.overlay as Exclude<ThematicOverlay, "none">;
    const scale = overlayScale(overlay, manifest);
    dom.legendHeading.textContent = scale.title;
    dom.legendUnit.textContent = scale.unit;
    dom.legend.setAttribute("aria-label", `Legenda de ${scale.title}`);
    if (state.legendMode !== `overlay:${overlay}`) buildOverlayLegend(overlay, manifest);
  } else {
    if (state.legendMode !== mode || state.legendTiles.size !== bands.length) {
      buildLegend(bands);
    }
    updateLegendForSnapshot(snapshot, bands, mode);
  }

  const showDiagnostics = Boolean(overlayAvailable && diagnostics);
  dom.diagnosticsCard.hidden = !showDiagnostics;
  if (diagnostics && showDiagnostics) {
    const correlations = diagnostics.correlations;
    dom.diagMini.innerHTML = `
      <span class="diag-chip"><span>r urbano</span><strong>${fmtCorr(correlations.pearson.urban)}</strong></span>
      <span class="diag-chip"><span>r arbóreo</span><strong>${fmtCorr(correlations.pearson.tree)}</strong></span>
      <span class="diag-chip"><span>r NDVI</span><strong>${fmtCorr(correlations.pearson.ndvi)}</strong></span>`;
  }
  if (dom.diagnosticsDialog.open) renderDiagnosticsDialog();
  updateAboutWarnings(snapshot, manifest);
  updateTransport();
}

function sortedBairros(diagnostics: BairrosDiagnostics): BairroStats[] {
  if (!state) return [...diagnostics.bairros];
  const { key, dir } = state.diagSort;
  const night = state.manifest.context.diagnostics?.night_cooling?.by_bairro ?? {};
  const valueFor = (bairro: BairroStats): number | string => {
    if (key === "name") return bairro.name;
    if (key === "night") {
      const value = night[bairro.name]?.anomaly_drop_c;
      return value === null || value === undefined ? Number.NEGATIVE_INFINITY : value;
    }
    const value = bairro[key as keyof BairroStats];
    return typeof value === "number" && Number.isFinite(value) ? value : Number.NEGATIVE_INFINITY;
  };
  return [...diagnostics.bairros].sort((a, b) => {
    const va = valueFor(a);
    const vb = valueFor(b);
    if (typeof va === "string" || typeof vb === "string") {
      return String(va).localeCompare(String(vb), "pt-BR") * dir;
    }
    return (va - vb) * dir;
  });
}

function renderDiagnosticsDialog(): void {
  if (!state) return;
  const diagnostics = state.diagnostics;
  const snapshot = state.snapshots[state.index];
  const manifest = state.manifest;
  if (!diagnostics || !snapshot) {
    dom.diagSubtitle.textContent = "Sem diagnóstico para este horário.";
    dom.diagSummary.innerHTML = "";
    dom.diagStrata.innerHTML = "";
    dom.diagTableBody.innerHTML = "";
    dom.diagNight.textContent = "";
    return;
  }
  const correlations = diagnostics.correlations;
  const partial = correlations.partial_controlling_elevation;
  dom.diagSubtitle.textContent =
    `${snapshot.label_date} ${snapshot.label_time} · anomalia em relação à média da cidade (${fmt1(diagnostics.city_mean_c)} °C) · ` +
    `${fmtInt(correlations.n_bairros)} bairros com área ≥ ${fmt1(correlations.min_area_km2)} km²`;
  const cards: Array<[string, string, string, string]> = [
    ["r urbano × anomalia", fmtCorr(correlations.pearson.urban), `parcial (altitude): ${fmtCorr(partial.urban)}`, "Coeficiente de Pearson entre a fração urbana e a anomalia média dos bairros."],
    ["r arbóreo × anomalia", fmtCorr(correlations.pearson.tree), `parcial (altitude): ${fmtCorr(partial.tree)}`, "Cobertura arbórea/arbustiva do Uso do Solo 2019."],
    ["r NDVI × anomalia", fmtCorr(correlations.pearson.ndvi), `parcial (altitude): ${fmtCorr(partial.ndvi)}`, "NDVI mediano Sentinel-2 L2A (12 meses, 20 m)."],
    ["r altitude × anomalia", fmtCorr(correlations.pearson.elevation), "correlação bruta", "Altitude média dos bairros; a correção altimétrica já atua antes do IDW."],
  ];
  dom.diagSummary.innerHTML = cards
    .map(
      ([label, value, sub, title]) => `
        <article class="diag-stat" title="${escapeHtml(title)}">
          <span class="kicker">${escapeHtml(label)}</span>
          <strong>${escapeHtml(value)}</strong>
          <span class="diag-stat-sub">${escapeHtml(sub)}</span>
        </article>`,
    )
    .join("");

  const strataOrder = ["high_urban", "low_urban", "high_tree", "low_tree"];
  const strata = strataOrder
    .map((key) => [key, diagnostics.strata[key]] as const)
    .filter(([, entry]) => entry);
  dom.diagStrata.innerHTML = strata
    .map(
      ([key, entry]) => `
        <div class="diag-strata-row">
          <span class="diag-strata-label">${key.startsWith("high") ? "▲" : "▼"} ${escapeHtml(entry.label)}</span>
          <span>${escapeHtml(entry.mean_anomaly_c === null ? "—" : `${fmtSigned(entry.mean_anomaly_c)} °C`)}</span>
          <span class="diag-strata-sub">${fmtInt(Math.round(entry.area_km2))} km² · ${entry.mean_temp_c === null ? "—" : `${fmt1(entry.mean_temp_c)} °C`}</span>
        </div>`,
    )
    .join("");
  const night = manifest.context.diagnostics?.night_cooling;
  dom.diagNight.textContent = night?.available
    ? `Resfriamento relativo (${night.date}): tarde ${night.afternoon_hours?.join(", ")} × noite ${night.night_hours?.join(", ")}. ` +
      "Coluna Tarde−noite = anomalia média da tarde − anomalia média da noite; positivo indica que o bairro perde mais anomalia à noite."
    : `Resfriamento relativo: ${night?.reason ?? "ainda não há snapshots da tarde e da noite no mesmo dia."}`;

  const rows = sortedBairros(diagnostics);
  const nightByBairro = night?.by_bairro ?? {};
  const pctCell = (value: number | null | undefined): string =>
    typeof value === "number" && Number.isFinite(value) ? `${fmtInt(Math.round(value * 100))}%` : "—";
  dom.diagTableBody.innerHTML = rows
    .map((bairro) => {
      const drop = nightByBairro[bairro.name]?.anomaly_drop_c;
      const region = bairro.region ? `<span class="diag-region">${escapeHtml(bairro.region)}</span>` : "";
      return `<tr>
        <td><strong>${escapeHtml(bairro.name)}</strong>${region}</td>
        <td class="num">${bairro.mean_anomaly_c === null ? "—" : `${fmtSigned(bairro.mean_anomaly_c)} °C`}</td>
        <td class="num">${bairro.mean_temp_c === null ? "—" : `${fmt1(bairro.mean_temp_c)} °C`}</td>
        <td class="num">${pctCell(bairro.urban_fraction)}</td>
        <td class="num">${pctCell(bairro.tree_fraction)}</td>
        <td class="num">${typeof bairro.ndvi_mean === "number" ? fmt1(bairro.ndvi_mean) : "—"}</td>
        <td class="num">${bairro.mean_elevation_m === null ? "—" : `${fmtInt(Math.round(bairro.mean_elevation_m))} m`}</td>
        <td class="num">${typeof drop === "number" ? `${fmtSigned(drop)} °C` : "—"}</td>
      </tr>`;
    })
    .join("");
  dom.diagNote.textContent =
    `${correlations.note} Cobertura: Uso do Solo 2019 (data.rio/IPP); NDVI: Sentinel-2 L2A (12 meses, 20 m). ` +
    "A coluna Tarde−noite só aparece quando o dia tem snapshots entre 15–17 h e 20–23 h.";
  const sortedHeader = dom.diagTable.querySelectorAll<HTMLTableCellElement>("th[data-sort]");
  sortedHeader.forEach((th) => {
    const active = th.dataset.sort === state?.diagSort.key;
    th.classList.toggle("is-sorted", active);
    th.dataset.dir = active && state?.diagSort.dir === 1 ? "asc" : "desc";
    th.setAttribute("aria-sort", active ? (state?.diagSort.dir === 1 ? "ascending" : "descending") : "none");
  });
}

function stopPlayback(): void {
  if (!state) return;
  state.playing = false;
  if (state.playTimer !== null) {
    window.clearTimeout(state.playTimer);
    state.playTimer = null;
  }
  updateTransport();
}

function clearSliderTimer(): void {
  if (!state) return;
  if (state.sliderTimer !== null) {
    window.clearTimeout(state.sliderTimer);
    state.sliderTimer = null;
  }
}

function cacheKey(snapshot: Snapshot, mode: MapMode): string {
  if (!state) return `${mode}:${snapshot.id}`;
  return `${state.manifest.generated_at}:${mode}:${snapshot.id}`;
}

async function loadSnapshotData(snapshot: Snapshot, mode: MapMode): Promise<SnapshotData> {
  if (!state) throw new Error("Estado da aplicação indisponível.");
  const key = cacheKey(snapshot, mode);
  const cached = state.dataCache.get(key);
  if (cached) {
    state.dataCache.delete(key);
    state.dataCache.set(key, cached);
    return cached;
  }
  const data = await getSnapshotData(snapshot, mode);
  state.dataCache.set(key, data);
  while (state.dataCache.size > 80) {
    const oldest = state.dataCache.keys().next().value;
    if (oldest === undefined) break;
    state.dataCache.delete(oldest);
  }
  return data;
}

async function selectSnapshot(
  targetIndex: number,
  options: { initial?: boolean; force?: boolean } = {},
): Promise<boolean> {
  if (!state) return false;
  const index = Math.min(Math.max(targetIndex, 0), state.snapshots.length - 1);
  if (!options.initial && !options.force && index === state.index && !state.loading) {
    updateTransport();
    return true;
  }
  const snapshot = state.snapshots[index];
  const mode = state.mode;
  const seq = ++state.requestSeq;
  setLoading(true);
  try {
    const data = await loadSnapshotData(snapshot, mode);
    if (seq !== state.requestSeq) return false;
    state.index = index;
    state.diagnostics = data.diagnostics;
    state.map.applySnapshot(
      data.surface,
      data.stations,
      mode,
      state.manifest.bands,
      state.manifest.anomaly.bands,
      snapshot.city_mean_c,
    );
    state.map.setOverlay(state.overlay, data.diagnostics);
    updateUi(snapshot, data.diagnostics);
    return true;
  } catch (error) {
    if (seq !== state.requestSeq) return false;
    if (options.initial) throw error;
    dom.slider.value = String(state.index);
    showToast(`Não foi possível carregar ${snapshot.label_time}: ${readableError(error)}`);
    return false;
  } finally {
    if (seq === state.requestSeq) {
      setLoading(false);
      dom.slider.value = String(state.index);
    }
  }
}

async function setMode(nextMode: MapMode): Promise<void> {
  if (!state || nextMode === state.mode) return;
  stopPlayback();
  clearSliderTimer();
  const previous = state.mode;
  state.mode = nextMode;
  syncModeButtons();
  const ok = await selectSnapshot(state.index, { force: true });
  if (!ok && state && state.mode === nextMode) {
    state.mode = previous;
    syncModeButtons();
  }
}

function stepSnapshot(delta: number): void {
  if (!state) return;
  stopPlayback();
  clearSliderTimer();
  const target = state.index + delta;
  if (target < 0 || target >= state.snapshots.length) return;
  void selectSnapshot(target);
}

async function playbackStep(): Promise<void> {
  if (!state?.playing) return;
  const next = state.index >= state.snapshots.length - 1 ? 0 : state.index + 1;
  await selectSnapshot(next);
  if (!state?.playing) return;
  state.playTimer = window.setTimeout(() => {
    void playbackStep();
  }, 1500);
}

function togglePlayback(): void {
  if (!state || state.snapshots.length < 2) return;
  if (state.playing) {
    stopPlayback();
    return;
  }
  state.playing = true;
  updateTransport();
  void playbackStep();
}

function openAbout(): void {
  if (dom.dialog.open) return;
  if (typeof dom.dialog.showModal === "function") dom.dialog.showModal();
  else dom.dialog.setAttribute("open", "");
}

function closeAbout(): void {
  if (dom.dialog.open) dom.dialog.close();
  else dom.dialog.removeAttribute("open");
}

function openDiagnostics(): void {
  if (!state) return;
  renderDiagnosticsDialog();
  if (typeof dom.diagnosticsDialog.showModal === "function") dom.diagnosticsDialog.showModal();
  else dom.diagnosticsDialog.setAttribute("open", "");
}

function closeDiagnostics(): void {
  if (dom.diagnosticsDialog.open) dom.diagnosticsDialog.close();
  else dom.diagnosticsDialog.removeAttribute("open");
}

function bindUi(): void {
  dom.prevBtn.addEventListener("click", () => stepSnapshot(-1));
  dom.nextBtn.addEventListener("click", () => stepSnapshot(1));
  dom.playBtn.addEventListener("click", togglePlayback);
  dom.modeAbsolute.addEventListener("click", () => void setMode("absolute"));
  dom.modeAnomaly.addEventListener("click", () => void setMode("anomaly"));

  dom.slider.addEventListener("input", () => {
    if (!state) return;
    stopPlayback();
    const target = Number(dom.slider.value);
    const preview = state.snapshots[target];
    if (preview) {
      dom.refTime.textContent = preview.label_time;
      dom.refDate.textContent = formatDateLong(preview.reference_time);
      const progress = state.snapshots.length > 1 ? (target / (state.snapshots.length - 1)) * 100 : 100;
      dom.slider.style.setProperty("--slider-progress", `${progress}%`);
    }
    clearSliderTimer();
    if (!state) return;
    state.sliderTimer = window.setTimeout(() => {
      if (!state) return;
      state.sliderTimer = null;
      void selectSnapshot(Number(dom.slider.value));
    }, 110);
  });
  dom.slider.addEventListener("change", () => {
    if (!state) return;
    clearSliderTimer();
    void selectSnapshot(Number(dom.slider.value));
  });

  dom.toggleStations.addEventListener("change", () => {
    state?.map.setStationsVisible(dom.toggleStations.checked);
  });
  dom.toggleBairros.addEventListener("change", () => {
    state?.map.setBairrosVisible(dom.toggleBairros.checked);
  });
  dom.overlaySelect.addEventListener("change", () => {
    if (!state) return;
    const value = dom.overlaySelect.value as ThematicOverlay;
    state.overlay = value;
    state.map.setOverlay(state.overlay, state.diagnostics);
    updateUi(state.snapshots[state.index], state.diagnostics);
  });
  dom.openDiagnostics.addEventListener("click", openDiagnostics);
  dom.closeDiagnostics.addEventListener("click", closeDiagnostics);
  dom.closeDiagnosticsFooter.addEventListener("click", closeDiagnostics);
  dom.diagnosticsDialog.addEventListener("click", (event) => {
    if (event.target === dom.diagnosticsDialog) closeDiagnostics();
  });
  dom.diagTable.querySelectorAll<HTMLTableCellElement>("th[data-sort]").forEach((th) => {
    th.addEventListener("click", () => {
      if (!state) return;
      const key = th.dataset.sort ?? "mean_anomaly_c";
      if (state.diagSort.key === key) {
        state.diagSort.dir = state.diagSort.dir === 1 ? -1 : 1;
      } else {
        state.diagSort = { key, dir: key === "name" ? 1 : -1 };
      }
      renderDiagnosticsDialog();
    });
  });

  document.querySelectorAll<HTMLElement>("[data-open-about]").forEach((button) => {
    button.addEventListener("click", openAbout);
  });
  dom.closeAbout.addEventListener("click", closeAbout);
  dom.closeAboutFooter.addEventListener("click", closeAbout);
  dom.dialog.addEventListener("click", (event) => {
    if (event.target === dom.dialog) closeAbout();
  });
  dom.fatalRetry.addEventListener("click", () => window.location.reload());

  document.addEventListener("keydown", (event) => {
    if (!state || dom.dialog.open || dom.diagnosticsDialog.open) return;
    const target = event.target as HTMLElement | null;
    if (target?.closest("input, button, a, textarea, select, [contenteditable='true']")) return;
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      stepSnapshot(-1);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      stepSnapshot(1);
    } else if (event.key === " ") {
      event.preventDefault();
      togglePlayback();
    }
  });
}

async function refreshManifestIfChanged(): Promise<void> {
  if (
    !state ||
    manifestCheckBusy ||
    state.loading ||
    state.playing ||
    dom.dialog.open ||
    dom.diagnosticsDialog.open
  )
    return;
  manifestCheckBusy = true;
  try {
    const fresh = await getManifest();
    if (!state || fresh.generated_at === state.manifest.generated_at) return;
    if (state.loading || state.playing || dom.dialog.open || dom.diagnosticsDialog.open) return;
    const wasLatest = state.index === state.snapshots.length - 1;
    const currentId = state.snapshots[state.index]?.id;
    let targetIndex = wasLatest ? fresh.snapshots.length - 1 : fresh.snapshots.findIndex((item) => item.id === currentId);
    if (targetIndex < 0) targetIndex = Math.min(state.index, fresh.snapshots.length - 1);
    const targetSnapshot = fresh.snapshots[targetIndex];
    const mode = state.mode;
    const data = await getSnapshotData(targetSnapshot, mode);
    if (!state || state.loading || state.playing || dom.dialog.open || dom.diagnosticsDialog.open) return;
    state.manifest = fresh;
    state.snapshots = fresh.snapshots;
    state.dataCache.clear();
    state.dataCache.set(cacheKey(targetSnapshot, mode), data);
    state.legendMode = null;
    state.index = targetIndex;
    state.diagnostics = data.diagnostics;
    if (fresh.landcover?.available === false) state.overlay = "none";
    setupAbout(fresh);
    populateTimeMeta(fresh, fresh.snapshots);
    state.map.applySnapshot(
      data.surface,
      data.stations,
      mode,
      fresh.bands,
      fresh.anomaly.bands,
      targetSnapshot.city_mean_c,
    );
    state.map.setOverlay(state.overlay, data.diagnostics);
    updateUi(targetSnapshot, data.diagnostics);
    showToast(wasLatest ? "Novos dados disponíveis: mapa atualizado." : "Novo manifesto disponível; seu horário foi mantido.");
  } catch (error) {
    console.warn("Não foi possível verificar um novo manifesto:", error);
  } finally {
    manifestCheckBusy = false;
  }
}

function startManifestPolling(): void {
  window.setInterval(() => {
    void refreshManifestIfChanged();
  }, 5 * 60 * 1000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") void refreshManifestIfChanged();
  });
}

function manifestFatalMessage(error: unknown): { title: string; message: string; detail?: string } {
  if (error instanceof ApiError) {
    if (error.status === 503) {
      return {
        title: "O mapa ainda não foi gerado",
        message: error.message,
        detail: "uv run ilhas dem\nuv run ilhas build\nuv run ilhas serve",
      };
    }
    if (error.status === 0) {
      return {
        title: "Servidor indisponível",
        message: "Não foi possível falar com a API. Verifique se `uv run ilhas serve` está em execução e tente novamente.",
        detail: `npm run dev   # frontend em http://localhost:5173\nuv run ilhas serve   # tudo em http://127.0.0.1:8765`,
      };
    }
  }
  return {
    title: "Não foi possível carregar o mapa",
    message: readableError(error),
  };
}

async function boot(): Promise<void> {
  bindUi();
  try {
    dom.loaderText.textContent = "Carregando dados do mapa…";
    const manifest = await getManifest();
    if ((manifest.schema_version ?? 1) < 2) {
      throw new Error("Manifesto antigo (schema 1). Rode `uv run ilhas build` para gerar o schema 2 com relevo e anomalia.");
    }
    if (!Array.isArray(manifest.snapshots) || manifest.snapshots.length === 0) {
      throw new Error("O manifesto não contém snapshots. Rode `uv run ilhas build` novamente.");
    }
    if (manifest.bands.length === 0 || manifest.anomaly.bands.length === 0) {
      throw new Error("O manifesto não contém faixas térmicas.");
    }
    let latestIndex = manifest.snapshots.findIndex((snapshot) => snapshot.id === manifest.latest_snapshot_id);
    if (latestIndex < 0) latestIndex = manifest.snapshots.length - 1;

    dom.loaderText.textContent = "Preparando o mapa…";
    const map = await createMapController(el<HTMLDivElement>("map"), dom.panel, manifest, {
      onBandSelect: handleBandSelect,
    });

    state = {
      manifest,
      snapshots: manifest.snapshots,
      index: latestIndex,
      mode: "absolute",
      legendMode: null,
      overlay: "none",
      diagnostics: null,
      diagSort: { key: "mean_anomaly_c", dir: -1 },
      map,
      legendTiles: new Map(),
      selectedBand: null,
      requestSeq: 0,
      loading: false,
      playing: false,
      playTimer: null,
      sliderTimer: null,
      toastTimer: null,
      dataCache: new Map(),
    };

    setupAbout(manifest);
    populateTimeMeta(manifest, manifest.snapshots);
    syncModeButtons();

    await selectSnapshot(latestIndex, { initial: true });
    // No mobile o painel cresce ao receber os dados; reenquadra o município na área visível acima dele.
    map.fitToMunicipality(false);
    hideLoader();
    startManifestPolling();
  } catch (error) {
    const fatal = manifestFatalMessage(error);
    showFatal(fatal.title, fatal.message, fatal.detail);
  }
}

void boot();
