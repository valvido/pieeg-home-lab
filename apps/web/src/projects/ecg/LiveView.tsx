import { LiveTrace } from "../../components/LiveTrace";
import { type HubStatus, type LiveStats, num } from "../../lib/api";
import { Connection, type Finding, Findings, Tile, filterLabel } from "./parts";
import { useEcgStream } from "./useEcgStream";

const WINDOW_S = 8;
const RATE_WINDOW_S = 300;

export function LiveView({ status }: { status: HubStatus | null }) {
  const { clean, raw, rate, stats, state } = useEcgStream();

  return (
    <>
      <Connection status={status} streaming={state === "open"} />

      <div className="tiles">
        <Tile label="Heart rate now" value={num(stats?.hr)} unit="bpm" note="mean of the last 10 s" />
        <Tile label="Last minute" value={num(stats?.hr_minute)} unit="bpm" />
        <Tile label="RMSSD" value={num(stats?.rmssd_ms)} unit="ms" note="change from beat to beat" />
        <Tile label="SDNN" value={num(stats?.sdnn_ms)} unit="ms" note="spread of the beat distances" />
        <Tile label="Did not fit the rhythm" value={stats?.irregular ?? "–"} note="beats in the last minute" />
      </div>

      <section>
        <h2>What the signal says</h2>
        <Findings items={conclude(stats, status)} />
      </section>

      <section>
        <h2>ECG</h2>
        <p className="muted">
          Filtered, {filterLabel(status) || "as set in configs/ecg.yaml"}. A dot marks every heartbeat the hub found.
        </p>
        <LiveTrace ref={clean} windowSeconds={WINDOW_S} height={300} unit="µV" colorVar="--trace" />
      </section>

      <section>
        <h2>Heart rate</h2>
        <p className="muted">The last five minutes. Breathe in slowly and it rises, breathe out and it falls.</p>
        <LiveTrace ref={rate} windowSeconds={RATE_WINDOW_S} height={160} unit="bpm" colorVar="--ecg" minSpan={20} />
      </section>

      <section>
        <h2>Raw signal</h2>
        <p className="muted">As it leaves the board: electrode offset, breathing drift and mains hum included</p>
        <LiveTrace ref={raw} windowSeconds={WINDOW_S} height={180} unit="µV" colorVar="--trace-raw" />
      </section>
    </>
  );
}

/** What can be said from the numbers of the last minute. Observations, no diagnosis. */
function conclude(stats: LiveStats | null, status: HubStatus | null): Finding[] {
  if (!stats || stats.signal === "waiting") {
    return [{ tone: "note", text: "Waiting for the first heartbeats. They appear a few seconds after the signal does." }];
  }
  if (stats.signal === "lost") {
    return [{
      tone: "warn",
      text: `No heartbeat for 3 seconds. Is an electrode loose, or is the ECG on another channel than the ${
        status ? `channel ${status.ecg.channel}` : "one"} set in configs/ecg.yaml?`,
    }];
  }
  const out: Finding[] = [];
  const hr = stats.hr_minute ?? stats.hr;
  if (hr !== null && status) {
    const { slow_bpm: slow, fast_bpm: fast } = status.ecg;
    if (hr < slow) {
      out.push({ tone: "note", text: `The heart beats less than ${slow} times per minute. That is common in fit people and in deep rest.` });
    } else if (hr > fast) {
      out.push({ tone: "note", text: `The heart beats more than ${fast} times per minute. Usual right after moving, with excitement or coffee; give it a few minutes of rest.` });
    } else {
      out.push({ tone: "ok", text: `The heart rate is between ${slow} and ${fast} per minute, the range this lab treats as usual at rest.` });
    }
  }
  if (stats.irregular === null) {
    out.push({ tone: "note", text: "Regularity and variability appear after about half a minute of clean signal." });
  } else if (stats.irregular === 0) {
    out.push({ tone: "ok", text: "Every beat of the last minute fit the rhythm around it." });
  } else {
    out.push({
      tone: "note",
      text: `${stats.irregular} beat distance${stats.irregular > 1 ? "s" : ""} in the last minute did not fit the rhythm around ${
        stats.irregular > 1 ? "them" : "it"}: an early beat, a beat the detector missed, or movement. Watch the dots on the trace.`,
    });
  }
  if (stats.rmssd_ms !== null) {
    out.push({
      tone: "note",
      text: `Variability from beat to beat (RMSSD) is ${num(stats.rmssd_ms, "ms")}. It is higher when you are relaxed and lower under stress or effort, and it differs a lot between people: compare it with your own earlier values.`,
    });
  }
  return out;
}
