import { useEffect, useRef, useState } from "react";
import { FileText, Play, Square, Trash2 } from "lucide-react";
import { LiveTrace } from "../../components/LiveTrace";
import {
  type HubStatus,
  KIND_IN_TEXT,
  type Kind,
  type SessionSummary,
  api,
  dateTime,
  duration,
  kindOf,
  num,
  useFetch,
} from "../../lib/api";
import { Connection, Tile } from "./parts";
import { useEcgStream } from "./useEcgStream";

const SETUP: Record<Kind, { intro: string[]; lengths: [number, string][]; usual: number }> = {
  resting: {
    intro: [
      "Like the ECG at the doctor's: lie on your back, arms beside you, and stay still and quiet for the whole recording. Don't talk.",
      "Rest for a minute or two before you start, so the heart rate has settled.",
      "When it ends, the report opens by itself: heart rate, rhythm, variability, the average beat and a 10 s strip on ECG paper.",
    ],
    lengths: [[120, "2 min"], [300, "5 min"], [600, "10 min"]],
    usual: 300,
  },
  holter: {
    intro: [
      "Like the Holter a doctor gives you: keep the electrodes on and go about your day. Tape the cables down so they don't pull; movement shows as noise, and the analysis leaves noisy stretches out.",
      "The recording runs in the hub on this laptop. Keep the laptop on and awake (lid open, sleep off) and within WiFi range of the Pi. Gaps are noted and left out, not filled in.",
      "The power bank has to last the whole recording. You can open the report so far at any time.",
    ],
    lengths: [[3600, "1 h"], [8 * 3600, "8 h"], [24 * 3600, "24 h"], [48 * 3600, "48 h"]],
    usual: 24 * 3600,
  },
};

type Props = { kind: Kind; status: HubStatus | null; refreshStatus: () => void };

export function RecordPage({ kind, status, refreshStatus }: Props) {
  const setup = SETUP[kind];
  const active = status?.recording ?? null;
  const sessions = useFetch<SessionSummary[]>("/sessions", 5000);
  const [seconds, setSeconds] = useState(setup.usual);
  const [label, setLabel] = useState("");
  const [safe, setSafe] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // When the recording this page shows ends (planned end or Stop), open its report.
  const watching = useRef<string | null>(null);
  const reloadSessions = sessions.reload;
  useEffect(() => {
    if (status === null) return;   // hub not reachable: nothing is known
    if (watching.current && active !== watching.current) {
      const done = watching.current;
      watching.current = null;
      reloadSessions();
      location.hash = `#/ecg/report/${done}`;
    } else if (active && kindOf(active) === kind) {
      watching.current = active;
    }
  }, [active, kind, status, reloadSessions]);

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      await api("/sessions", { method: "POST", body: JSON.stringify({ kind, label, seconds }) });
      refreshStatus();
      sessions.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const mine = (sessions.data ?? []).filter((s) => s.kind === kind && s.status !== "recording");
  const canStart = status?.connected && !active && safe && !busy;
  let blocked = "";
  if (!status) blocked = "The hub is not reachable.";
  else if (!status.connected) blocked = "The PiEEG is not connected.";
  else if (active) blocked = "";
  else if (!safe) blocked = "Tick the safety check first.";

  return (
    <>
      {active && kindOf(active) === kind ? (
        <Running id={active} kind={kind} status={status} onStopped={refreshStatus} />
      ) : (
        <>
          <section className="setup">
            <h2>New {KIND_IN_TEXT[kind]} recording</h2>
            {setup.intro.map((p) => (
              <p key={p}>{p}</p>
            ))}
            <p className="muted">
              Electrodes, as in docs/missions.md: E1 (channel {status?.ecg.channel ?? 1}) on the left wrist, Ref on the
              right wrist, Bias on the left ankle. Never on anyone with a pacemaker or other implant.
            </p>

            <div className="form">
              <fieldset>
                <legend>Length</legend>
                <div className="choices">
                  {setup.lengths.map(([s, text]) => (
                    <label key={s} className={seconds === s ? "choice on" : "choice"}>
                      <input type="radio" name="length" checked={seconds === s} onChange={() => setSeconds(s)} />
                      {text}
                    </label>
                  ))}
                </div>
              </fieldset>
              <label className="field">
                <span>Label (optional)</span>
                <input
                  value={label}
                  maxLength={60}
                  placeholder={kind === "resting" ? "after lunch" : "workday"}
                  onChange={(e) => setLabel(e.target.value)}
                />
              </label>
              <label className="check">
                <input type="checkbox" checked={safe} onChange={(e) => setSafe(e.target.checked)} />
                The Pi runs on the power bank only: no charger, no cable to anything on the mains (docs/safety.md).
              </label>
              <div className="actions">
                <button className="primary" disabled={!canStart} onClick={start}>
                  <Play size={16} aria-hidden="true" /> Start recording
                </button>
                {blocked && <span className="muted">{blocked}</span>}
              </div>
              {error && <p className="hint warn">{error}</p>}
            </div>
          </section>
          {active && (
            <p className="hint">
              A {KIND_IN_TEXT[kindOf(active) ?? "holter"]} recording is running. One recording at a time:{" "}
              <a href={`#/ecg/${kindOf(active)}`}>open it</a> to stop it.
            </p>
          )}
        </>
      )}

      <section>
        <h2>Earlier {KIND_IN_TEXT[kind]} recordings</h2>
        {sessions.error && <p className="muted">Could not load the list: {sessions.error}</p>}
        {sessions.data && mine.length === 0 && <p className="muted">None yet.</p>}
        {mine.length > 0 && <SessionTable sessions={mine} onDeleted={sessions.reload} />}
      </section>
    </>
  );
}

