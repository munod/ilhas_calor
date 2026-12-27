export type MapMode = "absolute" | "anomaly";

export interface Band {
  index: number;
  min_c: number | null;
  max_c: number | null;
  label: string;
  short?: string;
  color: string;
}

export interface Validation {
  n: number;
  mae_c: number | null;
  rmse_c: number | null;
  bias_c: number | null;
  max_abs_error_c: number | null;
  baseline_mae_c?: number | null;
  elevation_adjusted?: boolean;
}

export interface Snapshot {
  id: string;
  reference_time: string;
  reference_time_utc: string;
  label_time: string;
  label_date: string;
  is_latest_public: boolean;
  station_count: number;
  real_station_count: number;
  city_real_station_count: number;
  border_station_count: number;
  demo_station_count: number;
  city_total_station_count: number;
  source_counts: Record<string, number>;
  station_min_c: number;
  station_max_c: number;
  surface_min_c: number;
  surface_max_c: number;
  city_mean_c: number;
  anomaly_min_c: number;
  anomaly_max_c: number;
  validation: Validation;
  lapse_rate_c_per_km: number;
  empirical_lapse_c_per_km: number | null;
  elevation_adjusted: boolean;
  max_lag_minutes: number;
  max_distance_km: number;
  mean_distance_km: number;
  band_area_km2: Record<string, number>;
  anomaly_area_km2: Record<string, number>;
  model_reference_c: number | null;
  model_reference_hour: string | null;
  warnings: string[];
  surface_url: string;
  anomaly_surface_url: string;
  stations_url: string;
}

export interface SourceInfo {
  id: string;
  name: string;
  url: string;
  detail_url?: string;
  license?: string;
  note?: string;
}

export interface SourceStatus {
  id?: string;
  name?: string;
  ok?: boolean;
  mode?: string;
  stations_with_temperature?: number;
  observations?: number;
  pages_read?: number;
  catalogued_stations?: number;
  hours?: number;
  location?: string;
  message?: string | null;
  note?: string;
  errors?: string[];
  file?: string;
  latest_reference?: string | null;
}

export interface OpenMeteoContext {
  ok?: boolean;
  mode?: string;
  location?: string;
  hours?: number;
  note?: string;
  errors?: string[];
}

export interface ElevationInfo {
  enabled: boolean;
  source: string;
  url?: string;
  attribution: string;
  tiles: string[];
  reference_spacing_m: number;
  lapse_mode: string;
  default_lapse_rate_c_per_km: number;
  note: string;
}

export interface AnomalyInfo {
  thresholds_c: number[];
  bands: Band[];
  baseline: string;
  description: string;
}

export interface Manifest {
  schema_version: number;
  generated_at: string;
  timezone: string;
  municipality: {
    name: string;
    bounds_wgs84: [number, number, number, number];
    center: [number, number];
  };
  units: string;
  interpolation: {
    method: string;
    name: string;
    power: number;
    grid_spacing_m: number;
    crs: string;
    min_stations_for_surface: number;
    bands_thresholds_c: number[];
    clip: string;
    validation: string;
  };
  elevation: ElevationInfo;
  anomaly: AnomalyInfo;
  bands: Band[];
  snapshots: Snapshot[];
  latest_snapshot_id: string;
  context: { open_meteo?: OpenMeteoContext; metar_provider?: string | null };
  sources: SourceInfo[];
  build: {
    mode: string;
    demo_sensors: boolean;
    force_refresh?: boolean;
    cache_ttl_minutes?: number;
    grid_spacing_m: number;
    requested_power: number;
    has_border_stations?: boolean;
    sources_status: SourceStatus[];
    warnings: string[];
  };
  disclaimer: string;
}

export interface BandProperties {
  band: number;
  label: string;
  short?: string | null;
  min_c: number | null;
  max_c: number | null;
  color: string;
  area_km2: number;
}

export interface StationProperties {
  id: string;
  name: string;
  source: string;
  source_label: string;
  provider: string | null;
  role: string;
  is_demo: boolean;
  temperature_c: number;
  anomaly_c: number | null;
  humidity_pct: number | null;
  elevation_m: number | null;
  observed_at: string;
  observed_at_utc: string;
  lag_minutes: number | null;
  neighborhood: string | null;
  operator_id: string | null;
  description: string | null;
  temp_label?: string;
  active_band?: number;
}
