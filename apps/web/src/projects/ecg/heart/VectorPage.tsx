import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Pause, Play } from "lucide-react";
import * as THREE from "three";
import { createHeart } from "./anatomy";
import {
  COLORS, PLANES, colorOf, drawPlane, drawStrip, stripRange, stripTimeAt,
  type Frame, type Loop,
} from "./planes";
import { createStage, label, toScene } from "./stage";
import { PlayToggle, StatusBar, type PlayMode } from "./StatusBar";
import { pacedGroup, useLiveVcg } from "./useLiveVcg";
import {
  angleBetween, frontalAxis, length, phaseAt, replayLoop, templateAt, waveAt,
  type LiveVcg, type Template, type Vec3, type Wave,
} from "./vcg";

/**
 * ECG · Vector: the heart's electrical vector (vectorcardiogram). At every moment the
 * activity of all heart cells adds up to one arrow; during a beat its tip draws a loop for
 * the P wave, the QRS and the T wave. Shown as doctors read it, flat from the front, from
 * above and from the side, plus in 3D, with the average beat of lead II under it to show
 * which part of the ECG is being drawn.
 */

const SLOW = 6;            // the average beat is played this many times slower
const P_GAIN = 4;          // the P loop is drawn this much larger, if asked
const TRAIL_S = 0.15;      // s of beat time in the comet behind the tip
const TRAIL_N = 48;
const AXIS = 1.9;          // length of the body axes in the 3D view
const REACH = 1.7;         // the largest vector is drawn this long in 3D
const DISTANCE = 6.6;

const WAVE_TEXT: Record<Wave, [string, string]> = {
  P: ["P wave: the atria are activated",
    "The activation spreads from the sinus node over both atria. Small arrow: little muscle."],
  PR: ["PR segment: the signal waits in the AV node",
    "Almost nothing is activated or recovering, so the arrow shrinks back to the centre."],
  QRS: ["QRS: the ventricles are activated",
    "Septum first, then the walls, the thick left ventricle last: the arrow sweeps one big loop."],
  ST: ["ST segment: the ventricles are all active",
    "Every cell is in the same state, so nothing adds up: the arrow rests near the centre."],
  T: ["T wave: the ventricles recover",
    "A slower, rounder loop. In a healthy heart it points roughly the same way as the QRS."],
  rest: ["Between beats: everything at rest",
    "The arrow waits at the centre for the next P wave."],
};

const gainOf = (wave: Wave, magnify: boolean) => (wave === "P" && magnify ? P_GAIN : 1);

/** The three loops of the average beat. withP: false when the P waves are not part of it. */
function loopsOf(t: Template, magnify: boolean, withP = true): Loop[] {
  const segments: [Loop["wave"], number, number][] = [
    ...(withP ? [["P", t.pOn - 0.01, t.pOff + 0.01] as [Loop["wave"], number, number]] : []),
    ["QRS", t.qrsOn, t.qrsOff],
    ["T", t.tOn - 0.01, t.tEnd + 0.01],
  ];
  return segments.map(([wave, from, to]) => {
    const gain = gainOf(wave, magnify);
    const points: Vec3[] = [];
    for (let s = from; s <= to + 1e-9; s += 1 / t.fs) {
      const v = templateAt(t, s);
      points.push([v[0] * gain, v[1] * gain, v[2] * gain]);
    }
    return { wave, points };
  });
}

