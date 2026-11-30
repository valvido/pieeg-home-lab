import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

/** The width of a box in px, following resizes. */
export function useWidth<T extends HTMLElement>(fallback = 300) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(el.clientWidth || fallback);
    const observer = new ResizeObserver(() => setWidth(el.clientWidth || fallback));
    observer.observe(el);
    return () => observer.disconnect();
  }, [fallback]);
  return [ref, width] as const;
}

function niceTicks(lo: number, hi: number, count = 4) {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / count;
  const step = [1, 2, 2.5, 5, 10].map((m) => m * 10 ** Math.floor(Math.log10(raw))).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(Number(v.toFixed(6)));
  return out;
}

function extent(values: (number | null)[], pad = 0.1): [number, number] {
  const v = values.filter((x): x is number => x !== null && Number.isFinite(x));
  if (!v.length) return [0, 1];
  let lo = Math.min(...v);
  let hi = Math.max(...v);
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const p = (hi - lo) * pad;
  return [lo - p, hi + p];
}

type Band = { from: number; to: number; label: string };

type LineProps = {
  data: [number, number | null][];
  height?: number;
  xDomain?: [number, number];
  yDomain?: [number, number];
  xFormat?: (x: number) => string;
  yFormat?: (y: number) => string;
  /** What the hover readout says for one point. */
  describe?: (x: number, y: number) => string;
  colorVar?: string;
  area?: boolean;
  bands?: Band[];
  label: string;
};

/** One series over x, with a crosshair and readout on hover. Gaps (null) break the line. */
export function LineChart({
  data, height = 120, xDomain, yDomain, xFormat = String, yFormat = String, describe, colorVar = "--trace",
  area = false, bands = [], label,
}: LineProps) {
  const [box, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const m = { l: 44, r: 8, t: 8, b: 20 };
  const w = Math.max(10, width - m.l - m.r);
  const h = height - m.t - m.b;
  const [x0, x1] = xDomain ?? extent(data.map((d) => d[0]), 0);
  const [y0, y1] = yDomain ?? extent(data.map((d) => d[1]));
  const sx = (x: number) => m.l + ((x - x0) / (x1 - x0 || 1)) * w;
  const sy = (y: number) => m.t + h - ((y - y0) / (y1 - y0 || 1)) * h;

  // runs of points without a gap: one line (and one filled area) each
  const runs: [number, number][][] = [];
  let run: [number, number][] = [];
  for (const [x, y] of data) {
    if (y === null) {
      if (run.length) runs.push(run);
      run = [];
    } else run.push([sx(x), sy(y)]);
  }
  if (run.length) runs.push(run);
  const line = (r: [number, number][]) => r.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const path = runs.map(line).join("");
  const fill = area
    ? runs.map((r) => `${line(r)}L${r[r.length - 1][0].toFixed(1)},${sy(y0)}L${r[0][0].toFixed(1)},${sy(y0)}Z`).join("")
    : "";

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = x0 + ((e.clientX - r.left - m.l) / w) * (x1 - x0);
    let best: number | null = null;
    data.forEach((d, i) => {
      if (d[1] === null) return;
      if (best === null || Math.abs(d[0] - x) < Math.abs(data[best][0] - x)) best = i;
    });
    setHover(best);
  };
  const point = hover !== null ? data[hover] : null;

  return (
    <div ref={box} className="chart">
      <svg width={width} height={height} role="img" aria-label={label} onPointerMove={onMove} onPointerLeave={() => setHover(null)}>
        {bands.map((b) => (
          <g key={b.label}>
            <rect className="chart-band" x={sx(Math.max(b.from, x0))} y={m.t} width={Math.max(0, sx(Math.min(b.to, x1)) - sx(Math.max(b.from, x0)))} height={h} />
            <text className="chart-band-label" x={(sx(Math.max(b.from, x0)) + sx(Math.min(b.to, x1))) / 2} y={m.t + 12} textAnchor="middle">
              {b.label}
            </text>
          </g>
        ))}
        {niceTicks(y0, y1, 3).map((t) => (
          <g key={`y${t}`}>
            <line className="chart-grid" x1={m.l} x2={m.l + w} y1={sy(t)} y2={sy(t)} />
            <text className="chart-tick" x={m.l - 6} y={sy(t) + 4} textAnchor="end">{yFormat(t)}</text>
          </g>
        ))}
        {niceTicks(x0, x1, Math.max(2, Math.floor(w / 90))).map((t) => (
          <text key={`x${t}`} className="chart-tick" x={sx(t)} y={height - 4} textAnchor="middle">{xFormat(t)}</text>
        ))}
        {area && <path d={fill} className="chart-area" style={{ fill: `var(${colorVar})` }} />}
        <path d={path} className="chart-line" style={{ stroke: `var(${colorVar})` }} />
        {point && point[1] !== null && (
          <g>
            <line className="chart-cross" x1={sx(point[0])} x2={sx(point[0])} y1={m.t} y2={m.t + h} />
            <circle cx={sx(point[0])} cy={sy(point[1])} r={4} className="chart-dot" style={{ fill: `var(${colorVar})` }} />
          </g>
        )}
      </svg>
      {point && point[1] !== null && (
        <div className="chart-tip" style={{ left: Math.min(width - 150, Math.max(0, sx(point[0]) + 8)) }}>
          {describe ? describe(point[0], point[1]) : `${xFormat(point[0])}: ${yFormat(point[1])}`}
        </div>
      )}
    </div>
  );
}

