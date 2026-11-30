import { useEffect, useRef } from "react";
import uPlot from "uplot";

export type Series = {
  label: string;
  values: (number | null)[];
  /** Name of the CSS variable with the colour, for example "--trace". */
  colorVar: string;
  /** Dots instead of a line. */
  points?: boolean;
  width?: number;
  dash?: number[];
};

type Props = {
  x: number[];
  series: Series[];
  height: number;
  /** x holds Unix seconds: ticks and the legend show the clock time. */
  time?: boolean;
  xFormat?: (value: number) => string;
  yUnit?: string;
  yRange?: [number, number];
  /** The y axis shows at least this range, so small wobbles don't look dramatic. */
  yMinSpan?: number;
  /** Vertical lines, for example the events on a heart rate trend. */
  markers?: { x: number; colorVar: string }[];
  /** Shaded stretches of x. */
  bands?: { from: number; to: number; colorVar: string }[];
  /** Called with the x value under the mouse on a click. */
  onPick?: (x: number) => void;
};

/**
 * A chart of data that is already complete (a report), not a live stream: see LiveTrace for
 * that. Pass arrays that keep their identity between renders (useMemo): every new array
 * draws the chart again from scratch.
 */
export function Chart({ x, series, height, time, xFormat, yUnit, yRange, yMinSpan = 0, markers, bands, onPick }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const pick = useRef(onPick);
  pick.current = onPick;

  useEffect(() => {
    const el = box.current!;
    const css = getComputedStyle(el);
    const color = (name: string) => css.getPropertyValue(name).trim();
    const axis = {
      stroke: color("--muted"),
      grid: { stroke: color("--grid"), width: 1 },
      ticks: { stroke: color("--grid"), width: 1 },
    };
    const yText = (v: number) => `${Number(v.toFixed(1))}${yUnit ? ` ${yUnit}` : ""}`;
    const xSeries: uPlot.Series = time
      ? { label: "Time" }
      : { label: "", value: (_u, v) => (v == null ? "–" : xFormat ? xFormat(v) : String(v)) };

    const plot = new uPlot(
      {
        width: el.clientWidth,
        height,
        legend: { show: true },
        cursor: { drag: { x: false, y: false }, points: { show: false } },
        scales: {
          x: { time: !!time },
          y: yRange
            ? { range: () => yRange }
            : yMinSpan > 0
              ? {
                  range: (_u, lo, hi): uPlot.Range.MinMax => {
                    if (lo == null || hi == null) return [0, yMinSpan];
                    const middle = (lo + hi) / 2;
                    const half = Math.max((hi - lo) * 0.55, yMinSpan / 2);
                    return [Math.floor(middle - half), Math.ceil(middle + half)];
                  },
                }
              : {},
        },
        axes: [
          time ? axis : { ...axis, values: (_u, ticks) => ticks.map((t) => (xFormat ? xFormat(t) : String(t))) },
          { ...axis, size: 72, values: (_u, ticks) => ticks.map(yText) },
        ],
        series: [
          xSeries,
          ...series.map(
            (s): uPlot.Series => ({
              label: s.label,
              stroke: color(s.colorVar),
              width: s.width ?? 1.5,
              dash: s.dash,
              spanGaps: false,
              value: (_u, v) => (v == null ? "–" : yText(v)),
              ...(s.points
                ? { paths: () => null, points: { show: true, size: 5, stroke: color(s.colorVar), fill: color(s.colorVar) } }
                : { points: { show: false } }),
            }),
          ),
        ],
        hooks: {
          drawClear: [
            (u) => {
              const ctx = u.ctx;
              for (const band of bands ?? []) {
                const a = u.valToPos(band.from, "x", true);
                const b = u.valToPos(band.to, "x", true);
                ctx.fillStyle = color(band.colorVar);
                ctx.globalAlpha = 0.15;
                ctx.fillRect(a, u.bbox.top, Math.max(1, b - a), u.bbox.height);
                ctx.globalAlpha = 1;
              }
            },
          ],
          draw: [
            (u) => {
              const ctx = u.ctx;
              ctx.lineWidth = devicePixelRatio || 1;
              for (const m of markers ?? []) {
                const at = u.valToPos(m.x, "x", true);
                if (at < u.bbox.left || at > u.bbox.left + u.bbox.width) continue;
                ctx.strokeStyle = color(m.colorVar);
                ctx.beginPath();
                ctx.moveTo(at, u.bbox.top);
                ctx.lineTo(at, u.bbox.top + u.bbox.height);
                ctx.stroke();
              }
            },
          ],
        },
      },
      [x, ...series.map((s) => s.values)] as uPlot.AlignedData,
      el,
    );

    const click = () => {
      const left = plot.cursor.left;
      if (pick.current && left != null && left >= 0) pick.current(plot.posToVal(left, "x"));
    };
    plot.over.addEventListener("click", click);
    if (onPick) plot.over.style.cursor = "pointer";
    const resize = new ResizeObserver(() => plot.setSize({ width: el.clientWidth, height }));
    resize.observe(el);
    return () => {
      resize.disconnect();
      plot.over.removeEventListener("click", click);
      plot.destroy();
    };
    // onPick only matters for the pointer cursor: its latest value is read through the ref
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [x, series, height, time, xFormat, yUnit, yRange, yMinSpan, markers, bands, !!onPick]);

  return <div ref={box} className="chart" />;
}
