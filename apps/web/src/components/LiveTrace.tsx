import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import uPlot from "uplot";

export type LiveTraceHandle = {
  /** Add samples: seconds on the x axis, the value on the y axis. */
  push: (seconds: number[], values: number[]) => void;
  /** Break the line, after lost samples. */
  gap: () => void;
  clear: () => void;
};

type Props = {
  windowSeconds: number;
  height: number;
  unit: string;
  /** Name of the CSS variable with the line colour, for example "--trace". */
  colorVar: string;
};

/**
 * A scrolling trace of the last windowSeconds. Samples are pushed in through the ref
 * and drawn once per animation frame, so the page does not re-render per sample.
 */
export const LiveTrace = forwardRef<LiveTraceHandle, Props>(function LiveTrace(
  { windowSeconds, height, unit, colorVar },
  ref,
) {
  const box = useRef<HTMLDivElement>(null);
  const xs = useRef<number[]>([]);
  const ys = useRef<(number | null)[]>([]);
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
      dirty.current = true;
    },
    gap() {
      if (ys.current.length) ys.current[ys.current.length - 1] = null;
    },
    clear() {
      xs.current = [];
      ys.current = [];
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
          { ...axis, size: 64, values: (_, ticks) => ticks.map((t) => `${t} ${unit}`) },
        ],
        series: [{}, { stroke: color, width: 1.5, spanGaps: false, points: { show: false } }],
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
          plot.setScale("x", { min: last - windowSeconds, max: last });
          let lo = Infinity;
          let hi = -Infinity;
          for (const v of ys.current) {
            if (v === null) continue;
            if (v < lo) lo = v;
            if (v > hi) hi = v;
          }
          if (lo < hi) {
            const pad = (hi - lo) * 0.1;
            plot.setScale("y", { min: lo - pad, max: hi + pad });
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
  }, [windowSeconds, height, unit, colorVar]);

  return <div ref={box} className="trace" style={{ height }} />;
});