export function VectorPage() {
  const { vcg, stream, status, version } = useLiveVcg();
  const box = useRef<HTMLDivElement>(null);
  const planeCanvases = useRef<(HTMLCanvasElement | null)[]>([]);
  const strip = useRef<HTMLCanvasElement>(null);
  const title = useRef<HTMLDivElement>(null);
  const sub = useRef<HTMLDivElement>(null);
  const now = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<PlayMode>("slow");
  const [paused, setPaused] = useState(false);
  const [magnify, setMagnify] = useState(true);
  const [showAxes, setShowAxes] = useState(true);
  const [showHeart, setShowHeart] = useState(false);
  const [group, setGroup] = useState(0);
  const pacing = status?.pacing ?? null;
  // Independent atria or fibrillation: the P waves fall anywhere, they are not part of a paced average
  const pApart = !!pacing?.paced && (pacing.av === "independent" || pacing.av === "af");
  const settings = useRef({ mode, paused, magnify, showAxes, showHeart, group, pApart });
  settings.current = { mode, paused, magnify, showAxes, showHeart, group, pApart };
  /** The average beat shown: the chosen group's, else the most common one. */
  const pick = (live: LiveVcg) => live.groups[settings.current.group] ?? live.template;
  /** The slowed replay: where in the average beat it is (s from the R peak). */
  const play = useRef({ rel: NaN, last: 0, shown: null as number | null });
  const loops = useRef<{ build: (t: Template | null, magnify: boolean) => void } | null>(null);
  const statusRef = useRef(status);
  statusRef.current = status;

  useEffect(() => {
    const el = box.current!;
    const root = new THREE.Group();
    let loops2d: Loop[] = [];
    let unit = 1000;            // µV of the largest vector
    let scale = REACH / unit;   // scene units per µV

    // --- 3D: a heart for orientation (off unless asked), the body axes ---
    const heart = createHeart({ ghost: true });
    heart.group.scale.setScalar(0.55);
    root.add(heart.group);

    const axisLabels: THREE.Sprite[] = [];
    const axisMaterial = new THREE.LineBasicMaterial({ color: 0x8a8aa0, transparent: true, opacity: 0.5 });
    for (const [a, b, names] of [
      [[-1, 0, 0], [1, 0, 0], ["Right", "Left"]],
      [[0, -1, 0], [0, 1, 0], ["Feet", "Head"]],
      [[0, 0, -1], [0, 0, 1], ["Back", "Front"]],
    ] as [number[], number[], string[]][]) {
      const from = new THREE.Vector3(...a).multiplyScalar(AXIS), to = new THREE.Vector3(...b).multiplyScalar(AXIS);
      root.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([from, to]), axisMaterial));
      names.forEach((name, k) => {
        const sprite = label(name, "#c9c6d8", 0.2);
        sprite.position.copy(k ? to : from).multiplyScalar(1.1);
        root.add(sprite);
        axisLabels.push(sprite);
      });
    }

    // --- 3D: the loops of the average beat, rebuilt once per beat ---
    const loopGroup = new THREE.Group();
    root.add(loopGroup);
    const build = (t: Template | null, magnifyP: boolean, withP = true) => {
      loopGroup.traverse((o) => {
        if (o instanceof THREE.Mesh) { o.geometry.dispose(); (o.material as THREE.Material).dispose(); }
      });
      loopGroup.clear();
      loops2d = t ? loopsOf(t, magnifyP, withP) : [];
      unit = 1000;
      if (t) {
        unit = 100;
        for (const loop of loops2d) for (const p of loop.points) unit = Math.max(unit, length(p));
      }
      scale = REACH / unit;
      for (const loop of loops2d) {
        if (loop.points.length < 4) continue;
        const color = new THREE.Color(COLORS[loop.wave]);
        const curve = new THREE.CatmullRomCurve3(loop.points.map((p) => toScene(p, scale)));
        loopGroup.add(new THREE.Mesh(
          new THREE.TubeGeometry(curve, loop.points.length * 2, loop.wave === "QRS" ? 0.024 : 0.02, 8, false),
          new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 0.45, roughness: 0.4, transparent: true }),
        ));
        loopGroup.children[loopGroup.children.length - 1].userData.wave = loop.wave;
      }
    };
    loops.current = { build: (t, m) => build(t, m, !(settings.current.pApart && settings.current.group === pacedNow())) };
    const pacedNow = () => pacedGroup(vcg.current.groups, statusRef.current?.pacing);

    // --- 3D: the arrow, the glowing tip and its comet ---
    const arrowMaterial = new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xffffff, emissiveIntensity: 0.3, roughness: 0.3 });
    const shaft = new THREE.Mesh(new THREE.CylinderGeometry(0.022, 0.022, 1, 16), arrowMaterial);
    const head = new THREE.Mesh(new THREE.ConeGeometry(0.06, 0.16, 20), arrowMaterial);
    const arrow = new THREE.Group();
    arrow.add(shaft, head);
    root.add(arrow);
    const tipMaterial = new THREE.MeshBasicMaterial({ color: 0xffffff });
    const tipBall = new THREE.Mesh(new THREE.SphereGeometry(0.06, 20, 14), tipMaterial);
    root.add(tipBall);
    const trailPositions = new Float32Array(TRAIL_N * 3);
    const trailColors = new Float32Array(TRAIL_N * 3);
    const trailGeometry = new THREE.BufferGeometry();
    trailGeometry.setAttribute("position", new THREE.BufferAttribute(trailPositions, 3));
    trailGeometry.setAttribute("color", new THREE.BufferAttribute(trailColors, 3));
    const trail3d = new THREE.Line(trailGeometry, new THREE.LineBasicMaterial({ vertexColors: true }));
    root.add(trail3d);

    const up = new THREE.Vector3(0, 1, 0), tip = new THREE.Vector3(), color = new THREE.Color(), dark = new THREE.Color(0x0c0d12);
    const toCamera = new THREE.Vector3(), fromCentre = new THREE.Vector3();
    const v: Vec3 = [0, 0, 0];
    const trail: { v: Vec3; wave: Wave }[] = Array.from({ length: TRAIL_N }, () => ({ v: [0, 0, 0] as Vec3, wave: "rest" as Wave }));
    let lastText = "";

    const frame = (time: number) => {
      const live = vcg.current;
      const t = pick(live);
      const set = settings.current;
      heart.group.visible = set.showHeart;

      // --- Which moment to show, and the vector then ---
      let wave: Wave | null = null, rel: number | null = null, have = false;
      const tipV: Vec3 = [0, 0, 0];
      if (t && (set.mode === "slow" || set.paused)) {
        const { from, loop } = replayLoop(t);
        const p = play.current;
        if (Number.isNaN(p.rel)) p.rel = from;
        if (!set.paused) p.rel += Math.min(0.1, (time - p.last) / 1000) / SLOW;
        if (p.rel < from || p.rel > from + loop) p.rel = from + ((((p.rel - from) % loop) + loop) % loop);
        rel = p.rel;
        wave = waveAt(t, rel);
        const g = gainOf(wave, set.magnify);
        templateAt(t, rel, v);
        tipV[0] = v[0] * g; tipV[1] = v[1] * g; tipV[2] = v[2] * g;
        for (let k = 0; k < TRAIL_N; k++) {
          const at = rel - ((TRAIL_N - 1 - k) * TRAIL_S) / (TRAIL_N - 1);
          const w = waveAt(t, at), gk = gainOf(w, set.magnify);
          templateAt(t, at, v);
          trail[k].wave = w;
          trail[k].v[0] = v[0] * gk; trail[k].v[1] = v[1] * gk; trail[k].v[2] = v[2] * gk;
        }
        have = true;
      } else {
        const n = live.playhead(time);
        if (n !== null && live.at(n, v)) {
          const phase = phaseAt(live, n);
          wave = phase?.wave ?? null;
          rel = phase ? phase.sinceR : null;
          const g = gainOf(wave ?? "rest", set.magnify);
          tipV[0] = v[0] * g; tipV[1] = v[1] * g; tipV[2] = v[2] * g;
          const step = (TRAIL_S * live.fs) / (TRAIL_N - 1);
          for (let k = 0; k < TRAIL_N; k++) {
            const at = n - (TRAIL_N - 1 - k) * step;
            const w = phaseAt(live, at)?.wave ?? "rest", gk = gainOf(w, set.magnify);
            trail[k].wave = w;
            if (live.at(at, v)) { trail[k].v[0] = v[0] * gk; trail[k].v[1] = v[1] * gk; trail[k].v[2] = v[2] * gk; }
            else trail[k].v[0] = trail[k].v[1] = trail[k].v[2] = 0;
          }
          have = true;
        }
      }
      play.current.last = time;
      play.current.shown = rel;

      // --- 3D ---
      if (stage) {
        toCamera.copy(stage.camera.position).normalize();
        for (const sprite of axisLabels) {
          const along = Math.abs(fromCentre.copy(sprite.position).normalize().dot(toCamera));
          (sprite.material as THREE.SpriteMaterial).opacity = Math.min(1, Math.max(0, (0.95 - along) * 4));
        }
      }
      const current = wave === "P" || wave === "QRS" || wave === "T" ? wave : null;
      for (const mesh of loopGroup.children) {
        const m = (mesh as THREE.Mesh).material as THREE.MeshStandardMaterial;
        m.opacity = !current || mesh.userData.wave === current ? 1 : 0.3;
      }
      const c = colorOf(wave);
      arrow.visible = tipBall.visible = trail3d.visible = have;
      if (have) {
        toScene(tipV, scale, tip);
        const len = tip.length();
        arrow.visible = len > 0.03;
        if (arrow.visible) {
          const headLength = Math.min(0.16, len * 0.5);
          shaft.scale.set(1, Math.max(0.001, len - headLength), 1);
          shaft.position.set(0, (len - headLength) / 2, 0);
          head.scale.setScalar(headLength / 0.16);
          head.position.set(0, len - headLength / 2, 0);
          arrow.quaternion.setFromUnitVectors(up, tip.clone().normalize());
        }
        tipBall.position.copy(tip);
        tipMaterial.color.set(c);
        for (let k = 0; k < TRAIL_N; k++) {
          toScene(trail[k].v, scale, tip);
          trailPositions.set([tip.x, tip.y, tip.z], k * 3);
          color.set(colorOf(trail[k].wave)).lerp(dark, 1 - k / (TRAIL_N - 1));
          trailColors.set([color.r, color.g, color.b], k * 3);
        }
        trailGeometry.attributes.position.needsUpdate = true;
        trailGeometry.attributes.color.needsUpdate = true;
      }

      // --- The flat views and the strip ---
      const f: Frame = {
        loops: loops2d,
        unit,
        wave,
        tip: have ? tipV : null,
        trail,
        qrsAxis: t?.qrsMean ?? null,
        tAxis: t?.tMean ?? null,
        showAxes: set.showAxes,
      };
      PLANES.forEach((plane, k) => drawPlane(planeCanvases.current[k], plane, f));
      drawStrip(strip.current, t, rel);

      // --- What is happening, in words ---
      const [head_, body] = !t ? ["Waiting for the first beats…", "The loops appear once a few beats have been averaged."]
        : wave ? WAVE_TEXT[wave] : ["", ""];
      if (head_ !== lastText) {
        lastText = head_;
        if (title.current) title.current.textContent = head_;
        if (sub.current) sub.current.textContent = body;
        now.current?.style.setProperty("--wave", c);
      }
    };

    const stage = createStage(el, frame, DISTANCE);
    stage.scene.add(root);
    stage.camera.position.set(-3.2, 2.0, 5.2).setLength(DISTANCE);
    loops.current.build(pick(vcg.current), settings.current.magnify);
    return () => {
      loops.current = null;
      heart.dispose();
      stage.dispose();
    };
  }, [vcg]);

  // A new average beat, or P magnified or not: build the loops again
  useEffect(() => {
    loops.current?.build(vcg.current.groups[group] ?? vcg.current.template, magnify);
  }, [version, magnify, vcg, group, pApart]);

  const groups = vcg.current.groups;
  const pacedIdx = pacedGroup(groups, pacing);
  const t = groups[group] ?? vcg.current.template;
  const showingPaced = group === pacedIdx || (pacedIdx >= 0 && groups.length === 1);

  // Pause where it is: in live mode, at the same moment of the average beat
  const togglePause = () => {
    if (paused) { setPaused(false); return; }
    const shown = play.current.shown;
    if (mode === "live" && shown !== null) play.current.rel = shown;
    setMode("slow");
    setPaused(true);
  };
  const scrubTo = (e: PointerEvent<HTMLCanvasElement>) => {
    if (!t) return;
    const r = e.currentTarget.getBoundingClientRect();
    play.current.rel = stripTimeAt(t, e.clientX - r.left, r.width);
    setMode("slow");
    setPaused(true);
  };
  const onStripKey = (e: KeyboardEvent<HTMLCanvasElement>) => {
    if (!t) return;
    const step = e.key === "ArrowRight" ? 0.004 : e.key === "ArrowLeft" ? -0.004 : 0;
    if (e.key === " ") { e.preventDefault(); togglePause(); return; }
    if (!step) return;
    e.preventDefault();
    const { from, to } = stripRange(t);
    const base = Number.isNaN(play.current.rel) ? from : play.current.rel;
    play.current.rel = Math.max(from, Math.min(to, base + step * (e.shiftKey ? 5 : 1)));
    setMode("slow");
    setPaused(true);
  };

  return (
    <>
      <StatusBar stream={stream} status={status}>
        <PlayToggle mode={mode} slower={SLOW} onChange={(m) => { setMode(m); setPaused(false); }} />
        {groups.length > 1 && (
          <div className="segmented" role="group" aria-label="Which beats">
            {groups.map((g, k) => (
              <button key={k} type="button" aria-pressed={group === k} onClick={() => setGroup(k)}>
                {pacedIdx < 0 ? (k === 0 ? "Usual beats" : "Other beats") : k === pacedIdx ? "Paced beats" : "Own beats"} ({g.beats})
              </button>
            ))}
          </div>
        )}
      </StatusBar>
      <div className="vcg">
        <div className="vcg-main">
          <div className="vcg-now" ref={now}>
            <button type="button" className="vcg-pause" onClick={togglePause} aria-label={paused ? "Play" : "Pause"}>
              {paused ? <Play size={18} /> : <Pause size={18} />}
            </button>
            <div>
              <div className="vcg-now-title" ref={title} aria-live="polite" />
              <div className="vcg-now-sub" ref={sub} />
            </div>
          </div>

          <div className="vcg-grid">
            {PLANES.map((plane, k) => (
              <figure className="vcg-card" key={plane.id}>
                <figcaption><b>{plane.title}</b> <span>{plane.note}</span></figcaption>
                <canvas ref={(c) => { planeCanvases.current[k] = c; }} aria-label={`The loops ${plane.title.toLowerCase()}`} />
              </figure>
            ))}
            <figure className="vcg-card vcg-3d" ref={box} aria-label="The loops in 3D. Drag to turn, scroll to zoom.">
              <figcaption><b>In 3D</b> <span>drag to turn, scroll to zoom</span></figcaption>
            </figure>
          </div>

          <div className="vcg-card vcg-strip">
            <canvas
              ref={strip}
              tabIndex={0}
              aria-label="The average beat of lead II. Click or drag to choose a moment; arrow keys step, space plays or pauses."
              onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); scrubTo(e); }}
              onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) scrubTo(e); }}
              onKeyDown={onStripKey}
            />
            <span className="vcg-strip-hint">Click or drag the beat to step through it</span>
          </div>
        </div>

        <aside className="heart3d-panel">
          <h2>What this shows</h2>
          <p>
            Every heart cell that switches on is a tiny battery. Added together at each moment, they make{" "}
            <b>one arrow</b>: which way the heart's electricity points and how strong it is.
          </p>
          <p>
            During one beat the arrow's tip draws three loops. The ECG you know is this arrow seen along one
            line: lead II is roughly its shadow on the dotted line in the front view.
          </p>
          <ul className="heart3d-legend">
            <li><span style={{ background: COLORS.P }} />P loop: the atria are activated{magnify ? ` (drawn ${P_GAIN}× larger)` : ""}</li>
            <li><span style={{ background: COLORS.QRS }} />QRS loop: the ventricles are activated</li>
            <li><span style={{ background: COLORS.T }} />T loop: the ventricles recover</li>
          </ul>
          <label className="heart3d-check">
            <input type="checkbox" checked={magnify} onChange={(e) => setMagnify(e.target.checked)} />
            Draw the P loop {P_GAIN}× larger
          </label>
          <label className="heart3d-check">
            <input type="checkbox" checked={showAxes} onChange={(e) => setShowAxes(e.target.checked)} />
            Show the QRS and T axes
          </label>
          <label className="heart3d-check">
            <input type="checkbox" checked={showHeart} onChange={(e) => setShowHeart(e.target.checked)} />
            Show a heart in 3D, for orientation
          </label>
          {showingPaced && pApart && (
            <p className="paced-note">
              No P loop here: {pacing?.av === "af" ? "the atria fibrillate, there are no P waves to average" :
                "the atria beat on their own, so their P waves fall at a different moment of every paced beat"}
              {pacing?.atrial_rate ? ` (atrial rate ${pacing.atrial_rate.toFixed(0)}/min, from the P waves found on the Monitor tab)` : ""}.
            </p>
          )}
          <Measures t={t} paced={showingPaced} />
          <p className="muted heart3d-small">
            {mode === "live"
              ? "Live: the arrow is your signal now, the loops the average of the last beats."
              : `The average of the last beats, played ${SLOW}× slower.`}{" "}
            The vector is worked out from the 12 leads with the Kors matrix, the usual way to get the Frank
            leads X, Y, Z from a 12 lead ECG.
          </p>
        </aside>
      </div>
    </>
  );
}

