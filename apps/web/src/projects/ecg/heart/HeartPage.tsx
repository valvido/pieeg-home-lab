import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { RESTING, createHeart, type HeartState, type LeadSite } from "./anatomy";
import { createStage, type Stage } from "./stage";
import { PlayToggle, SLOWER, StatusBar, type PlayMode } from "./StatusBar";
import { pacedGroup, useLiveVcg } from "./useLiveVcg";
import { atrialContraction, phaseAt, phaseOf, replayAt, replayLoop, type LiveVcg, type Phase, type Template } from "./vcg";
import type { Pacing } from "../monitor/types";

/**
 * With a pacemaker the atria and the ventricles may keep different time:
 *   independent  the atria on their own clock, at the atrial rate the Monitor found
 *   af           the atria fibrillate: no squeeze, a restless glow
 *   tracked      the ventricles follow each P wave after the AV delay (as in the average beat)
 */
type AtrialClock = { mode: "own" | "independent" | "af"; period: number };

function atrialClock(p: Pacing | null | undefined): AtrialClock {
  if (p?.paced && p.av === "af") return { mode: "af", period: 0 };
  if (p?.paced && p.av === "independent" && p.atrial_rate) return { mode: "independent", period: 60 / p.atrial_rate };
  return { mode: "own", period: 0 };
}

const P_WAVE_S = 0.1;   // how long the P wave takes over the atria, for the separate clock

/**
 * ECG · Heart: a heart that beats in time with the recording. When each beat starts, and
 * where the P, QRS and T waves are, comes from the signal; the shape of the heart and how
 * far it moves are a drawing, the same for everyone.
 */

const STRIP_S = 4;          // s of lead II under the heart
const AHEAD_S = 0.5;        // of which this much is after the moment shown

const MECHANICS = {
  atria: { text: "The atria contract and top up the ventricles", color: "#f2b544" },
  activating: { text: "The ventricles are activated: they contract a moment later", color: "#ffd152" },
  ventricles: { text: "The ventricles contract and pump", color: "#ff5a5f" },
  relax: { text: "The ventricles relax and fill", color: "#7fa7ff" },
  rest: { text: "Filling, between beats", color: "#9a96a8" },
};
const ELECTRICAL: Record<Phase["wave"], string> = {
  P: "P wave · the activation spreads over the atria",
  PR: "PR · the AV node holds the signal back",
  QRS: "QRS · the activation spreads over the ventricles",
  ST: "ST · the ventricles are all activated",
  T: "T wave · the ventricles recover",
  rest: "Electrically at rest",
};

function mechanicsOf(phase: Phase, t: Template): keyof typeof MECHANICS {
  if (phase.atria > 0.05) return "atria";
  if (phase.wave === "QRS" && phase.sinceR < 0.04) return "activating";
  if (phase.sinceR >= 0.04 && phase.sinceR <= t.tEnd) return "ventricles";
  if (phase.ventricles > 0.05) return "relax";
  return "rest";
}

