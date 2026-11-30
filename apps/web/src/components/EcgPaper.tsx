/**
 * An ECG strip drawn like a hospital printout: pink paper with 1 mm and 5 mm squares,
 * 25 mm per second and 10 mm per millivolt, a 1 mV calibration pulse at the start, and
 * the time between two beats (RR, in milliseconds) written above them.
 *
 * Drawn in millimetres (the SVG viewBox), so the scale holds at any size: at 100 %
 * pxPerMm is only the screen size, not a calibrated print.
 */

type Props = {
  /** seconds, evenly spaced */
  t: number[];
  /** microvolts */
  uv: number[];
  /** R peaks, seconds */
  beats?: number[];
  /** mm per second */
  speed?: number;
  /** mm per millivolt */
  gain?: number;
  pxPerMm?: number;
  caption?: string;
};

// ECG paper stays pink and white in the dark theme too, like the real thing
const PAPER = { background: "#fff7f5", minor: "#f5cdc6", major: "#e6978c", ink: "#1c1917", label: "#9f1239" };

const ceil5 = (mm: number) => Math.ceil(mm / 5) * 5;

export function EcgPaper({ t, uv, beats = [], speed = 25, gain = 10, pxPerMm = 4, caption }: Props) {
  if (t.length < 2 || t.length !== uv.length) return null;
  const t0 = t[0];
  const sorted = [...uv].sort((a, b) => a - b);
  const base = sorted[Math.floor(sorted.length / 2)];
  const mm = (v: number) => ((v - base) / 1000) * gain;
  const above = Math.max(gain, mm(sorted[sorted.length - 1])) + 5;   // room for the RR labels
  const below = Math.max(5, -mm(sorted[0])) + 2;
  const height = ceil5(above + below);
  const zero = above;                                                 // y of the baseline
  const calibration = 2 + 0.2 * speed + 3;
  const width = ceil5(calibration + (t[t.length - 1] - t0) * speed);

  let minor = "";
  let major = "";
  for (let x = 0; x <= width; x++) (x % 5 ? (minor += `M${x} 0V${height}`) : (major += `M${x} 0V${height}`));
  for (let y = 0; y <= height; y++) (y % 5 ? (minor += `M0 ${y}H${width}`) : (major += `M0 ${y}H${width}`));

  const xOf = (s: number) => calibration + (s - t0) * speed;
  let trace = "";
  for (let i = 0; i < t.length; i++) trace += `${i ? "L" : "M"}${xOf(t[i]).toFixed(2)} ${(zero - mm(uv[i])).toFixed(2)}`;
  const pulse = `M0 ${zero}H2V${zero - gain}H${2 + 0.2 * speed}V${zero}H${calibration}`;
  const shown = beats.filter((b) => b >= t0 && b <= t[t.length - 1]);

  return (
    <figure className="paper">
      <div className="paper-scroll">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          width={width * pxPerMm}
          height={height * pxPerMm}
          role="img"
          aria-label={caption ?? "ECG strip"}
        >
          <rect width={width} height={height} fill={PAPER.background} />
          <path d={minor} stroke={PAPER.minor} strokeWidth={0.1} />
          <path d={major} stroke={PAPER.major} strokeWidth={0.2} />
          <path d={pulse} fill="none" stroke={PAPER.ink} strokeWidth={0.3} />
          <path d={trace} fill="none" stroke={PAPER.ink} strokeWidth={0.3} strokeLinejoin="round" />
          {shown.map((b, i) => (
            <g key={b}>
              <path d={`M${xOf(b)} 3.6V5`} stroke={PAPER.label} strokeWidth={0.3} />
              {i > 0 && (
                <text x={(xOf(b) + xOf(shown[i - 1])) / 2} y={3} fontSize={2.4} textAnchor="middle" fill={PAPER.label}>
                  {Math.round((b - shown[i - 1]) * 1000)}
                </text>
              )}
            </g>
          ))}
        </svg>
      </div>
      {caption && <figcaption className="muted">{caption}</figcaption>}
    </figure>
  );
}
