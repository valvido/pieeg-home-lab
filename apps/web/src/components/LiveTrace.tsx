import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import uPlot from "uplot";

export type LiveTraceHandle = {
  /** Add samples: seconds on the x axis, the value on the y axis. */
  push: (seconds: number[], values: number[]) => void;
  /** Break the line, after lost samples. */
  gap: () => void;
  /** Mark moments with a dot above the trace, for example the heartbeats. Seconds. */
  mark: (seconds: number[]) => void;
  clear: () => void;
};

type Props = {
  windowSeconds: number;
  height: number;
  unit: string;
  /** Name of the CSS variable with the line colour, for example "--trace". */
  colorVar: string;
  /** The y axis shows at least this range, so small wobbles don't fill the chart. */
  minSpan?: number;
};

/**
 * A scrolling trace of the last windowSeconds. Samples are pushed in through the ref
 * and drawn once per animation frame, so the page does not re-render per sample.
 */
export const LiveTrace = forwardRef<LiveTraceHandle, Props>(function LiveTrace(
  { windowSeconds, height, unit, colorVar, minSpan = 0 },
  ref,
) {
  const box = useRef<HTMLDivElement>(null);
  const xs = useRef<number[]>([]);
  const ys = useRef<(number | null)[]>([]);
  const marks = useRef<number[]>([]);
  const dirty = useRef(false);

  useImperativeHandle(ref, () => ({
    push(seconds, values) {
      xs.current.push(...seconds);
      ys.current.push(...values);
      const from = xs.current[xs.current.length - 1] - windowSeconds;
      let drop = 0;
      while (drop < xs.current.length && xs.current[drop] < from) drop++;
      if (drop) {
        xs.current.splice(0, drop);
        ys.current.splice(0, drop);
      }
      while (marks.current.length && marks.current[0] < from) marks.current.shift();
      dirty.current = true;
    },
    mark(seconds) {
      marks.current.push(...seconds);
      dirty.current = true;
    },
    gap() {
      if (ys.current.length) ys.current[ys.current.length - 1] = null;
    },
    clear() {
      xs.current = [];
      ys.current = [];
      marks.current = [];
      dirty.current = true;
    },
  }), [windowSeconds]);

  useEffect(() => {
    const el = box.current!;
    const style = getComputedStyle(el);
    const ink = style.getPropertyValue("--muted").trim();
    const grid = style.getPropertyValue("--grid").trim();
    const color = style.getPropertyValue(colorVar).trim();
    const axis = { stroke: ink, grid: { stroke: grid, width: 1 }, ticks: { stroke: grid, width: 1 } };
    const plot = new uPlot(
      {
        width: el.clientWidth,
        height,
        legend: { show: false },
        cursor: { show: false },
        scales: { x: { time: false } },
        axes: [
          { ...axis, values: (_, ticks) => ticks.map((t) => `${Number(t.toFixed(1))} s`) },
          { ...axis, size: 72, values: (_, ticks) => ticks.map((t) => `${t} ${unit}`) },
        ],
        series: [{}, { stroke: color, width: 1.5, spanGaps: false, points: { show: false } }],
        hooks: {
          draw: [
            (u) => {
              const ctx = u.ctx;
              const r = 3 * (devicePixelRatio || 1);
              ctx.fillStyle = color;
              for (const s of marks.current) {
                const x = u.valToPos(s, "x", true);
                if (x < u.bbox.left || x > u.bbox.left + u.bbox.width) continue;
                ctx.beginPath();
                ctx.arc(x, u.bbox.top + 2 * r, r, 0, 2 * Math.PI);
                ctx.fill();
              }
            },
          ],
        },
      },
      [[], []],
      el,
    );

    let frame = requestAnimationFrame(function draw() {
      if (dirty.current) {
        dirty.current = false;
        const x = xs.current;
        const last = x.length ? x[x.length - 1] : windowSeconds;
        plot.batch(() => {
          plot.setData([x, ys.current], false);
          // until the window is full, it starts at the first sample (no empty negative times)
          plot.setScale("x", { min: Math.max(last - windowSeconds, x.length ? x[0] : 0), max: last });
          let lo = Infinity;
          let hi = -Infinity;
          for (const v of ys.current) {
            if (v === null) continue;
            if (v < lo) lo = v;
            if (v > hi) hi = v;
          }
          if (lo < hi || (lo === hi && minSpan > 0)) {
            const middle = (lo + hi) / 2;
            const half = Math.max((hi - lo) * 0.6, minSpan / 2);
            plot.setScale("y", { min: middle - half, max: middle + half });
          }
        });
      }
      frame = requestAnimationFrame(draw);
    });

    const resize = new ResizeObserver(() => plot.setSize({ width: el.clientWidth, height }));
    resize.observe(el);
    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      plot.destroy();
    };
  }, [windowSeconds, height, unit, colorVar, minSpan]);

  return <div ref={box} className="trace" style={{ height }} />;
});