export function HeartPage() {
  const { vcg, stream, status, version } = useLiveVcg();
  const box = useRef<HTMLDivElement>(null);
  const strip = useRef<HTMLCanvasElement>(null);
  const caption = useRef<HTMLDivElement>(null);
  const electrical = useRef<HTMLDivElement>(null);
  const stage = useRef<Stage | null>(null);
  const [mode, setMode] = useState<PlayMode>("live");
  const [lightOn, setLightOn] = useState(true);
  const pacing = status?.pacing ?? null;
  const clock = atrialClock(pacing);
  const site = (pacing?.paced ? pacing.site : null) as LeadSite | null;
  const settings = useRef({ mode, lightOn, clock, pacing });
  settings.current = { mode, lightOn, clock, pacing };
  const heartRef = useRef<ReturnType<typeof createHeart> | null>(null);
  useEffect(() => { heartRef.current?.setPacing(site); }, [site]);

  useEffect(() => {
    const el = box.current!;
    const heart = createHeart();
    heartRef.current = heart;
    heart.setPacing((settings.current.pacing?.paced ? settings.current.pacing.site : null) as LeadSite | null);
    const state: HeartState = { ...RESTING };
    let lastCaption = "", lastElectrical = "";

    const frame = (time: number) => {
      const live = vcg.current;
      const t = live.template;
      let phase: Phase | null = null;
      let rel = 0;
      if (t && settings.current.mode === "slow") {
        rel = replayAt(t, time, SLOWER);
        phase = phaseOf(t, rel, rel + replayLoop(t).loop);   // the beat before is one turn back
      } else {
        const n = live.playhead(time);
        if (n !== null) phase = phaseAt(live, n);
        drawStrip(strip.current, live, n, settings.current.clock, settings.current.pacing);
      }
      if (t && settings.current.mode === "slow") drawBeat(strip.current, t, rel);

      if (phase) {
        state.atria = phase.atria;
        state.ventricles = phase.ventricles;
        const light = settings.current.lightOn;
        state.pFront = light ? phase.pFront : -1;
        const c = settings.current.clock;
        if (c.mode === "independent") {   // the atria keep their own time
          const sinceP = ((time / 1000) % c.period);
          state.atria = atrialContraction(sinceP - P_WAVE_S / 2);
          state.pFront = light ? sinceP / P_WAVE_S : -1;
        } else if (c.mode === "af") {      // no squeeze, a wave that never finishes
          state.atria = 0;
          state.pFront = light ? 0.2 + 0.25 * (1 + Math.sin(time / 1000 * 2 * Math.PI * 6)) : -1;
        }
        state.qrsFront = light ? phase.qrsFront : -1;
        state.tFront = light ? phase.tFront : -1;
      } else {
        Object.assign(state, RESTING);
      }
      heart.update(state);

      const mech = phase && t ? MECHANICS[mechanicsOf(phase, t)] : null;
      const text = mech ? mech.text : t ? "Waiting for the next beat…" : "Waiting for the first beats…";
      if (caption.current && text !== lastCaption) {
        lastCaption = text;
        caption.current.textContent = text;
        caption.current.style.setProperty("--wave", mech?.color ?? "#9a96a8");
      }
      const e = phase ? ELECTRICAL[phase.wave] : "";
      if (electrical.current && e !== lastElectrical) {
        lastElectrical = e;
        electrical.current.textContent = e;
      }
    };

    const s = createStage(el, frame, 7, { studio: true });
    s.scene.add(heart.group);
    // centre the heart, vessels included, on the point the camera turns around, once it is in
    heart.ready.then(() => {
      if (stage.current !== s) return;
      heart.group.position.set(0, 0, 0);
      heart.group.updateMatrixWorld(true);
      const centre = new THREE.Box3().setFromObject(heart.group).getCenter(new THREE.Vector3());
      heart.group.position.sub(centre);
    }, () => {});
    s.camera.position.set(-1.2, 0.8, 7);
    // the heart slightly above the middle: the strip covers the bottom of the stage
    s.controls.target.set(0, -0.25, 0);
    stage.current = s;
    return () => {
      stage.current = null;
      heartRef.current = null;
      heart.dispose();
      s.dispose();
    };
  }, [vcg]);

  const t = vcg.current.template;
  void version;   // re-render with each new average beat, for the measures
  return (
    <>
      <StatusBar stream={stream} status={status}>
        <PlayToggle mode={mode} onChange={setMode} />
      </StatusBar>
      <div className="heart3d">
        <div className="heart3d-stage" ref={box} aria-label="A heart beating in time with the ECG. Drag to turn, scroll to zoom.">
          <div className="heart3d-caption" ref={caption} />
          <div className="heart3d-sub" ref={electrical} />
          <div className="heart3d-views" role="group" aria-label="Look from">
            <button type="button" onClick={() => stage.current?.lookFrom(new THREE.Vector3(-1.2, 0.8, 7))}>Front</button>
            <button type="button" onClick={() => stage.current?.lookFrom(new THREE.Vector3(-7, 0.6, 0.4))}>Right side</button>
            <button type="button" onClick={() => stage.current?.lookFrom(new THREE.Vector3(6, 0.6, -2))}>Left, back</button>
          </div>
          <canvas className="heart3d-strip" ref={strip} aria-label="Lead II, with when the atria and the ventricles contract" />
        </div>
        <aside className="heart3d-panel">
          <h2>A heart beating with your ECG</h2>
          <p className="heart3d-note">
            <b>What is measured:</b> when every beat comes, and when its P wave, QRS and T wave start and end.{" "}
            <b>What is drawn:</b> the shape of the heart and how far it moves. An ECG only sees electricity, not
            movement: this is a textbook heart timed by your signal, not a picture of yours.
          </p>
          <ul className="heart3d-legend">
            <li><span style={{ background: "#ffd152" }} />The activation wave, as it spreads</li>
            <li><span style={{ background: "#7a2a16" }} />Muscle that is activated: it contracts</li>
            <li><span style={{ background: "#2e73d9" }} />The recovery wave (T)</li>
          </ul>
          <label className="heart3d-check">
            <input type="checkbox" checked={lightOn} onChange={(e) => setLightOn(e.target.checked)} />
            Show the electrical wave on the heart
          </label>
          {pacing?.paced && <PacingNote pacing={pacing} />}
          <Timing t={t} paced={!!pacing?.paced} />
          <p className="muted heart3d-small">
            Timing as in a textbook: the atria contract in the 200 ms after the P wave, the ventricles from
            40 ms after the R peak until the end of the T wave, then they relax. The activation order (septum
            and apex first, the base last; recovery the other way round) is the usual one of a healthy heart.
          </p>
        </aside>
      </div>
    </>
  );
}

