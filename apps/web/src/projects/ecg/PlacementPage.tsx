import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { CSSProperties, KeyboardEvent, PointerEvent } from "react";
import { Maximize, Minus, Plus } from "lucide-react";
import rendered from "./placement/views.json";

// Every render, by its path: ./placement/<body>/<view>.webp
const IMAGES = import.meta.glob<string>("./placement/*/*.webp", { eager: true, import: "default" });

/**
 * Where the ten stickers of the 12 lead ECG go (Mason-Likar: the limb electrodes sit on the
 * torso). Three bodies (a woman with smaller breasts, one with larger breasts, a man) are rendered
 * by docs/figures/make_placement_ecg.py from four sides, with the stickers on them at true size.
 * This page lays the labels over the images and lets you zoom in.
 */

type Kind = "ref" | "bias" | "limb" | "chest";

type Electrode = {
  id: string;
  input: string;   // where its cable goes on the PiEEG-8
  kind: Kind;
  where: string;
  withBreasts?: string;   // what changes on a body with breasts
};

// One color per kind of input, as on the sticker rims in the images (make_placement_ecg.py).
// The limb blue is lighter here: it has to be readable as text on the dark stage.
const COLORS: Record<Kind, string> = {
  ref: "#22d3ff",
  bias: "#c792ff",
  limb: "#8f8fff",
  chest: "#ff7a6b",
};

const ELECTRODES: Electrode[] = [
  { id: "RA", input: "REF", kind: "ref", where: "Right side, in the hollow just below the collarbone, towards the shoulder." },
  { id: "LA", input: "Channel 1", kind: "limb", where: "Left side, in the hollow just below the collarbone, towards the shoulder." },
  { id: "LL", input: "Channel 2", kind: "limb", where: "Left lower abdomen, below the front fold of the armpit, half way between the lowest rib and the hip bone." },
  { id: "RL", input: "BIAS", kind: "bias", where: "Right lower abdomen, the mirror image of LL." },
  { id: "V1", input: "Channel 3", kind: "chest", where: "4th space between the ribs, at the right edge of the breastbone." },
  { id: "V2", input: "Channel 4", kind: "chest", where: "4th space between the ribs, at the left edge of the breastbone." },
  {
    id: "V3", input: "Channel 5", kind: "chest",
    where: "Exactly half way between V2 and V4.",
    withBreasts: "This can be on the inner part of the breast. That is where it belongs, as long as it is not on the nipple.",
  },
  {
    id: "V4", input: "Channel 6", kind: "chest",
    where: "5th space between the ribs, straight below the middle of the left collarbone.",
    withBreasts: "Lift the breast and place it on the chest wall underneath, just below the fold. Never on the breast.",
  },
  {
    id: "V5", input: "Channel 7", kind: "chest",
    where: "Same height as V4, straight below the front fold of the left armpit.",
    withBreasts: "Under the breast like V4, not on it.",
  },
  {
    id: "V6", input: "Channel 8", kind: "chest",
    where: "Same height as V4, straight below the middle of the left armpit.",
    withBreasts: "Under the breast like V4, not on it.",
  },
];

type Spot = { x: number; y: number; facing: number; label: number[] };
type View = { id: string; name: string; hint: string; image: string; width: number; height: number; electrodes: Record<string, Spot> };
type Body = { id: string; name: string; breasts: boolean; note: string; views: View[] };

const VIEW_NAMES: Record<string, { name: string; hint: string }> = {
  "right-front": { name: "Right front", hint: "Seen from the person's front right." },
  front: { name: "Front", hint: "The person's left side is on your right." },
  "left-front": { name: "Left front", hint: "Seen from the person's front left." },
  left: { name: "Left side", hint: "Seen from the person's left." },
};

const BODY_NAMES: Record<string, { name: string; breasts: boolean; note: string }> = {
  "woman-small": {
    name: "Woman, smaller breasts",
    breasts: true,
    note: "V4, V5 and V6 go under the left breast, on the chest wall. V3 stays half way between V2 and V4, even if that is on the breast.",
  },
  "woman-large": {
    name: "Woman, larger breasts",
    breasts: true,
    note: "Lift the left breast: V4, V5 and V6 go on the chest wall underneath, just below the fold. V3 stays half way between V2 and V4, on the inner part of the breast.",
  },
  man: {
    name: "Man",
    breasts: false,
    note: "No breast tissue in the way: every chest electrode sits directly on its space between the ribs.",
  },
};

