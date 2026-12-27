import type { Band, Snapshot } from "./types";

const number1 = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const number2 = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const integer = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 0 });

export function fmt1(value: number): string {
  return number1.format(value);
}

export function fmt2(value: number): string {
  return number2.format(value);
}

export function fmtInt(value: number): string {
  return integer.format(value);
}

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const DATE_LONG = new Intl.DateTimeFormat("pt-BR", {
  weekday: "long",
  day: "numeric",
  month: "long",
  year: "numeric",
  timeZone: "America/Sao_Paulo",
});

const DATE_SHORT = new Intl.DateTimeFormat("pt-BR", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  timeZone: "America/Sao_Paulo",
});

const DATE_TIME = new Intl.DateTimeFormat("pt-BR", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "America/Sao_Paulo",
});

const HOUR_MINUTE = new Intl.DateTimeFormat("pt-BR", {
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "America/Sao_Paulo",
});

const DAY_HOUR = new Intl.DateTimeFormat("pt-BR", {
  day: "2-digit",
  month: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "America/Sao_Paulo",
});

export function formatDateLong(iso: string): string {
  return capitalize(DATE_LONG.format(new Date(iso)));
}

export function formatDateShort(iso: string): string {
  return DATE_SHORT.format(new Date(iso)).replace(".", "");
}

export function formatDateTime(iso: string): string {
  return DATE_TIME.format(new Date(iso));
}

export function formatHour(iso: string): string {
  return HOUR_MINUTE.format(new Date(iso));
}

export function formatDayHour(iso: string): string {
  return DAY_HOUR.format(new Date(iso));
}

export function fmtSigned(value: number): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${fmt1(Math.abs(value))}`;
}

export function compactBandLabel(band: Band): string {
  if (band.short) return band.short;
  if (band.min_c === null) return `<${fmtInt(band.max_c ?? 0)}`;
  if (band.max_c === null) return `≥${fmtInt(band.min_c)}`;
  return `${fmtInt(band.min_c)}–${fmtInt(band.max_c)}`;
}

export function bandForTemperature(temperature: number, bands: Band[]): Band {
  return (
    bands.find(
      (band) => (band.min_c === null || temperature >= band.min_c) && (band.max_c === null || temperature < band.max_c),
    ) ?? bands[bands.length - 1]
  );
}

export interface DominantBand {
  band: Band;
  areaKm2: number;
  percent: number;
}

export function dominantBand(areaMap: Record<string, number>, bands: Band[]): DominantBand | null {
  const entries = Object.entries(areaMap);
  if (entries.length === 0) return null;
  let bestIndex = -1;
  let bestArea = -1;
  let total = 0;
  for (const [key, area] of entries) {
    total += area;
    if (area > bestArea) {
      bestArea = area;
      bestIndex = Number(key);
    }
  }
  const band = bands[bestIndex];
  if (!band || total <= 0) return null;
  return { band, areaKm2: bestArea, percent: (bestArea / total) * 100 };
}

export interface Freshness {
  label: string;
  tone: "live" | "warn" | "neutral";
}

export function freshnessFor(snapshot: Snapshot, isLatest: boolean): Freshness {
  if (!isLatest) return { label: "Horário selecionado", tone: "neutral" };
  const ageHours = (Date.now() - new Date(snapshot.reference_time_utc).getTime()) / 3_600_000;
  if (ageHours <= 2.5) return { label: "Dados recentes", tone: "live" };
  if (ageHours <= 24) return { label: "Último disponível", tone: "neutral" };
  return { label: "Pode estar desatualizado", tone: "warn" };
}

export function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
