import { waveAt, type Template, type Vec3, type Wave } from "./vcg";

/**
 * The flat views of the vectorcardiogram on 2D canvases: the loops as seen from the front,
 * from above and from the right side, the way a VCG is printed and read, and the average
 * beat of lead II under them with the moment that is shown.
 */

export const COLORS = { P: "#f2b544", QRS: "#ff5a5f", T: "#4cc3d9", rest: "#c9c6d8" } as const;
export const colorOf = (wave: Wave | null) =>
  wave === "P" ? COLORS.P : wave === "QRS" ? COLORS.QRS : wave === "T" ? COLORS.T : COLORS.rest;

export type PlaneId = "front" | "above" | "side";

/** A plane: how a vector (Frank: x left, y feet, z back) lands on the screen (u right, v down). */
export type Plane = {
  id: PlaneId;
  title: string;
  note: string;
  uv: (v: Vec3) => [number, number];
  edges: { left: string; right: string; top: string; bottom: string };
};

export const PLANES: Plane[] = [
  {
    id: "front",
    title: "From the front",
    note: "frontal plane · what the limb leads see",
    uv: (v) => [v[0], v[1]],
    edges: { left: "Right", right: "Left", top: "Head", bottom: "Feet" },
  },
  {
    id: "above",
    title: "From above",
    note: "horizontal plane · what the chest leads see",
    uv: (v) => [v[0], -v[2]],
    edges: { left: "Right", right: "Left", top: "Back", bottom: "Front" },
  },
  {
    id: "side",
    title: "From the right side",
    note: "sagittal plane",
    uv: (v) => [-v[2], v[1]],
    edges: { left: "Back", right: "Front", top: "Head", bottom: "Feet" },
  },
];

/** One loop of the average beat, its points in µV (the P loop already magnified if asked). */
export type Loop = { wave: "P" | "QRS" | "T"; points: Vec3[] };

/** What a plane shows at one moment. */
export type Frame = {
  loops: Loop[];
  unit: number;                 // µV drawn at 85% of the half width
  wave: Wave | null;            // the wave being traced now
  tip: Vec3 | null;             // the vector now
  trail: { v: Vec3; wave: Wave }[];   // oldest first
  qrsAxis: Vec3 | null;
  tAxis: Vec3 | null;
  showAxes: boolean;
};

const FONT = "ui-sans-serif, system-ui, -apple-system, sans-serif";

