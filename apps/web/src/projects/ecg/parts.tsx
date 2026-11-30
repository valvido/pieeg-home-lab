import type { ReactNode } from "react";
import type { HubStatus } from "../../lib/api";

/** Small pieces the ECG pages share. */

export function Light({ on, label }: { on: boolean; label: string }) {
  return (
    <span className="light">
      <span className={on ? "dot on" : "dot"} aria-hidden="true" />
      {label}
    </span>
  );
}

/** Hub and PiEEG connection, with what to do when one is missing. */
export function Connection({ status, streaming }: { status: HubStatus | null; streaming: boolean }) {
  const hubUp = streaming && status !== null;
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
    </>
  );
}

export function Tile({ label, value, unit, note }: { label: string; value: ReactNode; unit?: string; note?: string }) {
  return (
    <div className="tile">
      <span className="tile-label">{label}</span>
      <span className="tile-value">
        {value}
        {unit && value !== "–" && <span className="tile-unit"> {unit}</span>}
      </span>
      {note && <span className="tile-note muted">{note}</span>}
    </div>
  );
}

export type Finding = { tone: "ok" | "note" | "warn"; text: ReactNode };

export function Findings({ items }: { items: Finding[] }) {
  return (
    <ul className="findings">
      {items.map((f, i) => (
        <li key={i} className={f.tone}>
          {f.text}
        </li>
      ))}
    </ul>
  );
}

/** The filters as a clinical style label: "0.5–40 Hz ~50 Hz". */
export function filterLabel(status: HubStatus | null): string {
  if (!status) return "";
  const [low, high] = status.ecg.bandpass;
  return `${low}–${high} Hz${status.ecg.notch ? ` ~${status.ecg.notch} Hz` : ""}`;
}