function Running({ id, kind, status, onStopped }: { id: string; kind: Kind; status: HubStatus | null; onStopped: () => void }) {
  const { clean, stats, state } = useEcgStream();
  const meta = useFetch<SessionSummary>(`/sessions/${id}`, 2000);
  const [stopping, setStopping] = useState(false);
  const done = meta.data?.duration_s ?? 0;
  const planned = meta.data?.planned_duration_s ?? 1;

  const stop = async () => {
    if (kind === "holter" && !window.confirm("Stop the Holter recording now? What was recorded so far is kept.")) return;
    setStopping(true);
    try {
      await api(`/sessions/${id}/stop`, { method: "POST" });
    } finally {
      onStopped();
    }
  };

  return (
    <section className="running">
      <h2>
        <span className="rec" aria-hidden="true" /> Recording {KIND_IN_TEXT[kind]}
        {meta.data?.label ? `: ${meta.data.label}` : ""}
      </h2>
      <Connection status={status} streaming={state === "open"} />
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={planned} aria-valuenow={done}>
        <span style={{ width: `${Math.min(100, (100 * done) / planned)}%` }} />
      </div>
      <p className="muted">
        {duration(done)} of {duration(planned)}, {duration(Math.max(0, planned - done))} to go
        {meta.data?.missing_samples ? `. ${duration(meta.data.missing_samples / (meta.data.sample_rate_hz ?? 250))} missing so far (connection gaps)` : ""}
      </p>
      <div className="tiles">
        <Tile label="Heart rate now" value={num(stats?.hr)} unit="bpm" />
        <Tile label="Last minute" value={num(stats?.hr_minute)} unit="bpm" />
        <Tile label="Beats found" value={stats?.beats ?? "–"} note="since the hub started" />
      </div>
      {kind === "resting" && <p>Lie still and breathe normally. The report opens when the time is up.</p>}
      <LiveTrace ref={clean} windowSeconds={8} height={220} unit="µV" colorVar="--trace" />
      <div className="actions">
        <button onClick={stop} disabled={stopping}>
          <Square size={16} aria-hidden="true" /> Stop
        </button>
        {kind === "holter" && (
          <a className="button" href={`#/ecg/report/${id}`}>
            <FileText size={16} aria-hidden="true" /> Report so far
          </a>
        )}
      </div>
    </section>
  );
}

function SessionTable({ sessions, onDeleted }: { sessions: SessionSummary[]; onDeleted: () => void }) {
  const remove = async (s: SessionSummary) => {
    if (!window.confirm(`Delete the recording from ${dateTime(s.start_time)}? Its data and report are removed from recordings/ecg/.`)) return;
    try {
      await api(`/sessions/${s.id}`, { method: "DELETE" });
    } catch (e) {
      window.alert(e instanceof Error ? e.message : String(e));
    }
    onDeleted();
  };

  return (
    <table className="table">
      <thead>
        <tr>
          <th>Started</th>
          <th>Label</th>
          <th>Length</th>
          <th>Heart rate</th>
          <th>Status</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {sessions.map((s) => (
          <tr key={s.id}>
            <td>{dateTime(s.start_time)}</td>
            <td>{s.label || <span className="muted">–</span>}</td>
            <td>{duration(s.duration_s)}</td>
            <td>
              {s.summary?.hr_mean != null ? (
                <>
                  {num(s.summary.hr_mean)} bpm{" "}
                  <span className="muted">
                    ({num(s.summary.hr_min)}–{num(s.summary.hr_max)})
                  </span>
                </>
              ) : (
                <span className="muted">open to analyse</span>
              )}
            </td>
            <td>
              <span className={`badge ${s.status}`} title={s.end_reason ?? ""}>
                {s.status}
              </span>
            </td>
            <td>
              <div className="row-actions">
                <a href={`#/ecg/report/${s.id}`}>Report</a>
                <button className="icon" onClick={() => remove(s)} aria-label="Delete" title="Delete">
                  <Trash2 size={16} aria-hidden="true" />
                </button>
              </div>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
