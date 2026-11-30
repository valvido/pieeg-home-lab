import { useEffect, useRef, useState } from "react";
import { LineChart } from "./charts";
import type { TestKind, TestResult, TestState } from "./types";

const TESTS: { kind: TestKind; name: string; minutes: string; what: string }[] = [
  {
    kind: "resting", name: "Resting check", minutes: "3 min",
    what: "Sit or lie still and breathe normally. Gives resting heart rate and RMSSD, and becomes the baseline of the "
      + "stress score. Lying, right after waking, every morning: the most meaningful HRV trend there is.",
  },
  {
    kind: "orthostatic", name: "Stand-up test", minutes: "5½ min",
    what: "2½ minutes lying, then stand up when told and stand still for 3 minutes. Shows how far the heart rate "
      + "jumps and settles: how the nervous system adapts to standing.",
  },
  {
    kind: "recovery", name: "Heart rate recovery", minutes: "2 min",
    what: "Press start the moment you stop exercising, then stand or walk slowly. How far the heart rate falls in "
      + "the first minute is a standard measure of fitness.",
  },
];

type Props = {
  running: TestState | null;
  results: Partial<Record<TestKind, TestResult>>;
  canStart: boolean;
};

/** The guided tests of the monitor (packages/ecg/src/ecg/protocols.py) and their history. */
export function TestsPanel({ running, results, canStart }: Props) {
  const [posture, setPosture] = useState<"lying" | "sitting">("lying");
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<TestResult[]>([]);
  const resultsKey = Object.values(results).map((r) => r?.at ?? "").join("|");

  useEffect(() => {
    fetch("/monitor/history")
      .then((r) => (r.ok ? r.json() : []))
      .then(setHistory)
      .catch(() => setHistory([]));
  }, [resultsKey]);

  useCue(running);

  const start = async (kind: TestKind) => {
    setError(null);
    const response = await fetch("/monitor/tests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(kind === "recovery" ? { kind } : { kind, posture: kind === "orthostatic" ? "lying" : posture }),
    }).catch(() => null);
    if (!response?.ok) setError((await response?.json().catch(() => null))?.detail ?? "The hub did not answer.");
  };
  const cancel = () => fetch("/monitor/tests", { method: "DELETE" });

  const resting = history.filter((r) => r.kind === "resting" && r.ok && r.at);
  const days = resting.map((r) => [new Date(r.at!).getTime() / 86400000, r] as const);

  return (
    <section className="tests">
      <h2>Guided tests</h2>
      <p className="muted">They run in the hub: closing the page does not stop them. Keep the stickers still.</p>

      {running ? (
        <div className={`test-running phase-${running.phase}`} role="status" aria-live="polite">
          <div className="test-instruction">{running.instruction}</div>
          <div className="test-progress" aria-hidden="true">
            <div style={{ width: `${Math.min(100, (100 * running.elapsed_s) / running.total_s)}%` }} />
          </div>
          <div className="test-meta">
            <span>{TESTS.find((t) => t.kind === running.kind)?.name}</span>
            <span>{formatSeconds(running.remaining_s)} left</span>
            <button type="button" className="button" onClick={cancel}>Cancel</button>
          </div>
        </div>
      ) : (
        <div className="test-cards">
          {TESTS.map((t) => (
            <div key={t.kind} className="test-card">
              <h3>{t.name} <span className="muted">· {t.minutes}</span></h3>
              <p>{t.what}</p>
              <div className="test-actions">
                {t.kind === "resting" && (
                  <div className="segmented" role="group" aria-label="Posture">
                    <button type="button" aria-pressed={posture === "lying"} onClick={() => setPosture("lying")}>Lying</button>
                    <button type="button" aria-pressed={posture === "sitting"} onClick={() => setPosture("sitting")}>Sitting</button>
                  </div>
                )}
                <button type="button" className="button" disabled={!canStart} onClick={() => start(t.kind)}>
                  {t.kind === "recovery" ? "I just stopped exercising" : "Start"}
                </button>
              </div>
              {results[t.kind] && <ResultView result={results[t.kind]!} />}
            </div>
          ))}
        </div>
      )}
      {error && <p className="hint">{error}</p>}

      {resting.length >= 2 && (
        <div className="test-history">
          <h3>Resting checks over time</h3>
          <div className="grid-2">
            <div>
              <div className="chart-title">RMSSD, ms</div>
              <LineChart label="RMSSD of each resting check" data={days.map(([d, r]) => [d, r.rmssd_ms as number])} height={130}
                xFormat={(d) => new Date(d * 86400000).toLocaleDateString(undefined, { day: "numeric", month: "short" })}
                describe={(d, y) => `${new Date(d * 86400000).toLocaleString()}: ${y} ms`} colorVar="--ecg" />
            </div>
            <div>
              <div className="chart-title">Resting heart rate, per minute</div>
              <LineChart label="Heart rate of each resting check" data={days.map(([d, r]) => [d, r.hr as number])} height={130}
                xFormat={(d) => new Date(d * 86400000).toLocaleDateString(undefined, { day: "numeric", month: "short" })}
                describe={(d, y) => `${new Date(d * 86400000).toLocaleString()}: ${y} per min`} colorVar="--trace-raw" />
            </div>
          </div>
          <p className="muted">
            Compare like with like: same time of day, same posture. A drop in RMSSD over several mornings often comes
            with poor sleep, illness, alcohol or hard training.
          </p>
        </div>
      )}

      {history.length > 0 && (
        <details className="test-table">
          <summary>All results ({history.length})</summary>
          <table className="recording-list">
            <thead>
              <tr><th>When</th><th>Test</th><th>Result</th></tr>
            </thead>
            <tbody>
              {[...history].reverse().map((r, i) => (
                <tr key={i}>
                  <td>{r.at ? new Date(r.at).toLocaleString() : ""}</td>
                  <td>{TESTS.find((t) => t.kind === r.kind)?.name}{r.posture ? `, ${r.posture}` : ""}</td>
                  <td>{r.ok ? summarise(r) : r.notes[0]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </section>
  );
}

function ResultView({ result }: { result: TestResult }) {
  return (
    <div className="test-result">
      <div className="muted">Last: {result.at ? new Date(result.at).toLocaleString() : "just now"}</div>
      <div>{result.ok ? summarise(result) : "Not usable."}</div>
      {result.notes.map((n) => <div key={n} className="muted">{n}</div>)}
    </div>
  );
}

function summarise(r: TestResult) {
  const v = (k: string, digits = 0) => (typeof r[k] === "number" ? (r[k] as number).toFixed(digits) : "–");
  if (r.kind === "resting") return `HR ${v("hr")} per min, RMSSD ${v("rmssd_ms")} ms, breathing ${v("breathing")} per min`;
  if (r.kind === "orthostatic")
    return `lying ${v("lying_hr")}, peak ${v("peak_hr")} (+${v("rise_bpm")}), after 3 min ${v("standing_hr")} (+${v("sustained_rise_bpm")}) per min, 30:15 ratio ${v("ratio_30_15", 2)}`;
  return `from ${v("peak_hr")} to ${v("hr_60s")} per min in the first minute: HRR ${v("hrr_60_bpm")}, after 2 min ${v("hrr_120_bpm")}`;
}

function formatSeconds(s: number) {
  const m = Math.floor(s / 60);
  return `${m}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
}

/** A short beep when a test asks you to act (stand up) and when it ends: the screen may be far away. */
function useCue(running: TestState | null) {
  const last = useRef<string | null>(null);
  const key = running ? `${running.kind}:${running.phase}` : null;
  useEffect(() => {
    const before = last.current;
    last.current = key;
    if (before === null && key === null) return;
    const act = key?.endsWith(":stand") || (before !== null && key === null);
    if (!act || before === key) return;
    try {
      const ctx = new AudioContext();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = 880;
      gain.gain.setValueAtTime(0.15, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4);
      osc.connect(gain).connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.4);
      osc.onended = () => ctx.close();
    } catch {
      // no audio: the instruction on the page is enough
    }
  }, [key]);
}