const BODIES: Body[] = rendered.bodies.map((body) => ({
  id: body.id,
  ...BODY_NAMES[body.id],
  views: body.views.map((v) => ({
    ...v,
    ...VIEW_NAMES[v.id],
    image: IMAGES[`./placement/${body.id}/${v.id}.webp`],
    electrodes: v.electrodes as unknown as Record<string, Spot>,
  })),
}));
const PX_PER_MM = rendered.pxPerMm;
const STICKER_R = (rendered.stickerMm / 2) * PX_PER_MM;   // image px
const LABEL_HALF = rendered.labelHalf;                    // screen px, half a label's width and height
const LABEL_GAP = rendered.labelGap;
const MAX_SCALE = 1.5;        // screen px per image px
const CLOSE_UP_MM = 240;      // how much of the body a close-up shows
const FACING_YOU = 0.7;       // from here on (1 = seen straight on) a sticker is shown well enough

/** Image px (x, y) is drawn at screen px (x * s + tx, y * s + ty). */
type Camera = { s: number; tx: number; ty: number };
type Size = { w: number; h: number };

function fit(view: View, size: Size): Camera {
  const s = Math.min(size.w / view.width, size.h / view.height) * 0.96;
  return { s, tx: (size.w - view.width * s) / 2, ty: (size.h - view.height * s) / 2 };
}

/** Keeps the zoom between the whole body and MAX_SCALE, and the body under the middle of the stage. */
function clamp(c: Camera, view: View, size: Size): Camera {
  const s = Math.min(Math.max(c.s, fit(view, size).s), MAX_SCALE);
  const within = (t: number, image: number, stage: number) =>
    Math.min(Math.max(t, stage / 2 - image * s), stage / 2);
  return { s, tx: within(c.tx, view.width, size.w), ty: within(c.ty, view.height, size.h) };
}

function zoomAt(c: Camera, factor: number, x: number, y: number, view: View, size: Size): Camera {
  const s = Math.min(Math.max(c.s * factor, fit(view, size).s), MAX_SCALE);
  const k = s / c.s;
  return clamp({ s, tx: x - (x - c.tx) * k, ty: y - (y - c.ty) * k }, view, size);
}

function closeUp(spot: Spot, view: View, size: Size): Camera {
  const s = Math.min(Math.min(size.w, size.h) / (CLOSE_UP_MM * PX_PER_MM), MAX_SCALE);
  return clamp({ s, tx: size.w / 2 - spot.x * s, ty: size.h / 2 - spot.y * s }, view, size);
}