/** Size the canvas to its box at the screen's resolution and clear it. */
export function prepare(canvas: HTMLCanvasElement | null) {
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

/** A step for the rings of the scale: 0.1, 0.2, 0.25 or 0.5 mV times a power of ten. */
function ringStep(unit: number) {
  const rough = unit / 2.2;
  const p = Math.pow(10, Math.floor(Math.log10(rough)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= rough) return m * p;
  return 10 * p;
}

export function drawPlane(canvas: HTMLCanvasElement | null, plane: Plane, f: Frame) {
  const c = prepare(canvas);
  if (!c) return;
  const { ctx, w, h } = c;
  // room for the title above and the direction names around
  const top = 58, bottom = 22;
  const cx = w / 2, cy = top + (h - top - bottom) / 2;
  const radius = Math.min(w / 2 - 52, (h - top - bottom) / 2);
  const k = (radius * 0.9) / f.unit;
  const at = (v: Vec3): [number, number] => {
    const [u, vv] = plane.uv(v);
    return [cx + u * k, cy + vv * k];
  };

  // --- The scale: rings every so many mV, and the cross through the centre ---
  const step = ringStep(f.unit);
  ctx.lineWidth = 1;
  ctx.strokeStyle = "rgba(255,255,255,0.08)";
  ctx.fillStyle = "rgba(255,255,255,0.35)";
  ctx.font = `11px ${FONT}`;
  for (let r = step, i = 1; r * k < radius * 1.05; r += step, i++) {
    ctx.beginPath();
    ctx.arc(cx, cy, r * k, 0, Math.PI * 2);
    ctx.stroke();
    if (i <= 2) ctx.fillText(`${+(r / 1000).toFixed(2)} mV`, cx - r * k * 0.71 - 34, cy - r * k * 0.71 - 3);
  }
  ctx.strokeStyle = "rgba(255,255,255,0.16)";
  ctx.beginPath();
  ctx.moveTo(cx - radius, cy); ctx.lineTo(cx + radius, cy);
  ctx.moveTo(cx, cy - radius); ctx.lineTo(cx, cy + radius);
  ctx.stroke();

  // Where the four directions are
  ctx.fillStyle = "rgba(232,233,245,0.75)";
  ctx.font = `600 12px ${FONT}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(plane.edges.top, cx, cy - radius - 10);
  ctx.fillText(plane.edges.bottom, cx, cy + radius + 10);
  ctx.textAlign = "left";
  ctx.fillText(plane.edges.left, 10, cy);
  ctx.textAlign = "right";
  ctx.fillText(plane.edges.right, w - 10, cy);

  // In the front view: the line lead II looks along, roughly
  if (plane.id === "front") {
    const a = (60 * Math.PI) / 180;
    ctx.save();
    ctx.setLineDash([2, 5]);
    ctx.strokeStyle = "rgba(255,255,255,0.22)";
    ctx.beginPath();
    ctx.moveTo(cx - Math.cos(a) * radius, cy - Math.sin(a) * radius);
    ctx.lineTo(cx + Math.cos(a) * radius, cy + Math.sin(a) * radius);
    ctx.stroke();
    ctx.restore();
    ctx.fillStyle = "rgba(255,255,255,0.4)";
    ctx.font = `11px ${FONT}`;
    ctx.textAlign = "left";
    ctx.fillText("lead II", cx + Math.cos(a) * radius * 0.92 + 6, cy + Math.sin(a) * radius * 0.92);
  }

  // --- The mean directions of the QRS and the T wave ---
  if (f.showAxes) {
    for (const [v, name, color] of [[f.qrsAxis, "QRS axis", COLORS.QRS], [f.tAxis, "T axis", COLORS.T]] as const) {
      if (!v) continue;
      const [u, vv] = plane.uv(v);
      const len = Math.hypot(u, vv);
      if (len < 1e-6) continue;
      const ex = cx + (u / len) * radius * 0.97, ey = cy + (vv / len) * radius * 0.97;
      ctx.save();
      ctx.globalAlpha = 0.55;
      ctx.setLineDash([6, 5]);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(ex, ey);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = color;
      ctx.font = `600 11px ${FONT}`;
      ctx.textAlign = u >= 0 ? "right" : "left";
      ctx.textBaseline = vv >= 0 ? "bottom" : "top";
      ctx.globalAlpha = 0.85;
      ctx.fillText(name, ex + (u >= 0 ? -4 : 4), ey + (vv >= 0 ? -4 : 4));
      ctx.globalAlpha = 1;
    }
  }

  // --- The loops of the average beat, with arrows for the way they run ---
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  for (const loop of f.loops) {
    const current = f.wave === loop.wave;
    const quiet = f.wave === "P" || f.wave === "QRS" || f.wave === "T";
    const color = COLORS[loop.wave];
    ctx.globalAlpha = current ? 1 : quiet ? 0.35 : 0.75;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = current ? 3 : 2;
    ctx.beginPath();
    loop.points.forEach((p, i) => {
      const [x, y] = at(p);
      if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
    });
    ctx.stroke();
    for (const frac of [0.3, 0.62]) arrowAlong(ctx, loop.points.map(at), frac, current ? 9 : 7);
  }
  ctx.globalAlpha = 1;

  // --- The vector now: the arrow from the centre, and the comet of its tip ---
  if (f.tip) {
    const pts = f.trail.map((p) => at(p.v));
    for (let i = 1; i < pts.length; i++) {
      const age = i / (pts.length - 1);
      ctx.strokeStyle = colorOf(f.trail[i].wave);
      ctx.globalAlpha = 0.15 + 0.85 * age;
      ctx.lineWidth = 2 + 4 * age;
      ctx.beginPath();
      ctx.moveTo(pts[i - 1][0], pts[i - 1][1]);
      ctx.lineTo(pts[i][0], pts[i][1]);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    const [tx, ty] = at(f.tip);
    const color = colorOf(f.wave);
    const len = Math.hypot(tx - cx, ty - cy);
    if (len > 6) {
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(tx, ty);
      ctx.stroke();
      arrowHead(ctx, cx, cy, tx, ty, 10, "#ffffff");
    }
    ctx.save();
    ctx.shadowColor = color;
    ctx.shadowBlur = 18;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(tx, ty, 5.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }
  ctx.fillStyle = "#ffffff";
  ctx.beginPath();
  ctx.arc(cx, cy, 2.5, 0, Math.PI * 2);
  ctx.fill();
}

/** A small arrow head on a polyline at a fraction of its length, pointing the way it runs. */
function arrowAlong(ctx: CanvasRenderingContext2D, pts: [number, number][], frac: number, size: number) {
  if (pts.length < 3) return;
  const lengths = [0];
  for (let i = 1; i < pts.length; i++) lengths.push(lengths[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  const total = lengths[lengths.length - 1];
  if (total < 30) return;
  const goal = total * frac;
  let i = 1;
  while (i < pts.length - 1 && lengths[i] < goal) i++;
  // the direction over a few pixels, not one step: smoother
  let j = i;
  while (j > 0 && lengths[i] - lengths[j] < 8) j--;
  arrowHead(ctx, pts[j][0], pts[j][1], pts[i][0], pts[i][1], size, ctx.strokeStyle as string);
}

function arrowHead(ctx: CanvasRenderingContext2D, x0: number, y0: number, x1: number, y1: number, size: number, color: string) {
  const a = Math.atan2(y1 - y0, x1 - x0);
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x1 - size * Math.cos(a - 0.45), y1 - size * Math.sin(a - 0.45));
  ctx.lineTo(x1 - size * Math.cos(a + 0.45), y1 - size * Math.sin(a + 0.45));
  ctx.closePath();
  ctx.fill();
}

// ---- The average beat of lead II, with the moment shown ----

/** The stretch of the average beat the strip shows, in s from the R peak. */
export function stripRange(t: Template) {
  const first = -t.pre / t.fs, last = (t.ii.length - 1) / t.fs + first;
  return { from: Math.max(first, t.pOn - 0.1), to: Math.min(last, t.tEnd + 0.12) };
}

export function drawStrip(canvas: HTMLCanvasElement | null, t: Template | null, rel: number | null) {
  const c = prepare(canvas);
  if (!c) return;
  const { ctx, w, h } = c;
  if (!t) {
    ctx.fillStyle = "rgba(232,233,245,0.5)";
    ctx.font = `13px ${FONT}`;
    ctx.fillText("The average beat appears after the first beats.", 14, h / 2);
    return;
  }
  const { from, to } = stripRange(t);
  const pad = 14;
  const px = (s: number) => pad + ((s - from) / (to - from)) * (w - 2 * pad);
  const top = 22;

  // the waves: a band and a name each
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `600 12px ${FONT}`;
  for (const [wave, a, b] of [["P", t.pOn, t.pOff], ["QRS", t.qrsOn, t.qrsOff], ["T", t.tOn, t.tEnd]] as const) {
    const color = COLORS[wave];
    const active = rel !== null && waveAt(t, rel) === wave;
    ctx.fillStyle = color;
    ctx.globalAlpha = active ? 0.3 : 0.14;
    ctx.fillRect(px(a), top, px(b) - px(a), h - top - 24);
    ctx.globalAlpha = 1;
    ctx.fillText(wave, (px(a) + px(b)) / 2, 11);
  }

  // the trace
  let unit = 200;
  for (let k = 0; k < t.ii.length; k++) unit = Math.max(unit, Math.abs(t.ii[k]));
  const mid = top + (h - top - 24) * 0.68, gain = ((h - top - 24) * 0.6) / unit;
  const yOf = (rel: number) => {
    const f = t.pre + rel * t.fs, k = Math.floor(f);
    if (k < 0 || k + 1 >= t.ii.length) return mid;
    return mid - (t.ii[k] + (t.ii[k + 1] - t.ii[k]) * (f - k)) * gain;
  };
  ctx.strokeStyle = "rgba(244,241,255,0.9)";
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  for (let x = pad; x <= w - pad; x += 1) {
    const s = from + ((x - pad) / (w - 2 * pad)) * (to - from);
    if (x === pad) ctx.moveTo(x, yOf(s)); else ctx.lineTo(x, yOf(s));
  }
  ctx.stroke();
  ctx.fillStyle = "rgba(232,233,245,0.55)";
  ctx.font = `11px ${FONT}`;
  ctx.textAlign = "left";
  ctx.fillText("Lead II, average beat", pad, h - 12);

  // the moment shown
  if (rel !== null && rel >= from && rel <= to) {
    const x = px(rel);
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(x, top - 4);
    ctx.lineTo(x, h - 24);
    ctx.stroke();
    const color = colorOf(waveAt(t, rel));
    ctx.save();
    ctx.shadowColor = color;
    ctx.shadowBlur = 12;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x, yOf(rel), 5, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }
}

/** Where on the strip (s from the R peak) a point x px from its left edge is. */
export function stripTimeAt(t: Template, x: number, width: number) {
  const { from, to } = stripRange(t);
  const pad = 14;
  return Math.max(from, Math.min(to, from + ((x - pad) / (width - 2 * pad)) * (to - from)));
}
