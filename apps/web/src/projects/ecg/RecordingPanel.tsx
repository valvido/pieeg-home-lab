import { useCallback, useEffect, useState } from "react";
import { Circle, Download, Square, Trash2 } from "lucide-react";

/** One entry of GET /sessions (apps/hub/src/hub/sessions.py). */
type Session = {
  id: string;
  kind: string;
  label: string;
  status: "recording" | "complete" | "incomplete" | "interrupted";
  start_time: string | null;
  duration_s: number;
  missing_samples: number;
  end_reason: string | null;
  n_channels: number | null;
};

const KIND_NAMES: Record<string, string> = { free: "Recording", resting: "Resting ECG", holter: "Holter" };

/**
 * Record / Stop for every channel of the board, and the recordings made so far. The hub
 * writes them to recordings/ecg/ on this computer; each can be downloaded as a CSV.
 */
export function RecordingPanel({ electrodes, canRecord }: { electrodes: Record<string, string>; canRecord: boolean }) {
  const [sessions, setSessions] = useState<Session[] | null>(null);
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch("/sessions");
      setSessions(response.ok ? ((await response.json()) as Session[]) : null);
    } catch {
      setSessions(null);
    }
  }, []);

  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, 1000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const send = async (url: string, init: RequestInit) => {
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(url, init);
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        setError(typeof body?.detail === "string" ? body.detail : `The hub answered ${response.status}.`);
      }
    } catch {
      setError("The hub is not reachable.");
    } finally {
      setBusy(false);
      refresh();
    }
  };

  const start = () =>
    send("/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "free", label, electrodes }),
    });
  const stop = (id: string) => send(`/sessions/${id}/stop`, { method: "POST" });
  const remove = (s: Session) => {
    if (window.confirm(`Delete the recording "${s.label || s.id}" from this computer? This cannot be undone.`)) {
      send(`/sessions/${s.id}`, { method: "DELETE" });
    }
  };

  const active = sessions?.find((s) => s.status === "recording");

  return (
    <section className="recording">
      <div className="recording-bar">
        {active ? (
          <>
            <span className="recording-live">
              <span className="rec-dot" aria-hidden="true" />
              Recording {active.label && <b>{active.label}</b>} · {clock(active.duration_s)}
              {active.missing_samples > 0 && <span className="muted"> · {active.missing_samples} samples lost</span>}
            </span>
            <button type="button" className="button" onClick={() => stop(active.id)} disabled={busy}>
              <Square size={14} aria-hidden="true" /> Stop
            </button>
          </>
        ) : (
          <>
            <input
              className="recording-label"
              type="text"
              placeholder="Label, e.g. first screening"
              maxLength={60}
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              aria-label="Label of the recording"
            />
            <button type="button" className="button record" onClick={start} disabled={busy || !canRecord}>
              <Circle size={12} fill="currentColor" aria-hidden="true" /> Record all channels
            </button>
          </>
        )}
      </div>
      {error && <p className="hint">{error}</p>}
      <p className="muted">
        Saves all eight channels unfiltered, until you press Stop, to <code>recordings/ecg/</code> in the
        repository, with the sticker layout of the Placement tab.
      </p>

      {sessions && sessions.length > 0 && (
        <table className="recording-list">
          <thead>
            <tr>
              <th>Started</th>
              <th>Label</th>
              <th>Length</th>
              <th>Channels</th>
              <th>Status</th>
              <th aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {sessions.map((s) => (
              <tr key={s.id}>
                <td>{s.start_time ? new Date(s.start_time).toLocaleString() : "–"}</td>
                <td>
                  {s.label || <span className="muted">{KIND_NAMES[s.kind] ?? s.kind}</span>}
                  {s.label && <span className="muted"> · {KIND_NAMES[s.kind] ?? s.kind}</span>}
                </td>
                <td>{clock(s.duration_s)}</td>
                <td>{s.n_channels ?? 1}</td>
                <td title={s.end_reason ?? undefined}>
                  {s.status}
                  {s.missing_samples > 0 && <span className="muted"> · {s.missing_samples} lost</span>}
                </td>
                <td>
                  <div className="recording-actions">
                    <a className="button" href={`/sessions/${s.id}/csv`} download>
                      <Download size={14} aria-hidden="true" /> CSV
                    </a>
                    <button
                      type="button"
                      className="button"
                      onClick={() => remove(s)}
                      disabled={busy || s.status === "recording"}
                      aria-label={`Delete ${s.label || s.id}`}
                    >
                      <Trash2 size={14} aria-hidden="true" />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function clock(seconds: number) {
  const s = Math.floor(seconds);
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(h ? 2 : 1, "0");
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