/** Where the waves point, from the average beat, with what each number means. */
function Measures({ t, paced = false }: { t: Template | null; paced?: boolean }) {
  if (!t) return <p className="muted">The measures appear after the first beats.</p>;
  const qrsAxis = frontalAxis(t.qrsMean);
  const tAxis = frontalAxis(t.tMean);
  const qrsT = angleBetween(t.qrsMean, t.tMean);
  return (
    <dl className="heart3d-measures vcg-measures">
      <dt>Heart rate</dt>
      <dd>{Math.round(60 / t.rr)} /min <span className="muted">· {t.beats} beats averaged</span></dd>
      <dt>QRS axis</dt>
      <dd>
        {qrsAxis.toFixed(0)}° <span className="muted">· {paced ? "paced beats: shown, not rated" : axisWords(qrsAxis)}</span>
        <small>Main direction of the ventricles' activation, in the front view. 0° points left, 90° to the feet.</small>
      </dd>
      <dt>T axis</dt>
      <dd>{tAxis.toFixed(0)}°<small>Main direction of their recovery.</small></dd>
      <dt>QRS–T angle</dt>
      <dd>
        {qrsT.toFixed(0)}° {!paced && <span className="muted">· {qrsT < 60 ? "narrow" : qrsT < 100 ? "borderline" : "wide"}</span>}
        <small>{paced ? "How far recovery and activation point apart, in 3D. Paced beats turn the T wave by themselves: no usual range applies."
          : "How far recovery and activation point apart, in 3D. Usually under about 60–100°."}</small>
      </dd>
      <dt>Largest vector</dt>
      <dd>
        {(length(t.qrsPeak) / 1000).toFixed(2)} mV <span className="muted">· {direction(t.qrsPeak)}</span>
        <small>The longest arrow of the QRS. It also depends on where the electrodes sit.</small>
      </dd>
    </dl>
  );
}

/** The usual words for the frontal QRS axis. Rough limits, as in most textbooks. */
function axisWords(deg: number) {
  if (deg >= -30 && deg <= 90) return "normal (−30° to 90°)";
  if (deg < -30 && deg >= -90) return "left axis";
  if (deg > 90 && deg <= 180) return "right axis";
  return "extreme axis";
}

/** Which ways a vector points, largest part first. */
function direction(v: Vec3) {
  const parts = [
    [v[0], "left", "right"],
    [v[1], "down", "up"],
    [v[2], "back", "front"],
  ] as [number, string, string][];
  const total = length(v);
  return parts
    .filter(([c]) => Math.abs(c) > 0.25 * total)
    .sort((a, b) => Math.abs(b[0]) - Math.abs(a[0]))
    .map(([c, pos, neg]) => (c > 0 ? pos : neg))
    .join(", ");
}