export const KIND_NAMES: Record<string, string> = {
  N: "Normal", S: "Early, usual shape", V: "Different shape (wide/early)", X: "Unclear or noise",
  P: "Paced", F: "Fusion (own and paced)",
};

function KindMark({ kind, x, y, r = 4 }: { kind: string; x: number; y: number; r?: number }) {
  if (kind === "V") return <rect className={`mark kind-${kind}`} x={x - r} y={y - r} width={2 * r} height={2 * r} rx={1} />;
  if (kind === "S") return <path className={`mark kind-${kind}`} d={`M${x},${y - r - 1}L${x + r + 1},${y + r}L${x - r - 1},${y + r}Z`} />;
  if (kind === "X") return <circle className={`mark kind-${kind}`} cx={x} cy={y} r={r - 0.5} />;
  if (kind === "P") return <path className={`mark kind-${kind}`} d={`M${x},${y - r - 1}L${x + r + 1},${y}L${x},${y + r + 1}L${x - r - 1},${y}Z`} />;
  if (kind === "F") return <path className={`mark kind-${kind}`} d={`M${x - r},${y - r}L${x + r},${y + r}M${x + r},${y - r}L${x - r},${y + r}`} style={{ stroke: "var(--emg)", strokeWidth: 2 }} />;
  return <circle className={`mark kind-${kind}`} cx={x} cy={y} r={r - 1} />;
}

export function KindLegend({ kinds = ["N", "S", "V", "X"] }: { kinds?: string[] }) {
  return (
    <div className="legend">
      {kinds.map((k) => (
        <span key={k}>
          <svg width={12} height={12} aria-hidden="true"><KindMark kind={k} x={6} y={6} r={4} /></svg>
          {k} {KIND_NAMES[k]}
        </span>
      ))}
    </div>
  );
}

/** Every beat distance of the last two minutes; shape and colour by the beat's label.
 * floorMs: the pacemaker's lower rate interval, drawn as a line. */