function PacingNote({ pacing }: { pacing: Pacing }) {
  const where = { lbb: "the left bundle branch area", his: "the His bundle", rv: "the tip of the right ventricle",
    biv: "both ventricles", septum: "the septum" }[pacing.site ?? "septum"];
  const fast = pacing.site === "lbb" || pacing.site === "his" || pacing.site === "septum";
  return (
    <p className="heart3d-note">
      <b>With your pacemaker:</b> the lead is drawn at {pacing.site ? where : "an assumed place (enter it under Pacemaker)"}.
      {" "}{fast ? "From there the activation runs through the heart's own wiring, as fast as in a heart without one."
        : "From its tip the activation creeps from muscle cell to muscle cell: slower, and the two ventricles out of step."}
      {" "}{pacing.av === "independent" ? `The atria keep their own time (${pacing.atrial_rate?.toFixed(0) ?? "?"}/min), apart from the ventricles.`
        : pacing.av === "af" ? "The atria fibrillate: they flicker instead of squeezing."
        : pacing.av === "fixed" ? `The ventricles follow each P wave after ${pacing.av_delay_ms?.toFixed(0) ?? "the AV"} ms.` : ""}
    </p>
  );
}

/** The intervals of the average beat, in ms. */
function Timing({ t, paced = false }: { t: Template | null; paced?: boolean }) {
  if (!t) return <p className="muted">The intervals appear after the first beats.</p>;
  const ms = (s: number) => `${Math.round(s * 1000)} ms`;
  const qt = t.tEnd - t.qrsOn;
  return (
    <dl className="heart3d-measures">
      <dt>Heart rate</dt>
      <dd>{Math.round(60 / t.rr)} /min</dd>
      {!paced && <><dt>PR interval</dt><dd>{ms(t.qrsOn - t.pOn)}</dd></>}
      <dt>QRS</dt>
      <dd>{ms(t.qrsOff - t.qrsOn)}</dd>
      <dt>QT</dt>
      <dd>{ms(qt)} <span className="muted">· QTc {ms(qt / Math.sqrt(t.rr))} (Bazett)</span></dd>
    </dl>
  );
}

// ---- The strip of lead II under the heart ----

type Bands = { from: number; to: number; color: string }[];

function prepare(canvas: HTMLCanvasElement | null) {
  if (!canvas) return null;
  const dpr = Math.min(window.devicePixelRatio, 2);
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return null;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  const ctx = canvas.getContext("2d")!;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h };
}

type Marks = { x: number; text: string; color: string }[];

