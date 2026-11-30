import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { LiveTrace, type LiveTraceHandle } from "../../../components/LiveTrace";
import { useStream } from "../../../lib/useStream";
import { AxisDial, Gauge, KindLegend, LineChart, Poincare, Stat, Tachogram } from "./charts";
import { TestsPanel } from "./TestsPanel";
import { TwelveLead } from "./TwelveLead";
import { LEADS, type BeatGroup, type Finding, type Lead, type MonitorMessage, type Pacing, type Report, type Summary } from "./types";

type HubStatus = { pieeg: string; connected: boolean; last_error: string | null; error: string | null };

const STRIP_S = 10;

/**
 * The 12 lead monitor: everything the hub reads from the eight channels, live.
 * Data: /stream/monitor (apps/hub/src/hub/main.py), computed in packages/ecg/src/ecg/monitor.py.
 */
export function MonitorPage() {
  const strip = useRef<LiveTraceHandle>(null);
  const stripLead = useRef<Lead>("II");
  const [lead, setLead] = useState<Lead>("II");
  const [summary, setSummary] = useState<Summary | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [status, setStatus] = useState<HubStatus | null>(null);
  const [group, setGroup] = useState<BeatGroup | null>(null);   // which average beat: null = the main one

  const onMessage = useCallback((m: MonitorMessage) => {
    if (m.type !== "monitor") return;
    if (m.leads && m.n.length) {
      if (m.reset) strip.current?.gap();
      strip.current?.push(m.n.map((n) => n / m.fs), m.leads[stripLead.current]);
    }
    if (m.summary) setSummary(m.summary);
    if (m.report) setReport(m.report);
  }, []);
  const stream = useStream<MonitorMessage>("/stream/monitor", onMessage);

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

  const chooseLead = (next: Lead) => {
    stripLead.current = next;
    setLead(next);
    strip.current?.clear();
  };

  const hubUp = stream === "open" && status !== null;
  const s = summary;
  const live = s?.signal === "ok";
  const pacing: Pacing | null = s?.pacing ?? null;
  const paced = !!pacing?.paced;
  const groups = report?.groups ?? {};
  const shownGroup: BeatGroup | null = group && groups[group] ? group : report?.primary ?? null;
  const shown: Report | null = report?.ok && shownGroup && groups[shownGroup]
    ? { ...report, ...groups[shownGroup]!, beats_used: groups[shownGroup]!.beats_used } : report;
  const kinds = paced ? ["N", "S", "V", "X", "P", "F"] : ["N", "S", "V", "X"];

  return (
    <>
      <div className="status">
        <Light on={hubUp} label={hubUp ? "Hub connected" : "Hub not reachable"} />
        <Light on={hubUp && !!status?.connected} label={!hubUp ? "PiEEG unknown" : status?.connected ? "PiEEG streaming" : "PiEEG not connected"} />
        <Light on={live} label={!s ? "Waiting for beats" : s.signal === "ok" ? "Heartbeat found" : s.signal === "lost" ? "Heartbeat lost" : "Waiting for beats"} />
        {s && (
          <span className="stickers" aria-label="Sticker check">
            {s.stickers.map((name, k) => (
              <span key={name} className={s.channels_ok[k] ? "sticker ok" : "sticker bad"} title={s.channels_ok[k] ? `${name}: signal` : `${name}: no usable signal`}>
                {name}
              </span>
            ))}
          </span>
        )}
      </div>

      {!hubUp && (
        <p className="hint">
          Start the hub in a terminal at the repository root: <code>uv run hub</code>, or{" "}
          <code>uv run hub --pieeg-host localhost</code> with <code>uv run pieeg-simulate --signal ecg</code>.
        </p>
      )}
      {status?.error && <p className="hint">Pipeline error: {status.error}</p>}

      {/* ---- the numbers at a glance */}
      <div className="vitals">
        <Stat label="Heart rate" value={s?.hr?.toFixed(0)} unit="/min"
          sub={s?.hr_minute ? `${s.hr_minute.toFixed(0)} over the last minute` : "last 10 s"} tone="tone-heart" />
        <Stat label="Breathing" value={s?.breathing.rate?.toFixed(0)} unit="/min"
          sub={s?.breathing.clarity != null ? clarityWords(s.breathing.clarity) : "from the ECG, needs a minute"} />
        <Stat label="HRV (RMSSD)" value={paced && s?.hrv.rmssd_ms == null ? "Off" : s?.hrv.rmssd_ms?.toFixed(0)} unit="ms"
          sub={s?.hrv.basis === "atria" ? "from your P waves (sinus node)" : paced ? (s?.hrv.rmssd_ms == null ? "paced rhythm: not meaningful" : "own beats only")
            : s?.hrv.sdnn_ms != null ? `SDNN ${s.hrv.sdnn_ms.toFixed(0)} ms` : "needs 20 clean beats"} />
        <Stat label="State" value={s?.state.paced_off ? "Off" : s?.state.available ? levelWord(s.state.level) : null}
          sub={s?.state.paced_off ? "the pacemaker sets the rate" : s?.state.available
            ? (s.state.reliable ? (s.state.basis === "atria" ? "from your P waves, against your baseline" : "against your baseline") : "uncertain, see below")
            : "no baseline yet"} />
        <Stat label="Rhythm" value={rhythmWord(report, s)}
          sub={s ? `${s.rhythm.counts.V + s.rhythm.counts.S} extra beat(s) in the last minute` : ""} />
        {paced && (
          <>
            <Stat label="Paced" value={pacing?.paced_share != null ? Math.round(pacing.paced_share * 100) : null} unit="%"
              sub={`${pacing?.own_beats ?? 0} own, ${pacing?.fusion_beats ?? 0} fusion in the last minute`} tone="tone-heart" />
            <Stat label="Lower rate" value={pacing?.lower_rate?.toFixed(0)} unit="/min"
              sub={pacing?.source === "profile" && pacing.profile?.lower_rate ? "from your profile" : pacing?.lower_rate ? "from your ECG" : "enter it under Pacemaker"} />
            <Stat label="Atrial rate" value={pacing?.af ? "Fibrillation" : pacing?.atrial_rate?.toFixed(0)} unit={pacing?.af ? undefined : "/min"}
              sub={avWords(pacing)} />
          </>
        )}
      </div>

      {/* ---- rhythm strip */}
      <section>
        <div className="section-head">
          <h2>Rhythm strip</h2>
          <label className="muted">
            Lead{" "}
            <select value={lead} onChange={(e) => chooseLead(e.target.value as Lead)}>
              {LEADS.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          </label>
        </div>
        <LiveTrace ref={strip} windowSeconds={STRIP_S} height={200} unit="µV" colorVar="--trace" />
      </section>

      <div className="grid-2">
        {/* ---- stress */}
        <section>
          <h2>Stress and calm</h2>
          <p className="muted">
            {s?.state.basis === "atria"
              ? "Your sinus node, read from the P waves, against a baseline of the same: its rate up and RMSSD down means more activated. The AV block keeps it from the ventricles, but not from your nervous system."
              : "The last minute against your baseline: heart rate up and RMSSD down means more activated."}
            {s?.baseline && ` Baseline: ${s.baseline.source === "provisional" ? "the first calm 3 minutes of this session (provisional)" : `resting check${s.baseline.posture ? `, ${s.baseline.posture}` : ""}${s.baseline.at ? `, ${new Date(s.baseline.at).toLocaleString()}` : ""}`}, HR ${s.baseline.hr.toFixed(0)}, RMSSD ${s.baseline.rmssd_ms.toFixed(0)} ms.`}
          </p>
          {!s?.state.paced_off && <Gauge score={s?.state.score ?? null} muted={!s?.state.reliable} />}
          {s?.state.available && (
            <div className="deltas">
              <span>Heart rate <b>{signed(s.state.hr_delta)}</b> /min</span>
              <span>RMSSD <b>{signed(s.state.rmssd_change_pct)} %</b></span>
            </div>
          )}
          {s?.state.notes.map((n) => <p key={n} className="note"><Info size={14} aria-hidden="true" /> {n}</p>)}
          {s && s.trend.filter((p) => p.score !== null).length > 1 && (
            <>
              <div className="chart-title">Score, last {Math.round((s.trend[s.trend.length - 1].t - s.trend[0].t) / 60) || 1} min</div>
              <LineChart label="Stress score over time" height={110} yDomain={[-3, 3]}
                data={s.trend.map((p) => [(p.t - s.trend[s.trend.length - 1].t) / 60, p.score])}
                xFormat={(x) => (x === 0 ? "now" : `${Number(x.toFixed(1))} min`)} yFormat={(y) => (y > 0 ? `+${y}` : String(y))}
                describe={(x, y) => `${(-x).toFixed(1)} min ago: ${y.toFixed(1)}`} colorVar="--ink" />
            </>
          )}
        </section>

        {/* ---- breathing */}
        <section>
          <h2>Breathing</h2>
          <p className="muted">
            Read from the ECG: the heart rate, the size and the direction of the QRS all swing with each breath.
            {s && Object.keys(s.breathing.by_method).length > 0 &&
              ` Each alone: ${Object.entries(s.breathing.by_method).map(([k, v]) => `${methodName(k)} ${v.toFixed(0)}`).join(", ")} per min.`}
          </p>
          {s && s.breathing.wave.length > 0 && (
            <LineChart label="Breathing curve from the ECG, last minute" height={110} yDomain={[-1.1, 1.1]}
              data={s.breathing.wave.map((v, i) => [(i - s.breathing.wave.length + 1) / s.breathing.wave_hz, v])}
              xFormat={(x) => (Math.abs(x) < 1 ? "now" : `${x.toFixed(0)} s`)} yFormat={() => ""}
              describe={(x) => `${(-x).toFixed(0)} s ago`} colorVar="--eeg" />
          )}
          {s?.breathing.paced_note && s.breathing.resonance == null ? (
            <p className="note"><Info size={14} aria-hidden="true" /> {s.breathing.paced_note} The breathing pacer is hidden for the same reason.</p>
          ) : (
            <>
              <div className="deltas">
                <span>Heart rate swing with the breath <b>{s?.breathing.rsa_bpm?.toFixed(1) ?? "–"}</b> /min</span>
                <span>Resonance <b>{s?.breathing.resonance != null ? `${Math.round(s.breathing.resonance * 100)} %` : "–"}</b></span>
              </div>
              <Pacer resonance={s?.breathing.resonance ?? null} />
              {s?.breathing.paced_note && <p className="note"><Info size={14} aria-hidden="true" /> {s.breathing.paced_note}</p>}
            </>
          )}
        </section>
      </div>

      {/* ---- HRV */}
      <section>
        <h2>Heart rate variability</h2>
        <p className="muted">From normal-to-normal beats only: extra beats and noise are left out, as in a Holter report.</p>
        {s?.hrv.note && <p className="note"><Info size={14} aria-hidden="true" /> {s.hrv.note}</p>}
        <div className="numbers">
          <Num label="Mean NN" v={s?.hrv.mean_nn_ms} unit="ms" />
          <Num label="SDNN" v={s?.hrv.sdnn_ms} unit="ms" hint="All variability in the last minute" />
          <Num label="RMSSD" v={s?.hrv.rmssd_ms} unit="ms" hint="Beat to beat change: the vagal, calming part" />
          <Num label="pNN50" v={s?.hrv.pnn50} unit="%" />
          <Num label="SD1 / SD2" v={s?.hrv.sd1_ms != null && s.hrv.sd2_ms != null ? `${s.hrv.sd1_ms.toFixed(0)} / ${s.hrv.sd2_ms.toFixed(0)}` : null} unit="ms" />
          <Num label="LF" v={s?.hrv.lf_ms2} unit="ms²" hint="0.04 to 0.15 Hz, needs 2 minutes" />
          <Num label="HF" v={s?.hrv.hf_ms2} unit="ms²" hint="0.15 to 0.4 Hz: breathing related" />
          <Num label="LF/HF" v={s?.hrv.lf_hf} hint="Shown for completeness: it is not a stress index" />
        </div>
        <div className="hrv-charts">
          <div>
            <div className="chart-title">Beat to beat intervals, last 2 minutes</div>
            {s && <Tachogram t={s.tachogram.t} rr={s.tachogram.rr_ms} kind={s.tachogram.kind}
              floorMs={paced && pacing?.lower_rate_interval_s ? pacing.lower_rate_interval_s * 1000 : null} />}
            <KindLegend kinds={kinds} />
          </div>
          <div>
            <div className="chart-title">Poincaré plot</div>
            {s && <Poincare pairs={s.hrv.poincare} sd1={s.hrv.sd1_ms} sd2={s.hrv.sd2_ms} />}
          </div>
        </div>
        {s?.hrv.spectrum && (
          <>
            <div className="chart-title">Spectrum of the beat intervals, last {s.hrv.freq_window_s.toFixed(0)} s</div>
            <LineChart label="HRV spectrum" area height={130}
              data={s.hrv.spectrum.freq_hz.map((f, i) => [f, s.hrv.spectrum!.power[i]])}
              bands={[{ from: 0.04, to: 0.15, label: "LF" }, { from: 0.15, to: 0.4, label: "HF" }]}
              xFormat={(x) => `${x.toFixed(2)} Hz`} yFormat={(y) => (y >= 1000 ? `${(y / 1000).toFixed(0)}k` : String(y))}
              describe={(f, p) => `${f.toFixed(3)} Hz (${(f * 60).toFixed(1)} per min): ${p.toFixed(0)} ms²/Hz`} colorVar="--trace-raw" />
          </>
        )}
      </section>

      {/* ---- beats */}
      <section>
        <h2>Beats</h2>
        <p className="muted">Every beat is compared with the usual one in all leads: its shape, its width and its timing.</p>
        {s && (
          <table className="beats-table">
            <thead>
              <tr><th></th><th>{paced ? "Own" : "Normal"}</th><th>Early, usual shape</th><th>Different shape</th><th>Unclear</th>
                {paced && <><th>Paced</th><th>Fusion</th></>}</tr>
            </thead>
            <tbody>
              <tr><th>Last minute</th>{(kinds as ("N" | "S" | "V" | "X" | "P" | "F")[]).map((k) => <td key={k}>{s.rhythm.counts[k] ?? 0}</td>)}</tr>
              <tr><th>Since start</th>{(kinds as ("N" | "S" | "V" | "X" | "P" | "F")[]).map((k) => <td key={k}>{s.rhythm.counts_total[k] ?? 0}</td>)}</tr>
            </tbody>
          </table>
        )}
        {s && (
          <div className="deltas">
            <span>Longest gap between beats <b>{s.rhythm.longest_rr_s?.toFixed(2) ?? "–"} s</b></span>
            <span>Pauses <b>{s.rhythm.pauses}</b></span>
            {paced && pacing?.lower_rate_interval_s && (
              <span>Longer than the pacemaker allows <b>{s.rhythm.over_lower_rate}</b></span>
            )}
            <span>Irregularity <b>{s.rhythm.irregularity != null ? `${(s.rhythm.irregularity * 100).toFixed(1)} %` : "–"}</b></span>
            {s.rhythm.pattern && <span>Pattern <b>{s.rhythm.pattern}</b></span>}
          </div>
        )}
      </section>

      {/* ---- 12 lead */}
      <section>
        <div className="section-head">
          <h2>12 lead ECG, average beat</h2>
          {Object.keys(groups).length > 1 && (
            <div className="segmented" role="group" aria-label="Which beats">
              {(["paced", "own", "fusion"] as BeatGroup[]).filter((g) => groups[g]).map((g) => (
                <button key={g} type="button" aria-pressed={shownGroup === g} onClick={() => setGroup(g)}>
                  {{ paced: "Paced", own: "Own", fusion: "Fusion" }[g]} ({groups[g]!.beats_used})
                </button>
              ))}
            </div>
          )}
        </div>
        {shown?.ok && shown.measure ? (
          <>
            <p className="muted">
              The median of {shown.beats_used} {shownGroup === "paced" ? "paced" : shownGroup === "fusion" ? "fusion" : "normal"} beats
              from the last {shown.window_s?.toFixed(0)} s, at the
              proportions of a printout: 25 mm/s, 10 mm/mV, small squares 40 ms × 0.1 mV. Hover a lead for its numbers.
              {shownGroup === "paced" && " On paced beats the axis, ST and T are what pacing makes: they are shown, not rated."}
            </p>
            <TwelveLead report={shown} />
            <div className="measures">
              <div className="numbers">
                <Num label="Heart rate" v={shown.measure.intervals.hr} unit="/min" />
                <Num label="P duration" v={shown.measure.intervals.p_ms} unit="ms" hint="usual up to 120" />
                {shownGroup === "paced"
                  ? <Num label="AV delay" v={pacing?.av === "fixed" ? pacing.av_delay_ms : null} unit="ms" hint="a setting of the device: shown only when the ventricles follow the atria" />
                  : <Num label="PR" v={shown.measure.intervals.pr_ms} unit="ms" hint="usual 120 to 200" />}
                <Num label="QRS" v={shown.measure.intervals.qrs_ms} unit="ms" hint={shownGroup === "paced" ? "paced: wide by nature" : "usual below 110"} />
                <Num label="QT" v={shown.measure.intervals.qt_ms} unit="ms" />
                <Num label="QTc Fridericia" v={shown.measure.intervals.qtc_fridericia_ms} unit="ms" hint={shownGroup === "paced" ? "lengthened by the wide QRS: not judged" : "usual 340 to 450 (men), 460 (women)"} />
                <Num label="QTc Bazett" v={shown.measure.intervals.qtc_bazett_ms} unit="ms" />
                <Num label="QRS axis" v={axisText(shown.measure.axis_deg.qrs)} unit="°" hint={shownGroup === "paced" ? "shown, not rated" : "usual -30 to +90"} />
                <Num label="P axis" v={axisText(shown.measure.axis_deg.p)} unit="°" hint="usual 0 to +75" />
                <Num label="T axis" v={axisText(shown.measure.axis_deg.t)} unit="°" />
              </div>
              <AxisDial qrs={shown.measure.axis_deg.qrs} p={shown.measure.axis_deg.p} t={shown.measure.axis_deg.t} />
            </div>
            {paced && <PWavePanel pacing={pacing!} atrial={s?.atrial ?? null} />}
            <LeadTable report={shown} />
          </>
        ) : (
          <p className="muted">{report?.reason ?? "Waiting for the first report from the hub."}</p>
        )}
      </section>

      {/* ---- findings */}
      <section>
        <h2>What a doctor would look at</h2>
        <p className="muted">
          A systematic reading in the usual order: rate, rhythm, conduction, QRS, axis, ST and T, QT. Textbook limits for
          adults. This is not a diagnosis: home stickers move, torso placement changes the limb leads, and the same number
          means different things for different people. With chest pain, fainting or a racing heart that does not stop,
          call a doctor or emergency services.
        </p>
        <ul className="findings">
          {(report?.findings ?? []).map((f, i) => <FindingRow key={i} f={f} />)}
        </ul>
      </section>

      <TestsPanel running={s?.protocol ?? null} results={s?.results ?? {}} canStart={hubUp && live} />
    </>
  );
}

function LeadTable({ report }: { report: Report }) {
  const m = report.measure!;
  const mv = (uv: number | null) => (uv === null ? "–" : (uv / 1000).toFixed(2));
  return (
    <details className="lead-table">
      <summary>Every lead in numbers (mV)</summary>
      <table className="recording-list">
        <thead>
          <tr><th>Lead</th><th>P</th><th>Q</th><th>R</th><th>S</th><th>ST (J+60)</th><th>T</th><th>Noise</th></tr>
        </thead>
        <tbody>
          {LEADS.map((l) => {
            const v = m.leads[l];
            return (
              <tr key={l} className={report.lead_ok![l] ? "" : "muted"}>
                <th>{l}</th><td>{mv(v.p_uv)}</td><td>{mv(v.q_uv)}</td><td>{mv(v.r_uv)}</td><td>{mv(v.s_uv)}</td>
                <td>{mv(v.st_uv)}</td><td>{mv(v.t_uv)}</td><td>{v.noise_uv === null ? "–" : `${v.noise_uv.toFixed(0)} µV`}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </details>
  );
}

function FindingRow({ f }: { f: Finding }) {
  const Icon = f.level === "check" ? AlertTriangle : f.level === "note" ? Info : CheckCircle2;
  const word = f.level === "check" ? "Check" : f.level === "note" ? "Note" : "Normal";
  return (
    <li className={`finding ${f.level}`}>
      <span className="finding-level"><Icon size={16} aria-hidden="true" /> {word}</span>
      <span className="finding-topic">{f.topic}</span>
      <span className="finding-text"><b>{f.title}</b> <span className="muted">{f.detail}</span></span>
    </li>
  );
}

/** A breathing pacer: follow the circle; about six breaths per minute is where the heart rate swings most. */
function Pacer({ resonance }: { resonance: number | null }) {
  const [rate, setRate] = useState<number | null>(null);
  const [phase, setPhase] = useState(0);
  useEffect(() => {
    if (rate === null) return;
    const start = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      setPhase((((now - start) / 1000) * rate) / 60 % 1);
      frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [rate]);
  const inhale = phase < 0.5;
  const size = 0.55 + 0.45 * Math.sin(Math.PI * (inhale ? phase * 2 : 2 - phase * 2) / 2);
  return (
    <div className="pacer">
      <div className="segmented" role="group" aria-label="Breathing pacer">
        <button type="button" aria-pressed={rate === null} onClick={() => setRate(null)}>Off</button>
        {[5.5, 6, 7].map((r) => (
          <button key={r} type="button" aria-pressed={rate === r} onClick={() => setRate(r)}>{r} /min</button>
        ))}
      </div>
      {rate !== null && (
        <div className="pacer-stage">
          <div className="pacer-ring" style={{ transform: `scale(${size})` }} />
          <div className="pacer-word" aria-live="off">{inhale ? "Breathe in" : "Breathe out"}</div>
          <div className="muted">
            Breathe gently along for a few minutes. Resonance rises as the heart rate follows one smooth wave
            {resonance !== null && `: now ${Math.round(resonance * 100)} %`}.
          </div>
        </div>
      )}
    </div>
  );
}

function Num({ label, v, unit, hint }: { label: string; v: number | string | null | undefined; unit?: string; hint?: string }) {
  const text = v === null || v === undefined ? "–" : typeof v === "number" ? (Math.abs(v) < 10 && !Number.isInteger(v) ? v.toFixed(2) : v.toFixed(0)) : v;
  return (
    <div className="num" title={hint}>
      <div className="num-label">{label}</div>
      <div className="num-value">{text}{unit && text !== "–" && <span className="stat-unit"> {unit}</span>}</div>
    </div>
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

function rhythmWord(report: Report | null, s: Summary | null) {
  const f = report?.findings?.find((x) => x.topic === "Rhythm");
  if (f) return f.title;
  return s?.signal === "ok" ? "Reading…" : null;
}

function levelWord(level: Summary["state"]["level"]) {
  return { calmer: "Calmer", baseline: "Baseline", raised: "Raised", high: "High" }[level ?? "baseline"];
}

function clarityWords(c: number) {
  return c >= 0.5 ? "clear rhythm" : c >= 0.3 ? "fairly clear" : "unclear, keep still";
}

function methodName(k: string) {
  return { rsa: "heart rate", amplitude: "QRS size", axis: "QRS direction" }[k] ?? k;
}

function signed(v: number | null) {
  if (v === null) return "–";
  return `${v > 0 ? "+" : ""}${v.toFixed(0)}`;
}

function axisText(v: number | null) {
  return v === null ? null : `${v > 0 ? "+" : ""}${v.toFixed(0)}`;
}

/** The P waves, found apart from the QRS: the atrial rate, and the AV delay only when it is fixed. */
function PWavePanel({ pacing, atrial }: { pacing: Pacing; atrial: Summary["atrial"] | null }) {
  return (
    <div className="p-panel">
      <div className="chart-title">P waves, found on their own</div>
      <p className="paced-note">
        Every beat's average QRS and T are taken away; what is left holds the P waves wherever they fall.
      </p>
      <div className="numbers">
        <Num label="Atrial rate" v={pacing.af ? "fibrillation" : pacing.atrial_rate} unit={pacing.af ? undefined : "/min"} />
        <Num label="Atria and ventricles" v={avWords(pacing)} />
        <Num label="AV delay" v={pacing.av === "fixed" ? pacing.av_delay_ms : null} unit="ms"
          hint="Shown only when every P wave is followed by a paced beat after the same delay" />
        <Num label="Sinus RMSSD" v={atrial?.rmssd_ms} unit="ms" hint="Beat to beat change of the P to P distances, last 90 s" />
        <Num label="P waves seen" v={atrial?.found_share != null ? `${Math.round(atrial.found_share * 100)}` : null} unit="%"
          hint="The others fall on a paced QRS and can't be seen" />
      </div>
      {atrial?.used && (
        <p className="paced-note">
          Your sinus node still follows your nervous system: HRV, the stress score and the guided tests are read from these
          P waves instead of the paced beats.
        </p>
      )}
      {atrial && !atrial.used && atrial.why_not && <p className="paced-note">{atrial.why_not}</p>}
    </div>
  );
}

function avWords(p: Pacing | null) {
  if (!p) return "";
  return p.av === "independent" ? "independent" : p.av === "fixed" ? "linked (tracked)" : p.av === "af" ? "atrial fibrillation" : "not clear yet";
}