export function Tachogram({ t, rr, kind, floorMs = null }: { t: number[]; rr: number[]; kind: string[]; floorMs?: number | null }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const height = 150;
  const m = { l: 52, r: 8, t: 8, b: 20 };
  const w = Math.max(10, width - m.l - m.r);
  const h = height - m.t - m.b;
  const [y0, y1] = extent(floorMs ? [...rr, floorMs] : rr, 0.15);
  const sx = (x: number) => m.l + ((x + 120) / 120) * w;
  const sy = (y: number) => m.t + h - ((y - y0) / (y1 - y0)) * h;
  const normal = t.map((x, i) => (kind[i] === "N" || kind[i] === "P" ? `${sx(x).toFixed(1)},${sy(rr[i]).toFixed(1)}` : null));
  let d = "";
  normal.forEach((p, i) => {
    if (p) d += `${i && normal[i - 1] ? "L" : "M"}${p}`;
  });
  return (
    <div ref={box} className="chart">
      <svg width={width} height={height} role="img" aria-label="Beat to beat intervals of the last two minutes">
        {niceTicks(y0, y1, 3).map((v) => (
          <g key={v}>
            <line className="chart-grid" x1={m.l} x2={m.l + w} y1={sy(v)} y2={sy(v)} />
            <text className="chart-tick" x={m.l - 6} y={sy(v) + 4} textAnchor="end">{v} ms</text>
          </g>
        ))}
        {[-120, -90, -60, -30, 0].map((x) => (
          <text key={x} className="chart-tick" x={sx(x)} y={height - 4} textAnchor="middle">{x === 0 ? "now" : `${x} s`}</text>
        ))}
        {floorMs && (
          <g>
            <line className="chart-floor" x1={m.l} x2={m.l + w} y1={sy(floorMs)} y2={sy(floorMs)} />
            <text className="chart-tick" x={m.l + w - 4} y={sy(floorMs) - 4} textAnchor="end">
              lower rate, {(60000 / floorMs).toFixed(0)}/min
            </text>
          </g>
        )}
        <path d={d} className="chart-line thin" style={{ stroke: "var(--trace-raw)" }} />
        {t.map((x, i) => (
          <g key={i}>
            <KindMark kind={kind[i]} x={sx(x)} y={sy(rr[i])} r={kind[i] === "N" || kind[i] === "P" ? 3 : 5} />
            <circle cx={sx(x)} cy={sy(rr[i])} r={8} className="hit">
              <title>{`${rr[i]} ms (${(60000 / rr[i]).toFixed(0)} per min), ${-x.toFixed(0)} s ago: ${KIND_NAMES[kind[i]] ?? kind[i]}`}</title>
            </circle>
          </g>
        ))}
      </svg>
    </div>
  );
}

/** Each normal beat distance against the next one. */
export function Poincare({ pairs, sd1, sd2 }: { pairs: [number, number][]; sd1: number | null; sd2: number | null }) {
  const size = 220;
  const m = 36;
  const all = pairs.flat();
  const [lo, hi] = all.length ? extent(all, 0.1) : [600, 1200];
  const s = (v: number) => m + ((v - lo) / (hi - lo)) * (size - m - 8);
  const ticks = niceTicks(lo, hi, 3);
  return (
    <svg width={size} height={size} className="poincare" role="img" aria-label="Poincaré plot: each beat distance against the next">
      {ticks.map((v) => (
        <g key={v}>
          <line className="chart-grid" x1={m} x2={size - 8} y1={size - s(v) + m - 8} y2={size - s(v) + m - 8} />
          <text className="chart-tick" x={m - 4} y={size - s(v) + m - 4} textAnchor="end">{v}</text>
          <text className="chart-tick" x={s(v)} y={size - 2} textAnchor="middle">{v}</text>
        </g>
      ))}
      <line className="chart-identity" x1={s(lo)} y1={size - s(lo) + m - 8} x2={s(hi)} y2={size - s(hi) + m - 8} />
      {pairs.map(([a, b], i) => (
        <circle key={i} cx={s(a)} cy={size - s(b) + m - 8} r={2.5} className="mark kind-N">
          <title>{`${a} ms then ${b} ms`}</title>
        </circle>
      ))}
      {sd1 !== null && sd2 !== null && (
        <text className="chart-note" x={m + 6} y={14}>SD1 {sd1.toFixed(0)} · SD2 {sd2.toFixed(0)} ms</text>
      )}
    </svg>
  );
}

