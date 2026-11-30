import { useCallback, useEffect, useRef, useState } from "react";
import { LiveTrace, type LiveTraceHandle } from "../../components/LiveTrace";
import { useStream } from "../../lib/useStream";
import { RecordingPanel } from "./RecordingPanel";

/** One contact check of one channel, from the last 2 s (CHECK_S in apps/hub/src/hub/main.py). */
type Check = { offset: number; rms: number; hum: number };

/** One message from the hub's /stream/channels. raw and clean hold one list per channel. */
type ChannelsMessage = {
  type: "channels";
  fs: number;
  n: number[];
  raw: number[][];
  clean: number[][];
  reset: boolean;
  check?: Check[] | null;
};

type HubStatus = {
  pieeg: string;
  connected: boolean;
  last_error: string | null;
  error: string | null;
  ecg: { bandpass: [number, number]; notch: number | null };
};

/** Which sticker goes on which input with the placement of the Placement tab. */
const STICKERS = ["LA", "LL", "V1", "V2", "V3", "V4", "V5", "V6"];
const CHANNELS = STICKERS.length;
/** The same layout as saved with a recording. */
const ELECTRODES: Record<string, string> = {
  ...Object.fromEntries(STICKERS.map((sticker, ch) => [`ch${ch + 1}`, sticker])),
  ref: "RA",
  bias: "RL",
};
const WINDOW_S = 6;

// Rough limits for the contact check. Not from a standard: a sticker that sits well
// shows little hum and a clean signal of tens to hundreds of µV.
const FLAT_UV = 1;     // RMS below this: nothing is connected, or the input is shorted
const HUM_UV = 50;     // mains hum above this in the raw signal: check the sticker and the clip

type Mode = "clean" | "raw";

export function ChannelsPage() {
  const traces = useRef<(LiveTraceHandle | null)[]>([]);
  const mode = useRef<Mode>("clean");
  const [shown, setShown] = useState<Mode>("clean");
  const [checks, setChecks] = useState<Check[] | null>(null);
  const [status, setStatus] = useState<HubStatus | null>(null);

  const onMessage = useCallback((m: ChannelsMessage) => {
    if (m.type !== "channels" || m.n.length === 0) return;
    const seconds = m.n.map((n) => n / m.fs);
    const data = mode.current === "clean" ? m.clean : m.raw;
    traces.current.forEach((trace, ch) => {
      if (!trace || !data[ch]) return;
      if (m.reset) trace.gap();
      trace.push(seconds, data[ch]);
    });
    if (m.check) setChecks(m.check);
  }, []);
  const stream = useStream<ChannelsMessage>("/stream/channels", onMessage);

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

  const choose = (next: Mode) => {
    mode.current = next;
    setShown(next);
    traces.current.forEach((trace) => trace?.clear());
  };

  const hubUp = stream === "open" && status !== null;
  const filters = status
    ? `${status.ecg.bandpass[0]} to ${status.ecg.bandpass[1]} Hz` +
      (status.ecg.notch ? `, ${status.ecg.notch} Hz notch` : "")
    : "as set in configs/ecg.yaml";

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
        <div className="segmented" role="group" aria-label="Signal shown">
          <button type="button" aria-pressed={shown === "clean"} onClick={() => choose("clean")}>
            Filtered
          </button>
          <button type="button" aria-pressed={shown === "raw"} onClick={() => choose("raw")}>
            Raw
          </button>
        </div>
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

      {hubUp && <RecordingPanel electrodes={ELECTRODES} canRecord={status.connected} />}

      <p className="muted channels-lead">
        All eight inputs of the PiEEG-8, {shown === "clean" ? `filtered (${filters})` : "raw, as they leave the board"}.
        Each is one sticker against RA on REF, labelled as on the Placement tab. The numbers are
        from the last 2 seconds: <b>offset</b> is the raw signal's mean, <b>RMS</b> the size of the
        filtered signal (heartbeat and noise together), <b>hum</b> the {status?.ecg.notch ?? 50} Hz mains in the raw signal.
      </p>

      {Array.from({ length: CHANNELS }, (_, ch) => {
        const check = checks?.[ch];
        const verdict = !check ? null : check.rms < FLAT_UV ? "flat" : check.hum > HUM_UV ? "hum" : "ok";
        return (
          <section key={ch} className="channel">
            <div className="channel-head">
              <h2>
                Channel {ch + 1} <span className="muted">· {STICKERS[ch]}</span>
              </h2>
              <span className="channel-check">
                {check ? (
                  <>
                    <span>offset {formatOffset(check.offset)}</span>
                    <span>RMS {check.rms.toFixed(0)} µV</span>
                    <span>hum {check.hum.toFixed(1)} µV</span>
                  </>
                ) : (
                  <span className="muted">checking…</span>
                )}
                {verdict && (
                  <span className={`badge ${verdict}`}>
                    {verdict === "ok" ? "Signal" : verdict === "flat" ? "Flat: nothing connected?" : "Much hum: check contact"}
                  </span>
                )}
              </span>
            </div>
            <LiveTrace
              ref={(handle) => {
                traces.current[ch] = handle;
              }}
              windowSeconds={WINDOW_S}
              height={120}
              unit="µV"
              colorVar={shown === "clean" ? "--trace" : "--trace-raw"}
            />
          </section>
        );
      })}
    </>
  );
}

function formatOffset(uv: number) {
  return Math.abs(uv) >= 1000 ? `${(uv / 1000).toFixed(1)} mV` : `${uv.toFixed(0)} µV`;
}

function Light({ on, label }: { on: boolean; label: string }) {
  return (
    <span className="light">
      <span className={on ? "dot on" : "dot"} aria-hidden="true" />
      {label}
    </span>
  );
}
