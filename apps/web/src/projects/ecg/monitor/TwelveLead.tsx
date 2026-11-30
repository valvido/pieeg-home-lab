import { useWidth } from "./charts";
import type { Lead, Report } from "./types";

// The usual printout: 3 rows of 4 leads (packages/ecg/src/ecg/leads.py, PRINTOUT)
const PRINTOUT: Lead[][] = [["I", "aVR", "V1", "V4"], ["II", "aVL", "V2", "V5"], ["III", "aVF", "V3", "V6"]];
const MS_PER_MM = 40;     // 25 mm/s
const UV_PER_MM = 100;    // 10 mm/mV
const POINTS: [keyof NonNullable<Report["measure"]>["points_ms"], string][] = [
  ["p_on", "P"], ["qrs_on", "Q"], ["qrs_off", "J"], ["t_end", "T end"],
];

/** The average beat in every lead on ECG paper, at the true proportions of a printout. */
export function TwelveLead({ report }: { report: Report }) {
  const [box, width] = useWidth<HTMLDivElement>(800);
  if (!report.leads || !report.measure || !report.lead_ok) return null;
  const leads = report.leads;
  const samples = leads.I.length;
  const msPerSample = 1000 / report.fs;
  const spanMs = samples * msPerSample;
  const all = Object.values(leads).flat();
  const lo = Math.min(-600, Math.floor(Math.min(...all) / 500) * 500 - 100);
  const hi = Math.max(1000, Math.ceil(Math.max(...all) / 500) * 500 + 100);
  const cols = width < 560 ? 2 : 4;
  const cellW = width / cols;
  const pxPerMm = cellW / (spanMs / MS_PER_MM);
  const cellH = ((hi - lo) / UV_PER_MM) * pxPerMm;
  const sx = (ms: number) => ((ms - report.t0_ms) / MS_PER_MM) * pxPerMm;
  const sy = (uv: number) => ((hi - uv) / UV_PER_MM) * pxPerMm;
  const order = cols === 4 ? PRINTOUT.flat() : PRINTOUT.flat().sort((a, b) => leadIndex(a) - leadIndex(b));
  const rows = Math.ceil(order.length / cols);
  const m = report.measure;

  const minor: number[] = [];
  const major: number[] = [];
  for (let ms = Math.ceil(report.t0_ms / MS_PER_MM) * MS_PER_MM; ms <= report.t0_ms + spanMs; ms += MS_PER_MM) {
    (Math.round(ms) % 200 === 0 ? major : minor).push(sx(ms));
  }
  const hMinor: number[] = [];
  const hMajor: number[] = [];
  for (let uv = Math.ceil(lo / UV_PER_MM) * UV_PER_MM; uv <= hi; uv += UV_PER_MM) {
    (uv % 500 === 0 ? hMajor : hMinor).push(sy(uv));
  }

  return (
    <div ref={box} className="twelve">
      <svg width={width} height={rows * cellH} role="img" aria-label="Average beat in all twelve leads, on ECG paper">
        {order.map((lead, k) => {
          const x0 = (k % cols) * cellW;
          const y0 = Math.floor(k / cols) * cellH;
          const ok = report.lead_ok![lead];
          const v = m.leads[lead];
          const d = leads[lead].map((uv, i) => `${i ? "L" : "M"}${sx(report.t0_ms + i * msPerSample).toFixed(1)},${sy(uv).toFixed(1)}`).join("");
          return (
            <g key={lead} transform={`translate(${x0},${y0})`} className={ok ? "lead" : "lead bad"}>
              <title>
                {`${lead}${ok ? "" : " (noisy or missing sticker)"}\n` +
                  (v.p_uv !== null ? `P ${fmt(v.p_uv)}  ` : "") +
                  `Q ${fmt(v.q_uv)}  R ${fmt(v.r_uv)}  S ${fmt(v.s_uv)}\nST ${fmt(v.st_uv)}  T ${fmt(v.t_uv)}` +
                  (v.noise_uv !== null ? `\nbeat to beat noise ${v.noise_uv.toFixed(0)} µV` : "")}
              </title>
              <rect className="paper" width={cellW} height={cellH} />
              {minor.map((x) => <line key={`a${x}`} className="paper-minor" x1={x} x2={x} y1={0} y2={cellH} />)}
              {hMinor.map((y) => <line key={`b${y}`} className="paper-minor" x1={0} x2={cellW} y1={y} y2={y} />)}
              {major.map((x) => <line key={`c${x}`} className="paper-major" x1={x} x2={x} y1={0} y2={cellH} />)}
              {hMajor.map((y) => <line key={`d${y}`} className="paper-major" x1={0} x2={cellW} y1={y} y2={y} />)}
              {POINTS.map(([key, label]) => {
                const at = m.points_ms[key];
                if (at === null) return null;
                return (
                  <g key={key}>
                    <line className="fiducial" x1={sx(at)} x2={sx(at)} y1={0} y2={cellH} />
                    {lead === "II" && <text className="fiducial-label" x={sx(at) + 2} y={cellH - 4}>{label}</text>}
                  </g>
                );
              })}
              <path d={d} className="ecg-line" />
              <text className="lead-name" x={6} y={16}>{lead}</text>
              {!ok && <text className="lead-flag" x={cellW - 6} y={16} textAnchor="end">noisy</text>}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

const LEAD_ORDER: Lead[] = ["I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6"];
function leadIndex(l: Lead) {
  return LEAD_ORDER.indexOf(l);
}

function fmt(uv: number) {
  return `${(uv / 1000).toFixed(2)} mV`;
}