/** Bands, a line, marks above it and the playhead. xs in s on the strip, from 0 to STRIP_S. */
function paint(canvas: HTMLCanvasElement | null, xs: number[], ys: number[], bands: Bands, at: number, unit: number, marks: Marks = []) {
  const c = prepare(canvas);
  if (!c) return;
  const { ctx, w, h } = c;
  const px = (s: number) => (s / STRIP_S) * w;
  for (const b of bands) {
    ctx.fillStyle = b.color;
    ctx.globalAlpha = 0.18;
    ctx.fillRect(px(b.from), 0, px(b.to) - px(b.from), h);
  }
  ctx.globalAlpha = 1;
  const mid = h * 0.62, gain = (h * 0.5) / unit;
  ctx.strokeStyle = "#f4f1ff";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  xs.forEach((x, k) => {
    const y = mid - ys[k] * gain;
    if (k) ctx.lineTo(px(x), y); else ctx.moveTo(px(x), y);
  });
  ctx.stroke();
  ctx.strokeStyle = "#ffffff";
  ctx.globalAlpha = 0.8;
  ctx.setLineDash([3, 3]);
  ctx.beginPath();
  ctx.moveTo(px(at), 0);
  ctx.lineTo(px(at), h);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.globalAlpha = 1;
  ctx.fillStyle = "#c9c6d8";
  ctx.font = "12px ui-sans-serif, system-ui, sans-serif";
  ctx.fillText("Lead II", 8, 16);
  ctx.font = "bold 11px ui-sans-serif, system-ui, sans-serif";
  ctx.textAlign = "center";
  for (const m of marks) {
    ctx.fillStyle = m.color;
    ctx.fillText(m.text, px(m.x), 30);
  }
  ctx.textAlign = "left";
}

function bandsOf(t: Template, r: number): Bands {
  return [
    { from: r + t.pPeak + 0.03, to: r + t.pPeak + 0.2, color: MECHANICS.atria.color },
    { from: r + 0.04, to: r + t.tEnd, color: MECHANICS.ventricles.color },
    { from: r + t.tEnd, to: r + t.tEnd + 0.18, color: MECHANICS.relax.color },
  ];
}

/** Live: the last STRIP_S of lead II, the moment shown AHEAD_S before its right edge. With a
 * pacemaker the beats are marked (V paced, N own) and, on a separate clock, the P waves. */
function drawStrip(canvas: HTMLCanvasElement | null, live: LiveVcg, n: number | null, clock?: AtrialClock, pacing?: Pacing | null) {
  if (n === null || !live.ii.length) { prepare(canvas); return; }
  const fs = live.fs;
  const from = n - (STRIP_S - AHEAD_S) * fs;
  const xs: number[] = [], ys: number[] = [];
  let unit = 300;
  for (let k = Math.max(0, Math.ceil(from - live.start)); k < live.ii.length; k++) {
    const x = (live.start + k - from) / fs;
    if (x > STRIP_S) break;
    xs.push(x);
    ys.push(live.ii[k]);
    unit = Math.max(unit, Math.abs(live.ii[k]));
  }
  const t = live.template;
  const bands = t ? live.beats.flatMap((r) => bandsOf(t, (r - from) / fs)) : [];
  const marks: Marks = [];
  if (pacing?.paced) {
    const paced = pacedGroup(live.groups, pacing);
    for (const r of live.beats) {
      const g = live.groupOf.get(r);
      if (g === undefined) continue;
      marks.push(g === paced ? { x: (r - from) / fs, text: "V paced", color: "#ff5a5f" } : { x: (r - from) / fs, text: "own", color: "#7fa7ff" });
    }
    if (clock?.mode === "independent") {
      // the atrial clock, shown at the same moments the heart above uses
      const nowS = performance.now() / 1000;
      const shownAt = STRIP_S - AHEAD_S;
      for (let k = -8; k <= 2; k++) {
        const x = shownAt - (nowS % clock.period) + k * clock.period + P_WAVE_S / 2;
        if (x >= 0 && x <= STRIP_S) marks.push({ x, text: "P", color: "#f2b544" });
      }
    }
  }
  paint(canvas, xs, ys, bands, STRIP_S - AHEAD_S, unit, marks);
}

/** Slowed: the average beat across the strip, the playhead moving through it. */
function drawBeat(canvas: HTMLCanvasElement | null, t: Template, rel: number) {
  const first = -t.pre / t.fs, span = (t.ii.length - 1) / t.fs;
  const toStrip = (s: number) => ((s - first) / span) * STRIP_S;
  const xs: number[] = [], ys: number[] = [];
  let unit = 300;
  for (let k = 0; k < t.ii.length; k++) {
    xs.push(toStrip(first + k / t.fs));
    ys.push(t.ii[k]);
    unit = Math.max(unit, Math.abs(t.ii[k]));
  }
  const bands = bandsOf(t, 0).map((b) => ({ ...b, from: toStrip(b.from), to: toStrip(b.to) }));
  paint(canvas, xs, ys, bands, toStrip(rel), unit);
}
