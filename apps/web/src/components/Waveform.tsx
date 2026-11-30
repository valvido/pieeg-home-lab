import type { Waveform as Kind } from "../projects";

const W = 200;
const H = 40;
const POINTS = 400;

const bump = (x: number, at: number, width: number) => Math.exp(-(((x - at) / width) ** 2));

/** A small repeatable random generator, so the EMG strip looks the same on every load. */
function seeded(seed: number) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Typical shape of each signal, x from 0 to 1, y roughly from -1 to 1. Drawings, not data. */
const SHAPES: Record<Kind, (x: number) => number> = {
  // three heartbeats: P wave, QRS complex, T wave
  ecg: (x) => {
    const t = (x * 3) % 1;
    return (
      0.12 * bump(t, 0.2, 0.05) -
      0.14 * bump(t, 0.36, 0.014) +
      1.0 * bump(t, 0.4, 0.018) -
      0.25 * bump(t, 0.44, 0.016) +
      0.3 * bump(t, 0.68, 0.08)
    );
  },
  // alpha rhythm that grows and fades, on a slow drift
  eeg: (x) =>
    0.75 * Math.sin(2 * Math.PI * 16 * x) * (0.25 + 0.75 * Math.sin(Math.PI * 2 * x) ** 2) +
    0.2 * Math.sin(2 * Math.PI * 1.5 * x + 1),
  // two bursts of fast activity on a quiet baseline
  emg: (() => {
    const random = seeded(7);
    const noise = Array.from({ length: POINTS + 1 }, () => random() * 2 - 1);
    return (x: number) =>
      noise[Math.round(x * POINTS)] * (0.06 + 0.94 * (bump(x, 0.3, 0.1) + bump(x, 0.74, 0.07)));
  })(),
};

const PATHS = Object.fromEntries(
  (Object.keys(SHAPES) as Kind[]).map((kind) => {
    const shape = SHAPES[kind];
    const middle = kind === "ecg" ? H * 0.7 : H / 2;   // the ECG mostly points up
    const scale = kind === "ecg" ? H * 0.6 : H * 0.42;
    let d = "";
    for (let i = 0; i <= POINTS; i++) {
      const x = i / POINTS;
      d += `${i ? "L" : "M"}${(x * W).toFixed(1)} ${(middle - shape(x) * scale).toFixed(1)}`;
    }
    return [kind, d];
  }),
) as Record<Kind, string>;

/** A decorative strip showing what the signal of a project typically looks like. */
export function Waveform({ kind }: { kind: Kind }) {
  return (
    <svg className="waveform" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
      <path d={PATHS[kind]} />
    </svg>
  );
}
