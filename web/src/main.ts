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
  fmtInt,
  formatDateLong,
  formatDateTime,
  formatHour,
  freshnessFor,
} from "./format";
import { createMapController, type MapController } from "./map";
import type { Band, Manifest, MapMode, Snapshot, SourceStatus } from "./types";

interface SnapshotData {
  surface: SurfaceCollection;
  stations: StationsCollection;
}

interface AppState {
  manifest: Manifest;
  snapshots: Snapshot[];
  index: number;
  mode: MapMode;
  legendMode: MapMode | null;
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
  modelRef: el<HTMLDivElement>("model-ref"),
  modelRefName: el<HTMLSpanElement>("model-ref-name"),
  modelRefValue: el<HTMLElement>("model-ref-value"),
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

function setupAbout(manifest: Manifest): void {
  dom.aboutGrid.textContent = `${fmtInt(manifest.interpolation.grid_spacing_m)} m`;
  dom.aboutCrs.textContent = manifest.interpolation.crs;
  const defaultLapse = fmt1(manifest.elevation.default_lapse_rate_c_per_km);
  dom.aboutLapseDetail.textContent =
    manifest.elevation.enabled
      ? `Correção altimétrica: Γ padrão = ${defaultLapse} °C/km (modo ${manifest.elevation.lapse_mode}). ` +
        `As estações são reduzidas ao nível do mar (S = T + Γ·z), o IDW interpola os resíduos e a grade recebe −Γ·z(x). ` +
        `DEM: ${manifest.elevation.source}, reamostrado de ${fmtInt(manifest.elevation.reference_spacing_m)} m. ` +
        "A regressão empírica por horário é exibida como diagnóstico e não altera a superfície no modo padrão."
      : "Correção altimétrica desativada nesta geração (Γ = 0).";
  dom.aboutAnomalyDetail.textContent =
    "Modo Anomalia: A(x) = T(x) − T̄área, onde T̄área é a média da superfície interpolada ponderada pela área " +
    "das células dentro do município. Faixas de 1 °C, de < −3 °C a ≥ +3 °C, com paleta divergente.";
  dom.aboutMethodDetail.textContent =
    `Parâmetros desta geração: ${manifest.interpolation.name}, expoente p = ${manifest.interpolation.power}, ` +
    `grade de ${fmtInt(manifest.interpolation.grid_spacing_m)} m e recorte pelo limite municipal. ` +
    `Validação: ${manifest.interpolation.validation}. ${manifest.disclaimer}`;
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

function updateUi(snapshot: Snapshot): void {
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

  if (!anomalyMode && snapshot.model_reference_c !== null && snapshot.model_reference_c !== undefined) {
    const fullLocation = manifest.context.open_meteo?.location ?? "Centro";
    const location = fullLocation.startsWith("Centro") ? "Centro" : fullLocation;
    const hour = formatHour(snapshot.model_reference_hour ?? snapshot.reference_time);
    dom.modelRef.hidden = false;
    dom.modelRefName.textContent = `Open-Meteo · ${location} · ${hour}`;
    dom.modelRefValue.textContent = `${fmt1(snapshot.model_reference_c)} °C`;
  } else {
    dom.modelRef.hidden = true;
  }

  if (state.legendMode !== mode || state.legendTiles.size !== bands.length) {
    buildLegend(bands);
  }
  updateLegendForSnapshot(snapshot, bands, mode);
  updateAboutWarnings(snapshot, manifest);
  updateTransport();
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
    state.map.applySnapshot(
      data.surface,
      data.stations,
      mode,
      state.manifest.bands,
      state.manifest.anomaly.bands,
      snapshot.city_mean_c,
    );
    updateUi(snapshot);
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
    if (!state || dom.dialog.open) return;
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
  if (!state || manifestCheckBusy || state.loading || state.playing || dom.dialog.open) return;
  manifestCheckBusy = true;
  try {
    const fresh = await getManifest();
    if (!state || fresh.generated_at === state.manifest.generated_at) return;
    if (state.loading || state.playing || dom.dialog.open) return;
    const wasLatest = state.index === state.snapshots.length - 1;
    const currentId = state.snapshots[state.index]?.id;
    let targetIndex = wasLatest ? fresh.snapshots.length - 1 : fresh.snapshots.findIndex((item) => item.id === currentId);
    if (targetIndex < 0) targetIndex = Math.min(state.index, fresh.snapshots.length - 1);
    const targetSnapshot = fresh.snapshots[targetIndex];
    const mode = state.mode;
    const data = await getSnapshotData(targetSnapshot, mode);
    if (!state || state.loading || state.playing || dom.dialog.open) return;
    state.manifest = fresh;
    state.snapshots = fresh.snapshots;
    state.dataCache.clear();
    state.dataCache.set(cacheKey(targetSnapshot, mode), data);
    state.legendMode = null;
    state.index = targetIndex;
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
    updateUi(targetSnapshot);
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
