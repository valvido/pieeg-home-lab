import { useCallback, useRef, useState } from "react";
import type { LiveTraceHandle } from "../../components/LiveTrace";
import type { LiveStats } from "../../lib/api";
import { useStream } from "../../lib/useStream";

/** One message from the hub's /stream/ecg (apps/hub/src/hub/main.py). */
type EcgMessage = {
  type: "ecg";
  fs: number;
  n: number[];
  raw: number[];
  clean: number[];
  reset: boolean;
  beats?: number[];
  stats?: LiveStats;
};

/**
 * The live ECG from the hub, drawn straight into the traces behind the refs:
 * the filtered ECG with a dot on every beat, the raw signal, and the heart rate.
 */
export function useEcgStream() {
  const clean = useRef<LiveTraceHandle>(null);
  const raw = useRef<LiveTraceHandle>(null);
  const rate = useRef<LiveTraceHandle>(null);
  const [stats, setStats] = useState<LiveStats | null>(null);

  const onMessage = useCallback((m: EcgMessage) => {
    if (m.type !== "ecg" || m.n.length === 0) return;
    if (m.reset) {
      clean.current?.gap();
      raw.current?.gap();
    }
    const seconds = m.n.map((n) => n / m.fs);
    clean.current?.push(seconds, m.clean);
    raw.current?.push(seconds, m.raw);
    if (m.beats?.length) clean.current?.mark(m.beats.map((n) => n / m.fs));
    if (m.stats) {
      setStats(m.stats);
      if (m.stats.hr === null) rate.current?.gap();
      else rate.current?.push([seconds[seconds.length - 1]], [m.stats.hr]);
    }
  }, []);
  const state = useStream<EcgMessage>("/stream/ecg", onMessage);

  return { clean, raw, rate, stats, state };
}
