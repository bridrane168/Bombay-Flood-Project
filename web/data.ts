import type { Feature, FeatureCollection, Geometry } from 'geojson';

export type Mode = 'historical' | 'scenario' | 'current';
export type Risk = 'low' | 'moderate' | 'high' | 'very_high' | 'unavailable';
export type Algorithm = 'logistic_regression' | 'random_forest' | 'xgboost';
export type Configuration = 'A' | 'B' | 'C';
export const algorithms: Record<Algorithm, string> = {
  logistic_regression: 'Logistic Regression', random_forest: 'Random Forest', xgboost: 'XGBoost',
};
export const configurations: Record<Configuration, string> = {
  A: 'Rainfall only', B: 'Rainfall + terrain', C: 'Rainfall + terrain + drainage + land cover',
};
export const modes: Record<Mode, string> = {
  historical: 'Historical Replay', scenario: 'Custom Rainfall Scenario', current: 'Current Rainfall',
};
export const risks: Record<Risk, { name: string; range: string }> = {
  low: { name: 'Low', range: '0–<20%' },
  moderate: { name: 'Moderate', range: '20–<50%' },
  high: { name: 'High', range: '50–<75%' },
  very_high: { name: 'Very high', range: '75–100%' },
  unavailable: { name: 'Unavailable', range: '' },
};
export const riskLevels = Object.keys(risks) as Risk[];
export const riskToken = (risk: Risk) => `--risk-${risk}`;
export const unavailable = 'Not Available';
export const availability: Record<string, string> = {
  available: 'Available',
  eligible: 'Prediction eligible',
  insufficient_ordinarily_dry_land: 'Too little ordinarily dry land',
  insufficient_dem: 'Insufficient elevation coverage',
  insufficient_water_reference: 'Insufficient surface-water reference coverage',
  missing_static_features: 'Required geographic inputs are missing',
  missing_or_invalid_features: 'Model inputs are missing or invalid',
  missing_archived_rainfall: 'The archive lacks the required rainfall window at this cell',
  stale_rainfall: 'Rainfall observations are too old for inference',
};

export const fields = {
  Rainfall: [
    ['rain_60m_mm', 'Previous hour', 'mm'],
    ['rain_180m_mm', 'Previous 3 hours', 'mm'],
    ['rain_peak_3h_mm_per_h', 'Peak hourly intensity', 'mm/h'],
    ['rain_change_60m_mm', 'Latest minus preceding hour', 'mm'],
  ],
  Terrain: [
    ['elevation_m', 'Mean elevation', 'm'], ['slope_deg', 'Slope', '°'],
    ['relative_elevation_m', 'Relative elevation', 'm'], ['relief_m', 'Terrain relief', 'm'],
  ],
  Drainage: [
    ['drain_distance_m', 'Nearest mapped drain', 'm'], ['drain_density_km_km2', 'Drain density', 'km/km²'],
    ['manholes_per_km2', 'Manhole density', '/km²'],
  ],
  'Urban characteristics': [
    ['worldcover_built_fraction_2021', 'Built-up land cover', '%'],
    ['eligible_land_fraction', 'Ordinarily dry land fraction', '%'],
    ['permanent_water_fraction', 'Permanent water fraction', '%'],
    ['seasonal_water_fraction', 'Seasonal water fraction', '%'],
  ],
} as const;
type Field = (typeof fields)[keyof typeof fields][number][0];
type Environment = Partial<Record<Field, number | null>>;

export interface Geography extends Environment {
  cell_id: string;
  latitude: number;
  longitude: number;
  ward: string | null;
  area_m2: number;
  eligibility: string;
}
export type Cell = Feature<Geometry, Geography>;
export type Grid = FeatureCollection<Geometry, Geography>;

