import type { ReactNode } from "react";
import type { StreamState } from "../../../lib/useStream";
import type { HubStatus } from "./useLiveVcg";
import { BEHIND_S } from "./vcg";

/** The lights of the hub and the PiEEG, as on the other ECG tabs, and the hints below them. */
export function StatusBar({ stream, status, children }: { stream: StreamState; status: HubStatus | null; children?: ReactNode }) {
  const hubUp = stream === "open" && status !== null;
  const simulated = !!(status?.server?.simulated || status?.server?.mock);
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
        {hubUp && simulated && <span className="badge sim">Simulated signal</span>}
        <span className="muted heart3d-behind">{BEHIND_S.toFixed(1)} s behind live</span>
        {children}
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

function Light({ on, label }: { on: boolean; label: string }) {
  return (
    <span className="light">
      <span className={on ? "dot on" : "dot"} aria-hidden="true" />
      {label}
    </span>
  );
}

/** The two ways to play: the live signal, or the average beat slowed down. */
export type PlayMode = "live" | "slow";
export const SLOWER = 4;

export function PlayToggle({ mode, onChange, slower = SLOWER }: { mode: PlayMode; onChange: (mode: PlayMode) => void; slower?: number }) {
  return (
    <div className="segmented" role="group" aria-label="What is played">
      <button type="button" aria-pressed={mode === "live"} onClick={() => onChange("live")}>
        Live
      </button>
      <button type="button" aria-pressed={mode === "slow"} onClick={() => onChange("slow")}>
        Average beat, {slower}× slower
      </button>
    </div>
  );
}
