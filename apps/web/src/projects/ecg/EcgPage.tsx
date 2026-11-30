import { useCallback, useEffect, useRef, useState } from "react";
import { LiveTrace, type LiveTraceHandle } from "../../components/LiveTrace";
import { useStream } from "../../lib/useStream";
import { Stat } from "./monitor/charts";

/** The live numbers (ecg/live.py; with a pacemaker, live.with_pacing). */
type LiveStats = {
  signal: "waiting" | "ok" | "lost";
  hr: number | null;
  hr_minute: number | null;
  rmssd_ms: number | null;
  sdnn_ms: number | null;
  paced?: boolean;
  paced_share?: number | null;
  lower_rate?: number | null;
  hrv_note?: string;
};

/** One message from the hub's /stream/ecg (apps/hub/src/hub/main.py). */
type EcgMessage = {
  type: "ecg";
  fs: number;
  n: number[];
  raw: number[];
  clean: number[];
  reset: boolean;
  stats?: LiveStats;
};

/** GET /status of the hub, the fields this page shows. */
type HubStatus = {
  pieeg: string;
  connected: boolean;
  last_error: string | null;
  error: string | null;
  ecg: { channel: number; bandpass: [number, number]; notch: number | null };
};

const WINDOW_S = 8;

export function EcgPage() {
  const clean = useRef<LiveTraceHandle>(null);
  const raw = useRef<LiveTraceHandle>(null);
  const [status, setStatus] = useState<HubStatus | null>(null);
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
    if (m.stats) setStats(m.stats);
  }, []);
  const stream = useStream<EcgMessage>("/stream/ecg", onMessage);

  useEffect(() => {
    let stopped = false;
    const poll = async () => {
      try {
        const response = await fetch("/status");
        const body = response.ok ? ((await response.json()) as HubStatus) : null;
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
  }, []);

  const hubUp = stream === "open" && status !== null;
  const filters = status
    ? `${status.ecg.bandpass[0]} to ${status.ecg.bandpass[1]} Hz` +
      (status.ecg.notch ? `, ${status.ecg.notch} Hz notch` : "")
    : "";

  return (
    <>
      <div className="status">
        <Light on={hubUp} label={hubUp ? "Hub connected" : "Hub not reachable"} />
        <Light
          on={hubUp && status.connected}
          label={
            !hubUp
              ? "PiEEG unknown"
              : status.connected
                ? `PiEEG streaming (${status.pieeg})`
                : `PiEEG not connected (${status.pieeg})`
          }
        />
        {status && <span className="muted">Channel {status.ecg.channel}</span>}
      </div>

      {!hubUp && (
        <p className="hint">
          Start the hub in a terminal at the repository root: <code>uv run hub</code>, or{" "}
          <code>uv run hub --pieeg-host localhost</code> with the simulator.
        </p>
      )}
      {hubUp && !status.connected && status.last_error && (
        <p className="hint">The hub cannot read the PiEEG stream: {status.last_error}</p>
      )}
      {status?.error && <p className="hint">Pipeline error: {status.error}</p>}

      {stats && (
        <div className="vitals">
          <Stat label="Heart rate" value={stats.hr?.toFixed(0)} unit="/min" tone="tone-heart"
            sub={stats.hr_minute ? `${stats.hr_minute.toFixed(0)} over the last minute` : "last 10 s"} />
          <Stat label="RMSSD" value={stats.paced && stats.rmssd_ms == null ? "Off" : stats.rmssd_ms?.toFixed(0)} unit="ms"
            sub={stats.paced ? stats.hrv_note : "beat to beat change, last minute"} />
          {stats.paced && (
            <Stat label="Paced" value={stats.paced_share != null ? Math.round(stats.paced_share * 100) : null} unit="%"
              sub={stats.lower_rate ? `lower rate ${stats.lower_rate.toFixed(0)}/min` : "of the beats in the last minute"} />
          )}
        </div>
      )}

      <section>
        <h2>ECG</h2>
        <p className="muted">Filtered, {filters || "as set in configs/ecg.yaml"}</p>
        <LiveTrace ref={clean} windowSeconds={WINDOW_S} height={300} unit="µV" colorVar="--trace" />
      </section>

      <section>
        <h2>Raw signal</h2>
        <p className="muted">As it leaves the board: electrode offset, breathing drift and mains hum included</p>
        <LiveTrace ref={raw} windowSeconds={WINDOW_S} height={180} unit="µV" colorVar="--trace-raw" />
      </section>
    </>
  );
}

function Light({ on, label }: { on: boolean; label: string }) {
  return (
    <span className="light">
      <span className={on ? "dot on" : "dot"} aria-hidden="true" />
      {label}
    </span>
  );
}
