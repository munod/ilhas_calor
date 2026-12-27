import type { FeatureCollection, MultiPolygon, Point, Polygon } from "geojson";
import type { BairrosDiagnostics, BandProperties, Manifest, MapMode, Snapshot, StationProperties } from "./types";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, { signal, headers: { Accept: "application/json, application/geo+json" } });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("Falha de conexão com o servidor da API.", 0);
  }
  if (!response.ok) {
    let detail = `O servidor respondeu HTTP ${response.status}.`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // resposta sem JSON: mantém a mensagem padrão
    }
    throw new ApiError(detail, response.status);
  }
  return (await response.json()) as T;
}

export type SurfaceCollection = FeatureCollection<Polygon | MultiPolygon, BandProperties>;
export type StationsCollection = FeatureCollection<Point, StationProperties>;
export type BairrosCollection = FeatureCollection<Polygon | MultiPolygon, { nome: string }>;

export function getManifest(): Promise<Manifest> {
  return fetchJson<Manifest>("/api/manifest", undefined);
}

export async function getSnapshotData(
  snapshot: Snapshot,
  mode: MapMode = "absolute",
): Promise<{
  surface: SurfaceCollection;
  stations: StationsCollection;
  diagnostics: BairrosDiagnostics | null;
}> {
  const surfaceUrl = mode === "anomaly" ? snapshot.anomaly_surface_url : snapshot.surface_url;
  const diagnosticsUrl = snapshot.bairros_url ? `/api/${snapshot.bairros_url}` : null;
  const [surface, stations, diagnostics] = await Promise.all([
    fetchJson<SurfaceCollection>(`/api/${surfaceUrl}`, undefined),
    fetchJson<StationsCollection>(`/api/${snapshot.stations_url}`, undefined),
    diagnosticsUrl
      ? fetchJson<BairrosDiagnostics>(diagnosticsUrl, undefined).catch(() => null)
      : Promise.resolve(null),
  ]);
  return { surface, stations, diagnostics };
}

export function getBairros(): Promise<BairrosCollection> {
  return fetchJson<BairrosCollection>("/api/bairros.geojson", undefined);
}
