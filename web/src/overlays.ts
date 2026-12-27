import { fmt1, fmtInt, fmtSigned } from "./format";
import type { BairroStats, Manifest } from "./types";

export type ThematicOverlay = "none" | "bairro-anomaly" | "urban" | "tree" | "ndvi";

export interface OverlayScale {
  id: Exclude<ThematicOverlay, "none">;
  title: string;
  unit: string;
  field: keyof BairroStats;
  thresholds: number[];
  colors: string[];
  labels: string[];
  formatValue: (value: number) => string;
}

const URBAN_COLORS = ["#1e3a5f", "#2f6f8f", "#eab308", "#f97316", "#dc2626"];
const TREE_COLORS = ["#7f1d1d", "#b45309", "#eab308", "#65a30d", "#22c55e"];
const NDVI_COLORS = ["#7f1d1d", "#c2410c", "#eab308", "#84cc16", "#16a34a"];

function pct(value: number): string {
  return `${fmtInt(Math.round(value * 100))}%`;
}

export function overlayScale(overlay: Exclude<ThematicOverlay, "none">, manifest: Manifest): OverlayScale {
  if (overlay === "bairro-anomaly") {
    const bands = manifest.anomaly.bands;
    return {
      id: overlay,
      title: "Anomalia por bairro",
      unit: "°C · média do bairro − cidade",
      field: "mean_anomaly_c",
      thresholds: manifest.anomaly.thresholds_c,
      colors: bands.map((band) => band.color),
      labels: bands.map((band) => band.label),
      formatValue: (value: number) => `${fmtSigned(value)} °C`,
    };
  }
  if (overlay === "urban") {
    return {
      id: overlay,
      title: "Cobertura urbana",
      unit: "% da área · Uso do Solo 2019",
      field: "urban_fraction",
      thresholds: [0.2, 0.4, 0.6, 0.8],
      colors: URBAN_COLORS,
      labels: ["< 20%", "20–40%", "40–60%", "60–80%", "≥ 80%"],
      formatValue: pct,
    };
  }
  if (overlay === "tree") {
    return {
      id: overlay,
      title: "Arborização",
      unit: "% da área · Uso do Solo 2019",
      field: "tree_fraction",
      thresholds: [0.1, 0.25, 0.5, 0.75],
      colors: TREE_COLORS,
      labels: ["< 10%", "10–25%", "25–50%", "50–75%", "≥ 75%"],
      formatValue: pct,
    };
  }
  return {
    id: overlay,
    title: "NDVI · vigor da vegetação",
    unit: "Sentinel-2 L2A · índice −1 a +1",
    field: "ndvi_mean",
    thresholds: [0.2, 0.35, 0.5, 0.65],
    colors: NDVI_COLORS,
    labels: ["< 0,20", "0,20–0,35", "0,35–0,50", "0,50–0,65", "≥ 0,65"],
    formatValue: (value: number) => fmt1(value),
  };
}

export function overlayValueLabel(overlay: Exclude<ThematicOverlay, "none">, value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  if (overlay === "bairro-anomaly") return `${fmtSigned(value)} °C`;
  if (overlay === "ndvi") return fmt1(value);
  return pct(value);
}
