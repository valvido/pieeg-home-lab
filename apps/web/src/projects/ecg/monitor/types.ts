/** The messages of the hub's /stream/monitor (apps/hub/src/hub/main.py, packages/ecg/src/ecg/monitor.py). */

export const LEADS = ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"] as const;
export type Lead = (typeof LEADS)[number];
export type Kind = "N" | "S" | "V" | "X";

export type Finding = { level: "normal" | "note" | "check"; topic: string; title: string; detail: string };

export type Baseline = {
  hr: number;
  rmssd_ms: number;
  ln_rmssd: number;
  breathing: number | null;
  source: "resting check" | "provisional";
  posture?: string | null;
  at?: string;
};

export type TestState = {
  kind: TestKind;
  phase: string;
  instruction: string;
  elapsed_s: number;
  total_s: number;
  remaining_s: number;
  options: { posture?: string };
};
export type TestKind = "resting" | "orthostatic" | "recovery";
export type TestResult = { kind: TestKind; ok: boolean; notes: string[]; at?: string; [key: string]: unknown };

export type Summary = {
  signal: "waiting" | "ok" | "lost";
  beats_total: number;
  channels_ok: boolean[];
  stickers: string[];
  hr: number | null;
  hr_minute: number | null;
  window_s: number;
  rhythm: {
    counts: Record<Kind, number>;
    counts_total: Record<Kind | "U", number>;
    pattern: "run" | "couplet" | "bigeminy" | null;
    irregularity: number | null;
    pauses: number;
    longest_rr_s: number | null;
    follows_breath: boolean;
  };
  hrv: {
    mean_nn_ms: number | null;
    sdnn_ms: number | null;
    rmssd_ms: number | null;
    pnn50: number | null;
    sd1_ms: number | null;
    sd2_ms: number | null;
    n: number | null;
    lf_ms2: number | null;
    hf_ms2: number | null;
    lf_hf: number | null;
    spectrum: { freq_hz: number[]; power: number[] } | null;
    freq_window_s: number;
    poincare: [number, number][];
  };
  breathing: {
    rate: number | null;
    clarity: number | null;
    by_method: Partial<Record<"rsa" | "amplitude" | "axis", number>>;
    wave: number[];
    wave_hz: number;
    source: string | null;
    rsa_bpm: number | null;
    resonance: number | null;
    peak_per_min: number | null;
  };
  state: {
    available: boolean;
    score: number | null;
    level: "calmer" | "baseline" | "raised" | "high" | null;
    label: string | null;
    hr_delta: number | null;
    rmssd_change_pct: number | null;
    reliable: boolean;
    notes: string[];
  };
  protocol: TestState | null;
  results: Partial<Record<TestKind, TestResult>>;
  baseline: Baseline | null;
  trend: { t: number; hr: number | null; rmssd_ms: number | null; breathing: number | null; score: number | null }[];
  tachogram: { t: number[]; rr_ms: number[]; kind: string[] };
};

export type LeadMeasure = {
  p_uv: number | null;
  q_uv: number;
  q_ms: number;
  r_uv: number;
  s_uv: number;
  st_uv: number;
  st_j_uv: number;
  t_uv: number;
  noise_uv: number | null;
};

export type Report = {
  ok: boolean;
  reason: string | null;
  fs: number;
  t0_ms: number;
  beats_used?: number;
  window_s?: number;
  leads?: Record<Lead, number[]>;
  lead_ok?: Record<Lead, boolean>;
  measure?: {
    points_ms: Record<"p_on" | "p_peak" | "p_off" | "qrs_on" | "qrs_off" | "t_peak" | "t_end" | "st", number | null>;
    intervals: {
      rr_ms: number;
      hr: number;
      p_ms: number | null;
      pr_ms: number | null;
      qrs_ms: number;
      qt_ms: number | null;
      qtc_bazett_ms: number | null;
      qtc_fridericia_ms: number | null;
    };
    axis_deg: { p: number | null; qrs: number | null; t: number | null };
    p_wave: boolean;
    leads: Record<Lead, LeadMeasure>;
  };
  findings?: Finding[];
};

export type MonitorMessage = {
  type: "monitor";
  fs: number;
  n: number[];
  reset: boolean;
  beats: number[];
  leads?: Record<Lead, number[]>;
  summary?: Summary;
  report?: Report;
};