/** The stress score on its diverging scale, -3 (calmer) to +3 (much more activated). */
export function Gauge({ score, muted }: { score: number | null; muted: boolean }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const h = 46;
  const m = 10;
  const w = Math.max(10, width - 2 * m);
  const sx = (v: number) => m + ((v + 3) / 6) * w;
  const zones: [number, number, string, string][] = [
    [-3, -1, "zone-calm", "Calmer"], [-1, 1, "zone-base", "Baseline"], [1, 2, "zone-raised", "Raised"], [2, 3, "zone-high", "High"],
  ];
  return (
    <div ref={box} className="chart">
      <svg width={width} height={h} role="img" aria-label={score === null ? "No score yet" : `Score ${score.toFixed(1)} from -3 to +3`}>
        {zones.map(([a, b, cls, name]) => (
          <g key={name}>
            <rect className={cls} x={sx(a) + 1} y={6} width={sx(b) - sx(a) - 2} height={12} rx={4} />
            <text className="chart-tick" x={(sx(a) + sx(b)) / 2} y={36} textAnchor="middle">{name}</text>
          </g>
        ))}
        {score !== null && (
          <g className={muted ? "gauge-needle muted" : "gauge-needle"}>
            <line x1={sx(score)} x2={sx(score)} y1={1} y2={23} />
            <circle cx={sx(score)} cy={12} r={6} />
          </g>
        )}
      </svg>
    </div>
  );
}

/** The frontal plane: the hexaxial reference with the P, QRS and T axes. */
export function AxisDial({ qrs, p, t }: { qrs: number | null; p: number | null; t: number | null }) {
  const size = 220;
  const c = size / 2;
  const r = 66;
  const at = (deg: number, rad = r) => [c + rad * Math.cos((deg * Math.PI) / 180), c + rad * Math.sin((deg * Math.PI) / 180)];
  const lines = [0, 30, 60, 90, 120, 150];
  const names: Record<number, string> = { 0: "I", 60: "II", 120: "III", 90: "aVF", [-30]: "aVL", [-150]: "aVR" };
  const sector = (a: number, b: number) => {
    const [x0, y0] = at(a);
    const [x1, y1] = at(b);
    return `M${c},${c}L${x0},${y0}A${r},${r} 0 0 1 ${x1},${y1}Z`;
  };
  const arrow = (deg: number | null, cls: string, length: number) => {
    if (deg === null) return null;
    const [x, y] = at(deg, length);
    return (
      <g className={cls}>
        <line x1={c} y1={c} x2={x} y2={y} />
        <circle cx={x} cy={y} r={3} />
      </g>
    );
  };
  const f = (v: number | null) => (v === null ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(0)}°`);
  return (
    <figure className="axis-dial">
    <svg width={size} height={size} role="img"
      aria-label={`Frontal plane axis: QRS ${qrs ?? "unknown"}°, P ${p ?? "unknown"}°, T ${t ?? "unknown"}°`}>
      <path d={sector(-30, 90)} className="axis-normal" />
      <circle cx={c} cy={c} r={r} className="axis-ring" />
      {lines.map((deg) => {
        const [x0, y0] = at(deg);
        const [x1, y1] = at(deg + 180);
        return <line key={deg} x1={x0} y1={y0} x2={x1} y2={y1} className="axis-spoke" />;
      })}
      {Object.entries(names).map(([deg, name]) => {
        const [x, y] = at(Number(deg), r + 26);
        return <text key={name} x={x} y={y + 4} textAnchor="middle" className="chart-tick">{name}</text>;
      })}
      {arrow(t, "axis-arrow t", r * 0.55)}
      {arrow(p, "axis-arrow p", r * 0.75)}
      {arrow(qrs, "axis-arrow qrs", r - 4)}
    </svg>
    <figcaption>
      <span><i className="key qrs" />QRS {f(qrs)}</span>
      <span><i className="key p" />P {f(p)}</span>
      <span><i className="key t" />T {f(t)}</span>
      <span className="muted">shaded: usual QRS range</span>
    </figcaption>
    </figure>
  );
}

export function Stat({ label, value, unit, sub, tone }: { label: string; value: ReactNode; unit?: string; sub?: ReactNode; tone?: string }) {
  const words = typeof value === "string" && /[a-z]{3}/i.test(value);
  return (
    <div className={`stat ${tone ?? ""} ${words ? "words" : ""}`}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">
        {value ?? "–"}
        {unit && value !== null && value !== undefined && <span className="stat-unit"> {unit}</span>}
      </div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  );
}
