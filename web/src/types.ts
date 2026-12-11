export interface DeviceInfo {
  id?: number;
  serial: string;
  brand: string;
  model: string;
  model_code: string;
  ref_code?: string;
  humidifier_ref?: string;
  firmware?: string | null;
  last_imported_at?: string | null;
}

export interface DailySummary {
  sleep_date: string;
  session_count: number;
  has_waveforms: number;
  has_ahi: boolean;
  has_large_leak: boolean;
  primary_source: string;
  usage_hours: number;
  span_hours: number;
  is_compliant: number;
  oa_count: number;
  ca_count: number;
  oh_count: number;
  ch_count: number;
  hypopnea_count: number;
  rera_count: number;
  snore_count: number;
  fl_count: number;
  ahi: number;
  ahi_no_ch: number;
  oahi: number;
  cahi: number;
  oa_index: number;
  ca_index: number;
  h_index: number;
  rera_index: number;
  pressure_min: number | null;
  pressure_median: number | null;
  pressure_p95: number | null;
  pressure_max: number | null;
  epap_median: number | null;
  ipap_median: number | null;
  leak_total_median: number | null;
  leak_total_p95: number | null;
  leak_unintentional_median: number | null;
  leak_unintentional_p95: number | null;
  large_leak_pct: number;
  therapy_mode: string | null;
  min_pressure_setting: number | null;
  max_pressure_setting: number | null;
  humidifier_level: number | null;
  comfort_level: number | null;
}

export interface LatestSettings {
  therapy_mode: string | null;
  prescribed_pressure: number | null;
  min_pressure: number | null;
  max_pressure: number | null;
  ramp_minutes: number | null;
  ramp_pressure: number | null;
  ramp_mode: string | null;
  comfort_level: number | null;
  humidifier_level: number | null;
  mask_leak_setting: number | null;
  patient_circuit_mm: number | null;
  resp_rate_median: number | null;
  tidal_volume_median: number | null;
  minute_vent_median: number | null;
  epap_p95: number | null;
  ipap_p95: number | null;
}

export interface PeriodSummary {
  start_date: string | null;
  end_date: string | null;
  usage_hours: number | null;
  ahi: number | null;
  pressure_median: number | null;
  pressure_p95: number | null;
  leak_unintentional_median: number | null;
  leak_unintentional_p95: number | null;
}

export interface ReportPayload {
  period_summaries: PeriodSummary[];
  warnings?: string[];
  empty: boolean;
  device: DeviceInfo | null;
  range: {
    start_date: string | null;
    end_date: string | null;
    calendar_days: number;
    nights_with_data: number;
    detailed_nights: number;
    ahi_nights: number;
    data_min_date?: string | null;
    data_max_date?: string | null;
  };
  compliance?: {
    total_usage_hours: number;
    avg_usage_hours: number;
    avg_usage_all_days: number;
    median_usage_hours: number;
    nights_ge_4h: number;
    compliance_pct_used_nights: number;
    compliance_pct_period: number;
  };
  ahi_breakdown?: {
    total_ahi: number;
    detailed_usage_hours: number;
    ahi_no_ch: number;
    oahi: number;
    cahi: number;
    oa_index: number;
    ca_index: number;
    oh_index: number;
    ch_index: number;
    h_index: number;
    rera_index: number;
    snore_index: number;
    fl_index: number;
    counts: {
      oa: number;
      ca: number;
      oh: number;
      ch: number;
      hypopnea: number;
      rera: number;
      snore: number;
      fl: number;
    };
  };
  pressure?: {
    min: number | null;
    median: number | null;
    p95: number | null;
    max: number | null;
    epap_median: number | null;
    ipap_median: number | null;
    epap_p95: number | null;
    ipap_p95: number | null;
  };
  leak?: {
    total_median: number | null;
    total_p95: number | null;
    unintentional_median: number | null;
    unintentional_p95: number | null;
    large_leak_pct: number | null;
  };
  latest_settings?: LatestSettings | null;
  daily: DailySummary[];
}

export interface SessionRecord {
  id: number;
  device_id: number;
  device_serial: string;
  device_model: string;
  session_key: string;
  source_type: string;
  dir_name: string | null;
  sleep_date: string;
  start_time_ms: number;
  end_time_ms: number;
  span_seconds: number;
  usage_seconds: number;
  has_waveforms: number;
  has_ahi: boolean;
  has_large_leak: boolean;
  oa_count: number;
  ca_count: number;
  oh_count: number;
  ch_count: number;
  hypopnea_count: number;
  rera_count: number;
  snore_count: number;
  fl_count: number;
  ahi: number;
  ahi_no_ch: number;
  pressure_min: number | null;
  pressure_median: number | null;
  pressure_p95: number | null;
  pressure_max: number | null;
  epap_median: number | null;
  ipap_median: number | null;
  leak_total_median: number | null;
  leak_unintentional_median: number | null;
  leak_unintentional_p95: number | null;
  large_leak_pct: number;
  resp_rate_median: number | null;
  tidal_volume_median: number | null;
  minute_vent_median: number | null;
  therapy_mode: string | null;
  min_pressure: number | null;
  max_pressure: number | null;
  humidifier_level: number | null;
  comfort_level: number | null;
  mask_leak_setting: number | null;
  patient_circuit_mm: number | null;
}

export interface RespiratoryEvent {
  id: number;
  event_code: number;
  event_type: "OA" | "CA" | "OH" | "CH" | "SNORE" | "FL" | "RERA";
  start_ms: number;
  end_ms: number;
  duration_sec: number;
  counts_for_ahi: number;
}

export interface SessionSlice {
  start_ms: number;
  end_ms: number;
  status: number;
}

export interface SessionDetailResponse {
  session: SessionRecord;
  slices: SessionSlice[];
  events: RespiratoryEvent[];
  available_channels: string[];
}

export interface WaveformTrackRaw {
  channel: string;
  mode: "raw";
  sample_rate_hz: number;
  step_ms: number;
  start_ms: number;
  count: number;
  values: (number | null)[];
}

export interface WaveformTrackEnvelope {
  channel: string;
  mode: "envelope";
  step_ms: number;
  start_ms: number;
  count: number;
  min: (number | null)[];
  max: (number | null)[];
  avg: (number | null)[];
}

export interface WaveformTrackEmpty {
  channel: string;
  mode: "empty";
  values: [];
}

export type WaveformTrack = WaveformTrackRaw | WaveformTrackEnvelope | WaveformTrackEmpty;

export interface WaveformResponse {
  session_id: number;
  start_ms: number;
  end_ms: number;
  session_start_ms: number;
  session_end_ms: number;
  tracks: Record<string, WaveformTrack>;
  events: RespiratoryEvent[];
}

export interface UploadResponse {
  kind: string;
  device_serial?: string;
  model?: string;
  firmware?: string;
  sessions_read?: number;
  sessions_added: number;
  sessions_updated: number;
  sessions_skipped: number;
  sleep_dates?: string[];
  archive_path?: string | null;
  warnings?: string[];
}