export interface History {
  incident_count: number | null;
  incident_dates: string[] | null;
  incidents: Pick<Incident, 'name' | 'date' | 'source' | 'event_id'>[] | null;
  registered_locations: string[] | null;
  report_coverage: string | null;
  register_source: string | null;
  distance_to_recorded_waterlogging_m: number | null;
  opera_source: string | null;
  opera_valid_observations: number | null;
  opera_detection_count: number | null;
  opera_detection_frequency: number | null;
  opera_mean_coverage: number | null;
  gfm_source: string | null;
  gfm_valid_observations: number | null;
  gfm_detection_count: number | null;
  gfm_detection_frequency: number | null;
  gfm_mean_coverage: number | null;
}
export interface Prediction extends Environment {
  grid_id: string;
  flood_probability: number | null;
  predicted_flood: boolean | null;
  risk_level: Risk;
  prediction_status: string;
  issue_timestamp: string;
  target_timestamp: string;
  forecast_horizon_minutes: number;
  model_id: string;
  algorithm: Algorithm;
  feature_configuration: Configuration;
  classification_threshold: number;
  rainfall_source: string;
  rainfall_history_mm: (number | null)[];
  rainfall_freshness: string;
  prediction_target: string;
  training_label_provenance: string;
  historical_flood_information: History;
  ward: string | null;
}
export interface RainInterval {
  start_utc: string;
  end_utc: string;
  median_mm: number | null;
  max_mm: number | null;
  areas_with_rainfall: number;
  areas_requested: number;
}
export interface Forecast {
  status: 'research_prediction' | 'unavailable';
  detail: string;
  predictions: Prediction[];
  mode: Mode;
  algorithm: Algorithm;
  feature_configuration: Configuration;
  selected_model: string;
  issue_time: string;
  target_time: string;
  forecast_horizon_minutes: number;
  threshold: number;
  calibration: { method: string };
  scenario_warnings?: string[];
  rainfall: {
    source: string;
    name: string;
    native_resolution_deg: number | null;
    measurement_end_utc: string;
    published_utc: string | null;
    freshness: string;
    hourly: RainInterval[];
  };
  summary: {
    total_cells: number;
    eligible_cells: number;
    available_cells: number;
    unavailable_cells: number;
    predicted_flooded_cells: number;
    high_risk_cells: number;
    max_probability: number | null;
    risk_counts: Record<Risk, number>;
  };
}
export interface ReplayIssue {
  issue_utc: string;
  date: string;
  cells_with_rainfall: number;
  peak_native_hour_mm: number;
}
export interface RainSource {
  source: string;
  name: string;
  native_resolution_deg: number;
  status: string;
  issues: ReplayIssue[];
}
export interface Options {
  selected_model: string;
  model_options: { model_id: string; algorithm: Algorithm; configuration: Configuration; available: boolean }[];
  rainfall_sources: RainSource[];
  default_historical: (ReplayIssue & { source: string }) | null;
  prediction_target: string;
}
export interface CurrentRainfall {
  detail: string;
  checked_at_utc: string;
  providers: {
    name: string;
    status: string;
    detail: string;
    measurement_end_utc?: string | null;
    initialized_utc?: string;
    received_utc?: string;
    native_resolution_deg: number | null;
    published_utc?: string | null;
    readings?: { station_id: string; end_utc: string; received_utc: string; rain_mm: number }[];
  }[];
}
export interface Site {
  site_id: string;
  name: string;
  lat: number;
  lon: number;
  ward: string | null;
  cell_id: string;
}
export interface Incident extends Site {
  event_id: string;
  date: string;
  source: string;
  geocoding: string;
}
export interface SatellitePass {
  product: 'opera' | 'gfm';
  pass_id: string;
  source: string;
  date: string;
  observed_at: string;
  published_utc: string | null;
  cells_with_coverage: number;
  cells_with_detection: number;
}
export interface Events {
  incidents: Incident[];
  locations: Site[];
  passes: SatellitePass[];
  register_source: string | null;
}
export interface SatelliteLayer {
  source: string;
  data_timestamp: string;
  values: Record<string, number>;
  coverage: Record<string, number>;
}
export interface Metric {
  n: number;
  precision: number | null;
  recall: number | null;
  f1: number | null;
  average_precision: number | null;
  roc_auc: number | null;
  balanced_accuracy: number | null;
  brier: number | null;
  iou: number | null;
  confusion_matrix: number[][] | null;
}
export interface Evaluation {
  selected: string;
  run: string;
  models: Record<string, {
    algorithm: Algorithm;
    configuration: Configuration;
    features: string[];
    threshold: number;
    calibration: { method: string };
    test: Metric;
    internal_importance: Record<string, number>;
    internal_importance_method: string;
    permutation_importance_ap: Record<string, { mean: number; std: number }> | null;
  }>;
  satellite: { passes: unknown[]; pooled_metrics: Metric | null } | null;
}
export interface Dataset {
  name: string;
  source: string;
  description: string;
  url: string;
  spatial: string;
  temporal: string;
  usage: string;
  status: string;
  provenance: string;
}

export async function api<T>(path: string, signal?: AbortSignal, acceptUnavailable = false): Promise<T> {
  const response = await fetch(`/api${path}`, { signal });
  const data = await response.json();
  if (!response.ok && !(acceptUnavailable && response.status === 503 && Array.isArray(data.predictions))) {
    throw new Error(data.detail ?? `Request returned HTTP ${response.status}.`);
  }
  return data as T;
}

const resources = new Map<string, Promise<unknown>>();
export function resource<T>(path: string): Promise<T> {
  if (!resources.has(path)) {
    const request = api<T>(path).catch(error => {
      resources.delete(path);
      throw error;
    });
    resources.set(path, request);
  }
  return resources.get(path) as Promise<T>;
}

export function el<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

export function html(value: unknown): string {
  return String(value ?? unavailable).replace(/[&<>"']/g, character =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character]!);
}

export function sourceLink(url: string | null | undefined, label: string): string {
  return url && /^https?:\/\//i.test(url) ? `<a href="${html(url)}" target="_blank" rel="noopener">${html(label)}</a>` : html(label);
}

export function fmt(value: number | null | undefined, unit = '', digits = 1): string {
  if (value == null || !Number.isFinite(value)) return unavailable;
  return `${value.toLocaleString('en-IN', { maximumFractionDigits: digits })}${unit ? ` ${unit}` : ''}`;
}

export function pct(value: number | null | undefined): string {
  return value == null ? unavailable : `${fmt(value * 100)}%`;
}

const india = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' });
const clock = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', hour: 'numeric', minute: '2-digit' });
export const time = (value: string | null | undefined) => value ? india.format(new Date(value)) : unavailable;
export const hour = (value: string) => clock.format(new Date(value));
export const words = (value: string) => value.replaceAll('_', ' ');
export const modelName = (algorithm: Algorithm, config: Configuration) => `${algorithms[algorithm]} ${config}`;
export const heading = (title: string, subtitle: string) =>
  `<div class="page-title"><h1>${html(title)}</h1><p>${html(subtitle)}</p></div>`;

export function option(value: string, label: string, selected: string, disabled = false): string {
  return `<option value="${html(value)}" ${value === selected ? 'selected' : ''} ${disabled ? 'disabled' : ''}>${html(label)}</option>`;
}