export function PlacementPage() {
  const stage = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<Size | null>(null);
  const [bodyId, setBodyId] = useState(BODIES[0].id);
  const [viewId, setViewId] = useState("front");
  const [camera, setCamera] = useState<Camera | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const body = BODIES.find((b) => b.id === bodyId)!;
  const VIEWS = body.views;
  const view = VIEWS.find((v) => v.id === viewId)!;

  // What the event handlers read: always the latest values, without re-attaching them.
  const now = useRef({ view, size, camera });
  now.current = { view, size, camera };
  const flight = useRef(0);
  const pointers = useRef(new Map<number, { x: number; y: number }>());

  const move = useCallback((change: (c: Camera, view: View, size: Size) => Camera) => {
    cancelAnimationFrame(flight.current);
    setCamera((c) => {
      const { view, size } = now.current;
      return c && size ? change(c, view, size) : c;
    });
  }, []);

  /** Glide to a camera position, or jump if the system asks for reduced motion. */
  const flyTo = useCallback((to: Camera, from: Camera | null) => {
    cancelAnimationFrame(flight.current);
    if (!from || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setCamera(to);
      return;
    }
    const start = performance.now();
    const step = (t: number) => {
      const p = Math.min((t - start) / 350, 1);
      const e = 1 - (1 - p) ** 3;
      // the zoom glides in equal ratios, so it looks even from far away to close up
      const s = from.s * (to.s / from.s) ** e;
      const w = to.s === from.s ? e : (s - from.s) / (to.s - from.s);
      setCamera({ s, tx: from.tx + (to.tx - from.tx) * w, ty: from.ty + (to.ty - from.ty) * w });
      if (p < 1) flight.current = requestAnimationFrame(step);
    };
    flight.current = requestAnimationFrame(step);
  }, []);

  useLayoutEffect(() => {
    const el = stage.current!;
    const measure = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(flight.current);
    };
  }, []);

  // The first size, and every later one: the whole body stays the whole body, a close-up stays valid.
  const sizeBefore = useRef<Size | null>(null);
  useLayoutEffect(() => {
    if (!size) return;
    const before = sizeBefore.current;
    sizeBefore.current = size;
    const view = now.current.view;
    setCamera((c) =>
      c && before && c.s > fit(view, before).s * 1.001 ? clamp(c, view, size) : fit(view, size));
  }, [size]);

  // The wheel zooms at the pointer. React's own wheel handler cannot stop the page from scrolling.
  useEffect(() => {
    const el = stage.current!;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const box = el.getBoundingClientRect();
      const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015));
      move((c, view, size) => zoomAt(c, factor, e.clientX - box.left, e.clientY - box.top, view, size));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [move]);

  const showView = (id: string) => {
    const next = VIEWS.find((v) => v.id === id)!;
    if (!size || next === view) return;
    cancelAnimationFrame(flight.current);
    setViewId(id);
    const spot = selected ? next.electrodes[selected] : undefined;
    setCamera(spot ? closeUp(spot, next, size) : fit(next, size));
  };

  /** Another body, same view: the close-up follows the chosen electrode to where it is on that body. */
  const showBody = (id: string) => {
    const next = BODIES.find((b) => b.id === id)!;
    if (!size || next === body) return;
    cancelAnimationFrame(flight.current);
    const nextView = next.views.find((v) => v.id === viewId)!;
    const spot = selected ? nextView.electrodes[selected] : undefined;
    setBodyId(id);
    setCamera((c) =>
      spot ? closeUp(spot, nextView, size)
        : c && c.s > fit(view, size).s * 1.001 ? clamp(c, nextView, size) : fit(nextView, size));
  };

  /** Zoom in on one electrode: in this view if it faces you here, otherwise in the view where it does. */
  const show = (id: string) => {
    if (!size) return;
    setSelected(id);
    const here = view.electrodes[id];
    if (here && here.facing >= FACING_YOU) {
      flyTo(closeUp(here, view, size), camera);
      return;
    }
    const best = VIEWS.filter((v) => v.electrodes[id])
      .sort((a, b) => b.electrodes[id].facing - a.electrodes[id].facing)[0];
    if (best === view) {
      flyTo(closeUp(best.electrodes[id], view, size), camera);
      return;
    }
    cancelAnimationFrame(flight.current);
    setViewId(best.id);
    setCamera(closeUp(best.electrodes[id], best, size));
  };

  const reset = () => {
    setSelected(null);
    if (size) flyTo(fit(view, size), camera);
  };

  const zoomBy = (factor: number) => {
    if (size && camera) flyTo(zoomAt(camera, factor, size.w / 2, size.h / 2, view, size), camera);
  };

  // One finger or the mouse drags the body, two fingers zoom it.
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if ((e.target as Element).closest("button")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const held = pointers.current;
    const before = held.get(e.pointerId);
    if (!before) return;
    const box = e.currentTarget.getBoundingClientRect();
    if (held.size === 1) {
      const dx = e.clientX - before.x;
      const dy = e.clientY - before.y;
      move((c, view, size) => clamp({ ...c, tx: c.tx + dx, ty: c.ty + dy }, view, size));
    } else if (held.size === 2) {
      const other = [...held.entries()].find(([id]) => id !== e.pointerId)![1];
      const apart = (p: { x: number; y: number }) => Math.hypot(p.x - other.x, p.y - other.y);
      const factor = apart({ x: e.clientX, y: e.clientY }) / Math.max(apart(before), 1);
      const cx = (e.clientX + other.x) / 2 - box.left;
      const cy = (e.clientY + other.y) / 2 - box.top;
      move((c, view, size) => zoomAt(c, factor, cx, cy, view, size));
    }
    held.set(e.pointerId, { x: e.clientX, y: e.clientY });
  };
  const onPointerUp = (e: PointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget) return;
    const pan = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] }[e.key];
    if (pan) move((c, view, size) => clamp({ ...c, tx: c.tx + pan[0], ty: c.ty + pan[1] }, view, size));
    else if (e.key === "+" || e.key === "=") zoomBy(1.5);
    else if (e.key === "-") zoomBy(1 / 1.5);
    else if (e.key === "0") reset();
    else return;
    e.preventDefault();
  };

  const marked = hovered ?? selected;

  return (
    <div className="placement">
      <div
        className="placement-stage"
        ref={stage}
        tabIndex={0}
        role="group"
        aria-label="Body with the ten ECG electrodes. Drag to move, scroll to zoom."
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onDoubleClick={(e) => {
          if ((e.target as Element).closest("button")) return;
          const box = e.currentTarget.getBoundingClientRect();
          if (size && camera)
            flyTo(zoomAt(camera, 2, e.clientX - box.left, e.clientY - box.top, view, size), camera);
        }}
        onKeyDown={onKeyDown}
      >
        {camera && (
          <>
            <img
              className="placement-body"
              src={view.image}
              width={view.width}
              height={view.height}
              alt=""
              draggable={false}
              style={{ transform: `translate(${camera.tx}px, ${camera.ty}px) scale(${camera.s})` }}
            />
            {ELECTRODES.map((electrode) => {
              const spot = view.electrodes[electrode.id];
              if (!spot) return null;
              const x = camera.tx + spot.x * camera.s;
              const y = camera.ty + spot.y * camera.s;
              const r = STICKER_R * camera.s;
              // as far out as the label's own size in that direction asks for (make_placement_ecg.py)
              const [dx, dy] = spot.label;
              const away = r + LABEL_GAP + Math.abs(dx) * LABEL_HALF[0] + Math.abs(dy) * LABEL_HALF[1];
              const isMarked = marked === electrode.id;
              const style = { "--kind": COLORS[electrode.kind] } as CSSProperties;
              return (
                <div key={electrode.id} style={style}>
                  {isMarked && (
                    <span
                      className="placement-ring"
                      style={{ left: x, top: y, width: 2 * r + 12, height: 2 * r + 12 }}
                    />
                  )}
                  <button
                    type="button"
                    className={isMarked ? "placement-label marked" : "placement-label"}
                    style={{ left: x + dx * away, top: y + dy * away }}
                    onClick={() => show(electrode.id)}
                    onPointerEnter={() => setHovered(electrode.id)}
                    onPointerLeave={() => setHovered(null)}
                    aria-label={`${electrode.id}, ${electrode.input}: zoom in`}
                  >
                    {electrode.id}
                  </button>
                </div>
              );
            })}
          </>
        )}

        <div className="placement-views" role="group" aria-label="View">
          {VIEWS.map((v) => (
            <button
              key={v.id}
              type="button"
              className={v === view ? "current" : undefined}
              aria-pressed={v === view}
              onClick={() => showView(v.id)}
            >
              {v.name}
            </button>
          ))}
        </div>
        <p className="placement-hint">{view.hint}</p>
        <div className="placement-zoom">
          <button type="button" onClick={() => zoomBy(1.5)} aria-label="Zoom in" title="Zoom in">
            <Plus size={18} aria-hidden="true" />
          </button>
          <button type="button" onClick={() => zoomBy(1 / 1.5)} aria-label="Zoom out" title="Zoom out">
            <Minus size={18} aria-hidden="true" />
          </button>
          <button type="button" onClick={reset} aria-label="Show the whole body" title="Show the whole body">
            <Maximize size={16} aria-hidden="true" />
          </button>
        </div>
      </div>

      <aside className="placement-list">
        <h2>Mason–Likar placement</h2>
        <p className="muted">
          Ten stickers for the 12 lead ECG, with the arm and leg electrodes on the torso. Choose one to zoom in.
        </p>
        <div className="placement-bodies" role="group" aria-label="Body">
          {BODIES.map((b) => (
            <button
              key={b.id}
              type="button"
              className={b === body ? "current" : undefined}
              aria-pressed={b === body}
              onClick={() => showBody(b.id)}
            >
              {b.name}
            </button>
          ))}
        </div>
        <p className="placement-body-note">{body.note}</p>
        <ul>
          {ELECTRODES.map((electrode) => (
            <li key={electrode.id} style={{ "--kind": COLORS[electrode.kind] } as CSSProperties}>
              <button
                type="button"
                className={selected === electrode.id ? "current" : undefined}
                aria-pressed={selected === electrode.id}
                onClick={() => show(electrode.id)}
                onPointerEnter={() => setHovered(electrode.id)}
                onPointerLeave={() => setHovered(null)}
              >
                <span className="placement-dot" aria-hidden="true" />
                <span className="placement-id">{electrode.id}</span>
                <span className="placement-input">{electrode.input}</span>
                <span className="placement-where">
                  {electrode.where}
                  {body.breasts && electrode.withBreasts ? ` ${electrode.withBreasts}` : ""}
                </span>
              </button>
            </li>
          ))}
        </ul>
        <p className="muted placement-note">
          Stickers at true size (26 mm) on average adults. Find each spot on your own body by the
          landmarks, not by measuring the picture.
        </p>
      </aside>
    </div>
  );
}
