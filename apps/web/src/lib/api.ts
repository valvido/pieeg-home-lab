import { useCallback, useEffect, useState } from "react";

// Types of what the hub sends (apps/hub/src/hub/main.py, packages/ecg/src/ecg/analysis.py).

export type HubStatus = {
  pieeg: string;
  connected: boolean;
  last_error: string | null;
  error: string | null;
  recording: string | null;
  ecg: {
    channel: number;
    bandpass: [number, number];
    notch: number | null;
    fast_bpm: number;
    slow_bpm: number;
    pause_s: number;
  };
};

/** The numbers of the live view, sent once per second (packages/ecg/src/ecg/live.py). */
export type LiveStats = {
  beats: number;
  signal: "waiting" | "ok" | "lost";
  hr: number | null;
  hr_minute: number | null;
  rmssd_ms: number | null;
  sdnn_ms: number | null;
  irregular: number | null;
  window_s: number;
};

export type Kind = "resting" | "holter";

export type SessionSummary = {
  id: string;
  kind: Kind;
  label: string;
  status: "recording" | "complete" | "incomplete" | "interrupted";
  start_time: string | null;
  planned_duration_s: number;
  duration_s: number;
  missing_samples: number;
  end_reason: string | null;
  sample_rate_hz?: number;
  summary?: { beats: number; hr_mean: number | null; hr_min: number | null; hr_max: number | null };
};

export type EventType = "pause" | "early" | "fast" | "slow";
export type EcgEvent = { type: EventType; t_s: number; duration_s: number | null; value: number | null };

export type Hrv = {
  n: number;
  mean_nn_ms: number | null;
  mean_hr: number | null;
  sdnn_ms: number | null;
  rmssd_ms: number | null;
  pnn50: number | null;
  sd1_ms: number | null;
  sd2_ms: number | null;
  sdann_ms: number | null;
  sdnn_index_ms: number | null;
  frequency: {
    lf_ms2: number | null;
    hf_ms2: number | null;
    lf_hf: number | null;
    freq_hz: number[];
    power_ms2_per_hz: number[];
  } | null;
};

export type HourRow = {
  label: string;
  start_s: number;
  recorded_min: number;
  usable_pct: number | null;
  beats: number;
  hr_mean: number | null;
  hr_min: number | null;
  hr_max: number | null;
  sdnn_ms: number | null;
  rmssd_ms: number | null;
  pauses: number;
  early: number;
};

export type Report = {
  fs: number;
  start_time: string | null;
  duration: { recorded_s: number; elapsed_s: number; missing_s: number; unusable_s: number; usable_pct: number | null };
  beats: number;
  notes: string[];
  heart_rate: { mean: number | null; min: number | null; min_at_s: number; max: number | null; max_at_s: number } | null;
  rhythm: { normal_pct: number | null; irregular_beats: number } | null;
  hrv: Hrv | null;
  trend: { bin_s: number; t: number[]; mean: (number | null)[]; min: (number | null)[] | null; max: (number | null)[] | null } | null;
  tachogram: { t: number[]; rr_ms: (number | null)[]; normal: boolean[] } | null;
  poincare: { x: number[]; y: number[] } | null;
  average_beat: { t_ms: number[]; uv: number[]; n: number } | null;
  events: { counts: Record<EventType, number>; list: EcgEvent[]; truncated: boolean };
  hourly: HourRow[];
};

export type Strip = { fs: number; t: number[]; clean: number[]; beats: number[] };

// ---- talking to the hub ------------------------------------------------------

/** fetch, JSON in and out. Throws with the hub's own explanation when it says no. */
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // not JSON: keep the status line
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

/** GET a path, again every refreshMs if given. null while loading or when it failed. */
export function useFetch<T>(path: string | null, refreshMs?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((k) => k + 1), []);

  useEffect(() => {
    if (!path) return;
    let stopped = false;
    const load = async () => {
      try {
        const body = await api<T>(path);
        if (!stopped) {
          setData(body);
          setError(null);
        }
      } catch (e) {
        if (!stopped) setError(e instanceof Error ? e.message : String(e));
      }
    };
    load();
    const timer = refreshMs ? window.setInterval(load, refreshMs) : undefined;
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [path, refreshMs, tick]);

  return { data, error, reload };
}

/** The hub's /status, every 2 s. null while the hub cannot be reached. */
export function useHubStatus() {
  const [status, setStatus] = useState<HubStatus | null>(null);
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => setTick((k) => k + 1), []);

  useEffect(() => {
    let stopped = false;
    const poll = async () => {
      try {
        const body = await api<HubStatus>("/status");
        if (!stopped) setStatus(body);
      } catch {
        if (!stopped) setStatus(null);
      }
    };
    poll();
    const timer = window.setInterval(poll, 2000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [tick]);

  return { status, refresh };
}

// ---- formatting --------------------------------------------------------------

/** 75 → "1 min 15 s", 5400 → "1 h 30 min". */
export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) {
    const rest = s % 60;
    return rest ? `${Math.floor(s / 60)} min ${rest} s` : `${s / 60} min`;
  }
  const h = Math.floor(s / 3600);
  const min = Math.floor((s % 3600) / 60);
  return min ? `${h} h ${min} min` : `${h} h`;
}

/** Clock time of a moment t_s seconds after start (ISO), or the elapsed time without a start. */
export function clock(start: string | null, t_s: number, withSeconds = true): string {
  if (!start) return duration(t_s);
  return new Date(new Date(start).getTime() + t_s * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: withSeconds ? "2-digit" : undefined,
  });
}

export function dateTime(iso: string | null): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

export function num(value: number | null | undefined, unit = "", digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return `${value.toFixed(digits)}${unit ? ` ${unit}` : ""}`;
}

export const KIND_NAMES: Record<Kind, string> = { resting: "Resting ECG", holter: "Holter" };
/** The same, in the middle of a sentence: "A resting ECG recording is running". */
export const KIND_IN_TEXT: Record<Kind, string> = { resting: "resting ECG", holter: "Holter" };

/** The kind of a recording, from its id: 20261130_145000_resting_label. */
export function kindOf(id: string): Kind | null {
  const kind = id.split("_")[2];
  return kind === "resting" || kind === "holter" ? kind : null;
}
