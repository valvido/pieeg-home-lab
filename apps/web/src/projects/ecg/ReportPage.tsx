import { useMemo, useState } from "react";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { Chart, type Series } from "../../components/Chart";
import { EcgPaper } from "../../components/EcgPaper";
import {
  type EcgEvent,
  type EventType,
  type HubStatus,
  KIND_NAMES,
  type Report,
  type SessionSummary,
  type Strip,
  clock,
  dateTime,
  duration,
  kindOf,
  num,
  useFetch,
} from "../../lib/api";
import { type Finding, Findings, Tile, filterLabel } from "./parts";

const EVENT_NAMES: Record<EventType, string> = {
  pause: "Pause",
  early: "Early beat",
  fast: "Fast stretch",
  slow: "Slow stretch",
};
const EVENT_COLORS: Record<EventType, string> = { pause: "--warn", early: "--eeg", fast: "--ecg", slow: "--emg" };
const STRIP_S = 10;

export function ReportPage({ id, status }: { id: string; status: HubStatus | null }) {
  const kind = kindOf(id) ?? "resting";
  const running = status?.recording === id;
  const meta = useFetch<SessionSummary>(`/sessions/${id}`, running ? 5000 : undefined);
  const report = useFetch<Report>(`/sessions/${id}/report`);
  const [strip, setStrip] = useState<{ start: number; title: string } | null>(null);
  const r = report.data;

  const openStrip = (center: number, title: string) => {
    const elapsed = r?.duration.elapsed_s ?? 0;
    const start = Math.max(0, Math.min(center - STRIP_S / 2, elapsed - STRIP_S));
    setStrip({ start, title });
    requestAnimationFrame(() => document.getElementById("strip")?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
  };

  return (
    <>
      <a className="back" href={`#/ecg/${kind}`}>
        <ArrowLeft size={16} aria-hidden="true" /> {KIND_NAMES[kind]}
      </a>
      <header className="report-head">
        <h1>
          {KIND_NAMES[kind]}
          {meta.data?.label ? `: ${meta.data.label}` : ""}
        </h1>
        <p className="muted">
          {dateTime(meta.data?.start_time ?? null)}
          {meta.data && ` · ${duration(meta.data.duration_s)} recorded`}
          {meta.data && (
            <>
              {" "}
              · <span className={`badge ${meta.data.status}`}>{meta.data.status}</span>
            </>
          )}
          {meta.data?.end_reason && meta.data.status !== "complete" && ` (${meta.data.end_reason})`}
        </p>
      </header>

      {running && (
        <p className="hint">
          Still recording. This is the analysis of what was recorded so far.{" "}
          <button onClick={report.reload}>
            <RefreshCw size={14} aria-hidden="true" /> Update
          </button>
        </p>
      )}
      {meta.error && <p className="hint warn">{meta.error}</p>}
      {!r && !report.error && !meta.error && (
        <p className="muted">Analysing the recording… A whole day takes a few seconds.</p>
      )}
      {report.error && !meta.error && <p className="hint warn">The analysis failed: {report.error}</p>}
      {r && <ReportBody id={id} r={r} kind={kind} status={status} onPick={openStrip} />}

      {r && strip && (
        <section id="strip">
          <h2>{strip.title}</h2>
          <StripView id={id} start={strip.start} startTime={r.start_time} status={status} />
        </section>
      )}
    </>
  );
}

type BodyProps = {
  id: string;
  r: Report;
  kind: "resting" | "holter";
  status: HubStatus | null;
  onPick: (center: number, title: string) => void;
};

function ReportBody({ id, r, kind, status, onPick }: BodyProps) {
  const hr = r.heart_rate;
  const startEpoch = r.start_time ? new Date(r.start_time).getTime() / 1000 : null;
  const toX = (t: number) => (startEpoch === null ? t : startEpoch + t);
  const fromX = (x: number) => (startEpoch === null ? x : x - startEpoch);
  const at = (t: number) => clock(r.start_time, t, kind === "resting");

  const trend = useMemo(() => {
    if (!r.trend) return null;
    const series: Series[] = [{ label: "Heart rate", values: r.trend.mean, colorVar: "--ecg", width: 2 }];
    if (r.trend.max) series.push({ label: "Highest 10 s", values: r.trend.max, colorVar: "--muted", width: 1, dash: [4, 4] });
    if (r.trend.min) series.push({ label: "Lowest 10 s", values: r.trend.min, colorVar: "--muted", width: 1, dash: [4, 4] });
    const markers = r.events.list.map((e) => ({ x: toX(e.t_s), colorVar: EVENT_COLORS[e.type] }));
    return { x: r.trend.t.map(toX), series, markers };
    // toX depends on r only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [r]);

  const tachogram = useMemo(() => {
    if (!r.tachogram) return null;
    return {
      x: r.tachogram.t.map(toX),
      series: [{ label: "Beat distance", values: r.tachogram.rr_ms, colorVar: "--trace", width: 1 }] as Series[],
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [r]);

  const poincare = useMemo(() => {
    if (!r.poincare) return null;
    const order = r.poincare.x.map((_, i) => i).sort((a, b) => r.poincare!.x[a] - r.poincare!.x[b]);
    return {
      x: order.map((i) => r.poincare!.x[i]),
      series: [{ label: "Next distance", values: order.map((i) => r.poincare!.y[i]), colorVar: "--trace", points: true }] as Series[],
    };
  }, [r]);

  const spectrum = useMemo(() => {
    const f = r.hrv?.frequency;
    if (!f) return null;
    return {
      x: f.freq_hz,
      series: [{ label: "Power", values: f.power_ms2_per_hz, colorVar: "--trace" }] as Series[],
      bands: [
        { from: 0.04, to: 0.15, colorVar: "--emg" },
        { from: 0.15, to: 0.4, colorVar: "--eeg" },
      ],
    };
  }, [r]);

  const timeFormat = useMemo(() => (startEpoch === null ? (v: number) => duration(v) : undefined), [startEpoch]);
  const msFormat = useMemo(() => (v: number) => `${Math.round(v)} ms`, []);
  const hzFormat = useMemo(() => (v: number) => `${Number(v.toFixed(2))} Hz`, []);
  const midStrip = Math.max(0, r.duration.elapsed_s / 2);

  return (
    <>
      {r.notes.map((n) => (
        <p key={n} className="hint warn">
          {n}
        </p>
      ))}

      <div className="tiles">
        <Tile label="Average heart rate" value={num(hr?.mean)} unit="bpm" />
        <Tile label="Lowest" value={num(hr?.min)} unit="bpm" note={hr ? `at ${at(hr.min_at_s)}` : undefined} />
        <Tile label="Highest" value={num(hr?.max)} unit="bpm" note={hr ? `at ${at(hr.max_at_s)}` : undefined} />
        <Tile label="Heartbeats" value={r.beats.toLocaleString()} />
        <Tile label="Fit the rhythm" value={num(r.rhythm?.normal_pct, "", 1)} unit="%" note="of the beat distances" />
        <Tile label="Usable signal" value={num(r.duration.usable_pct, "", 1)} unit="%" />
      </div>

      <section>
        <h2>Summary</h2>
        <Findings items={summarize(r, status, at)} />
      </section>

      {kind === "resting" && r.beats > 0 && (
        <section>
          <h2>Rhythm strip</h2>
          <StripView id={id} start={Math.max(0, midStrip - STRIP_S / 2)} startTime={r.start_time} status={status} />
        </section>
      )}

      {trend && (
        <section>
          <h2>Heart rate over the recording</h2>
          <p className="muted">
            {r.trend!.bin_s === 10 ? "Averaged over 10 s." : "Each minute: the mean, and the lowest and highest 10 s."} Coloured
            lines are events. Click anywhere to see the ECG at that moment.
          </p>
          <Chart
            x={trend.x}
            series={trend.series}
            markers={trend.markers}
            height={260}
            time={startEpoch !== null}
            xFormat={timeFormat}
            yUnit="bpm"
            yMinSpan={20}
            onPick={(x) => onPick(fromX(x), `ECG at ${at(fromX(x))}`)}
          />
        </section>
      )}

      <section>
        <h2>Events</h2>
        <EventList r={r} status={status} at={at} onPick={onPick} />
      </section>

      {r.hrv && (
        <section>
          <h2>Heart rate variability</h2>
          <p className="muted">
            From {r.hrv.n.toLocaleString()} beat distances that fit the rhythm. HRV differs a lot between people and with
            age; it is most useful compared with your own earlier recordings, made the same way.
          </p>
          <HrvTable r={r} />
          <div className="chart-grid">
            {tachogram && (
              <div>
                <h3>Every beat distance</h3>
                <Chart
                  x={tachogram.x}
                  series={tachogram.series}
                  height={200}
                  time={startEpoch !== null}
                  xFormat={timeFormat}
                  yUnit="ms"
                />
              </div>
            )}
            {poincare && (
              <div>
                <h3>Each distance against the next (Poincaré)</h3>
                <Chart x={poincare.x} series={poincare.series} height={200} xFormat={msFormat} yUnit="ms" />
              </div>
            )}
            {spectrum && (
              <div>
                <h3>Rhythm of the distances</h3>
                <Chart x={spectrum.x} series={spectrum.series} bands={spectrum.bands} height={200} xFormat={hzFormat} yUnit="ms²/Hz" />
                <p className="muted small">Shaded: LF (0.04–0.15 Hz) and HF (0.15–0.4 Hz, the breathing).</p>
              </div>
            )}
          </div>
        </section>
      )}

      {r.average_beat && (
        <section>
          <h2>Average heartbeat</h2>
          <EcgPaper
            t={r.average_beat.t_ms.map((ms) => ms / 1000)}
            uv={r.average_beat.uv}
            speed={50}
            pxPerMm={8}
            caption={`Median of ${r.average_beat.n} normal beats, filtered without delay. 50 mm/s, 10 mm/mV. From left: P wave (the atria), QRS (the ventricles), T wave (they recover).`}
          />
        </section>
      )}

      {r.hourly.length > 1 && (
        <section>
          <h2>Hour by hour</h2>
          <HourTable r={r} />
        </section>
      )}
    </>
  );
}

/** The report in a few sentences. Observations, no diagnosis. */
function summarize(r: Report, status: HubStatus | null, at: (t: number) => string): Finding[] {
  const out: Finding[] = [];
  const hr = r.heart_rate;
  if (hr?.mean != null) {
    out.push({
      tone: "note",
      text: `The heart beat ${num(hr.mean)} times per minute on average, between ${num(hr.min)} (at ${at(hr.min_at_s)}) and ${num(hr.max)} (at ${at(hr.max_at_s)}), each averaged over 10 s.`,
    });
  }
  const c = r.events.counts;
  const cfg = status?.ecg;
  const parts = [
    c.pause && `${c.pause} pause${c.pause > 1 ? "s" : ""} of ${cfg?.pause_s ?? 2} s or more`,
    c.early && `${c.early} early beat${c.early > 1 ? "s" : ""}`,
    c.fast && `${c.fast} stretch${c.fast > 1 ? "es" : ""} above ${cfg?.fast_bpm ?? 100} per minute`,
    c.slow && `${c.slow} stretch${c.slow > 1 ? "es" : ""} below ${cfg?.slow_bpm ?? 50} per minute`,
  ].filter(Boolean);
  if (r.beats >= 10) {
    out.push(
      parts.length
        ? {
            tone: "note",
            text: `Found ${parts.join(", ")}. Each one is listed under Events with its ECG strip: look at it, because a loose electrode or movement can look like an event.`,
          }
        : { tone: "ok", text: "No pauses, early beats, or fast or slow stretches of 30 s or more." },
    );
  }
  if (r.rhythm?.normal_pct != null) {
    out.push({
      tone: r.rhythm.normal_pct >= 99 ? "ok" : "note",
      text: `${num(r.rhythm.normal_pct, "", 1)} % of the beat distances fit the rhythm around them.`,
    });
  }
  if (r.hrv?.rmssd_ms != null) {
    out.push({
      tone: "note",
      text: `Variability: ${num(r.hrv.rmssd_ms, "ms")} from beat to beat (RMSSD), ${num(r.hrv.sdnn_ms, "ms")} overall (SDNN).`,
    });
  }
  const { unusable_s: unusable, missing_s: missing } = r.duration;
  if (unusable >= 5 || missing >= 1) {
    out.push({
      tone: "note",
      text: [
        unusable >= 5 && `${duration(unusable)} was too noisy or too flat to use`,
        missing >= 1 && `${duration(missing)} is missing (connection gaps)`,
      ]
        .filter(Boolean)
        .join(", and ") + ". Those stretches are left out of every number.",
    });
  }
  return out;
}

function eventText(e: EcgEvent): string {
  switch (e.type) {
    case "pause":
      return `${num(e.duration_s, "s", 1)} without a beat`;
    case "early":
      return `came after ${num(e.value)} % of the usual beat distance, followed by a longer one`;
    case "fast":
      return `${duration(e.duration_s ?? 0)}, up to ${num(e.value)} bpm`;
    case "slow":
      return `${duration(e.duration_s ?? 0)}, down to ${num(e.value)} bpm`;
  }
}

function EventList({ r, status, at, onPick }: { r: Report; status: HubStatus | null; at: (t: number) => string; onPick: BodyProps["onPick"] }) {
  const [only, setOnly] = useState<EventType | null>(null);
  const cfg = status?.ecg;
  const shown = r.events.list.filter((e) => !only || e.type === only);
  const explain: Record<EventType, string> = {
    pause: `no beat for ${cfg?.pause_s ?? 2} s or more`,
    early: "a beat well before the usual time, then a longer wait",
    fast: `above ${cfg?.fast_bpm ?? 100} per minute for 30 s or more`,
    slow: `below ${cfg?.slow_bpm ?? 50} per minute for 30 s or more`,
  };

  return (
    <>
      <div className="choices">
        {(Object.keys(EVENT_NAMES) as EventType[]).map((type) => (
          <button
            key={type}
            className={only === type ? "choice on" : "choice"}
            onClick={() => setOnly(only === type ? null : type)}
            title={explain[type]}
          >
            <span className="swatch" style={{ background: `var(${EVENT_COLORS[type]})` }} aria-hidden="true" />
            {EVENT_NAMES[type]} <strong>{r.events.counts[type]}</strong>
          </button>
        ))}
      </div>
      <p className="muted small">
        {(Object.keys(explain) as EventType[]).map((t) => `${EVENT_NAMES[t]}: ${explain[t]}.`).join(" ")} Thresholds in
        configs/ecg.yaml.
      </p>
      {shown.length === 0 ? (
        <p className="muted">None.</p>
      ) : (
        <table className="table events">
          <thead>
            <tr>
              <th>Time</th>
              <th>Event</th>
              <th>Details</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((e) => {
              const center = e.type === "pause" ? e.t_s + (e.duration_s ?? 0) / 2 : e.type === "early" ? e.t_s : e.t_s + 5;
              return (
                <tr key={`${e.type}${e.t_s}`} onClick={() => onPick(center, `${EVENT_NAMES[e.type]} at ${at(e.t_s)}`)}>
                  <td>{at(e.t_s)}</td>
                  <td>
                    <span className="swatch" style={{ background: `var(${EVENT_COLORS[e.type]})` }} aria-hidden="true" />
                    {EVENT_NAMES[e.type]}
                  </td>
                  <td>{eventText(e)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {r.events.truncated && <p className="muted small">The list shows the first 150 of each kind; the counts above are complete.</p>}
    </>
  );
}

function StripView({ id, start, startTime, status }: { id: string; start: number; startTime: string | null; status: HubStatus | null }) {
  const strip = useFetch<Strip>(`/sessions/${id}/strip?start=${start.toFixed(2)}&seconds=${STRIP_S}`);
  if (strip.error) return <p className="hint warn">{strip.error}</p>;
  if (!strip.data) return <p className="muted">Loading…</p>;
  const s = strip.data;
  if (s.t.length < 2) return <p className="muted">No signal here.</p>;
  return (
    <EcgPaper
      t={s.t}
      uv={s.clean}
      beats={s.beats}
      caption={`${clock(startTime, s.t[0])} to ${clock(startTime, s.t[s.t.length - 1])} · 25 mm/s · 10 mm/mV · ${
        filterLabel(status) || "filtered"} · numbers: time between beats in ms`}
    />
  );
}

function HrvTable({ r }: { r: Report }) {
  const h = r.hrv!;
  const f = h.frequency;
  const rows: [string, string, string][] = [
    ["SDNN", num(h.sdnn_ms, "ms", 1), "Spread of all beat distances: the whole variability in the recording."],
    ["RMSSD", num(h.rmssd_ms, "ms", 1), "Typical change from one beat to the next. The fast part, mostly driven by breathing."],
    ["pNN50", num(h.pnn50, "%", 1), "Share of neighbouring distances that differ by more than 50 ms."],
    ["SD1 / SD2", `${num(h.sd1_ms, "", 1)} / ${num(h.sd2_ms, "ms", 1)}`, "Width and length of the Poincaré cloud: short and long term variability."],
  ];
  if (f) {
    rows.push(["LF / HF", `${num(f.lf_ms2, "", 0)} / ${num(f.hf_ms2, "ms²", 0)}`, "Power of slow (0.04–0.15 Hz) and breathing speed (0.15–0.4 Hz) swings."]);
    rows.push(["LF/HF ratio", num(f.lf_hf, "", 2), "Often read as a balance of the nervous system; the research on that is mixed."]);
  }
  if (h.sdann_ms != null) {
    rows.push(["SDANN", num(h.sdann_ms, "ms", 1), "Spread of the 5 minute averages: the slow swings of the day."]);
    rows.push(["SDNN index", num(h.sdnn_index_ms, "ms", 1), "Average spread within 5 minute pieces."]);
  }
  return (
    <table className="table hrv">
      <tbody>
        {rows.map(([name, value, text]) => (
          <tr key={name}>
            <th>{name}</th>
            <td className="value">{value}</td>
            <td className="muted">{text}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function HourTable({ r }: { r: Report }) {
  return (
    <div className="table-scroll">
      <table className="table hours">
        <thead>
          <tr>
            <th>Hour</th>
            <th>Recorded</th>
            <th>Usable</th>
            <th>Beats</th>
            <th>Mean</th>
            <th>Lowest</th>
            <th>Highest</th>
            <th>SDNN</th>
            <th>RMSSD</th>
            <th>Pauses</th>
            <th>Early</th>
          </tr>
        </thead>
        <tbody>
          {r.hourly.map((h) => (
            <tr key={h.start_s} className={h.recorded_min === 0 ? "muted" : ""}>
              <th>{h.label}</th>
              <td>{num(h.recorded_min, "min")}</td>
              <td>{num(h.usable_pct, "%")}</td>
              <td>{h.beats.toLocaleString()}</td>
              <td>{num(h.hr_mean, "bpm")}</td>
              <td>{num(h.hr_min)}</td>
              <td>{num(h.hr_max)}</td>
              <td>{num(h.sdnn_ms, "ms")}</td>
              <td>{num(h.rmssd_ms, "ms")}</td>
              <td>{h.pauses || ""}</td>
              <td>{h.early || ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
