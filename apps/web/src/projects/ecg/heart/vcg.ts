/**
 * The heart's electrical vector (vectorcardiogram, VCG) from the 8 channels of the board,
 * the beats in it and their average. No React and no three.js here, so it runs in Node too.
 *
 * Coordinates are those of the Frank leads, in µV:
 *   X  to the person's left   Y  to the feet   Z  to the back
 */

export type Vec3 = [number, number, number];

/**
 * Kors regression matrix: the 8 independent leads of a 12 lead ECG to the Frank leads
 * X, Y, Z (Kors et al., Eur Heart J 1990;11:1083-92). Columns V1 to V6, I, II.
 */
const KORS: readonly (readonly number[])[] = [
  [-0.172, -0.074, 0.122, 0.231, 0.239, 0.194, 0.156, -0.010],
  [0.057, -0.019, -0.106, -0.022, 0.041, 0.048, -0.227, 0.887],
  [-0.229, -0.310, -0.246, -0.063, 0.055, 0.108, 0.022, 0.102],
];

/**
 * One sample of the 8 channels to the vector. Each channel is its electrode against RA
 * (LA, LL, V1 to V6, as on the Channels tab), so LA is lead I and LL is lead II. A chest
 * lead is measured against Wilson's central terminal, the mean of RA, LA and LL:
 * Vk = (Vk - RA) - (LA - RA + LL - RA) / 3.
 */
export function vectorOf(ch: ArrayLike<number>): Vec3 {
  const I = ch[0], II = ch[1];
  const wct = (I + II) / 3;
  const leads = [ch[2] - wct, ch[3] - wct, ch[4] - wct, ch[5] - wct, ch[6] - wct, ch[7] - wct, I, II];
  return KORS.map((row) => row.reduce((sum, w, i) => sum + w * leads[i], 0)) as Vec3;
}

/** The message of the hub's /stream/channels (apps/hub/src/hub/main.py), the fields used here. */
export type ChannelsMessage = {
  type: "channels";
  fs: number;
  n: number[];
  raw: number[][];
  reset: boolean;
};

/**
 * The average beat and where its waves are. Times are in s from the R peak, the vectors
 * in µV with the PR segment as zero.
 */
export type Template = {
  fs: number;
  pre: number;                  // samples before the R peak
  x: Float32Array;
  y: Float32Array;
  z: Float32Array;
  ii: Float32Array;             // lead II
  beats: number;                // how many beats went into the average
  rr: number;                   // s, mean time between beats
  pOn: number; pPeak: number; pOff: number;
  qrsOn: number; qrsOff: number;
  tOn: number; tPeak: number; tEnd: number;
  qrsMean: Vec3;                // mean vector over the QRS: its direction is the electrical axis
  tMean: Vec3;
  qrsPeak: Vec3;                // the largest vector of the QRS
};

const KEEP_S = 12;              // s of signal kept
const SETTLE_S = 0.5;           // s ignored after a (re)start: the filters still settle
const LEARN_S = 2;              // s used to learn how large a beat is
const INTEGRATE_S = 0.08;       // s, window over which the speed of the vector is averaged
const REFRACTORY_S = 0.28;      // s, no second beat within this
const PRE_S = 0.4;              // s of the average beat before the R peak
const POST_S = 0.6;             // s after it
const AVERAGE_BEATS = 8;
const LOWPASS_HZ = 40;
const MEDIAN_S = [0.1, 0.3];    // half widths of the two median filters that find the baseline
/** s the vector lags behind the stream: the baseline filter looks this far ahead. */
const BASELINE_LAG_S = MEDIAN_S[0] + MEDIAN_S[1];
/** s the 3D views lag behind the vector, so that every beat they show is already found. */
const DELAY_S = 0.6;
/** s the 3D views are behind the live signal in all. */
export const BEHIND_S = BASELINE_LAG_S + DELAY_S;

/**
 * Collects the stream, finds the beats and keeps their average.
 *
 * It filters the raw channels itself rather than taking the hub's clean ones: the hub's
 * 0.5 Hz high-pass works in real time and bends the slow T wave (it dips below zero after
 * the QRS and after the T), which turns the loops and the T axis around. Here the baseline
 * is taken out with two centred median filters of 200 and 600 ms (de Chazal et al. 2004),
 * which keep the shape of every wave, at the cost of 0.4 s of delay. On top: a 40 Hz
 * low-pass and the mains notch, as in the hub.
 *
 * Beats are found as in Pan-Tompkins, but on the spatial speed of the vector |dV/dt|
 * instead of one lead: averaged over 80 ms it is large in the QRS only. The R peak is the
 * largest |V| of each such stretch.
 */
export class LiveVcg {
  fs = 250;
  /** Sample number of the first sample kept. */
  start = 0;
  /** The newest sample number, -1 before the first message. */
  lastN = -1;
  x: number[] = [];
  y: number[] = [];
  z: number[] = [];
  /** Lead II, for the trace under the heart. */
  ii: number[] = [];
  /** Sample numbers of the R peaks found. */
  beats: number[] = [];
  template: Template | null = null;
  /**
   * With a pacemaker there are two kinds of beats (paced and the person's own): one average
   * each, the most common first. template is groups[0]. groupOf gives the group of an R peak.
   */
  groups: Template[] = [];
  groupOf = new Map<number, number>();
  /** Counts up whenever template changes. */
  version = 0;

  private speed: number[] = [];
  private speedSum = 0;
  private since = 0;           // samples since the last (re)start
  private level = 0;           // how fast the vector moves in a typical QRS
  private region: { from: number; max: number } | null = null;
  private averagedUpTo = -1;   // R peak of the newest beat in the average
  private play = NaN;
  private frameAt = 0;
  private lastIn = -1;         // the newest sample number received
  private filters: ((v: number) => number)[] = [];
  private baselines: Baseline[] = [];

  private mains: number | null;

  /** mains: the frequency of the hum to take out, in Hz, or null for none. */
  constructor(mains: number | null = 50) {
    this.mains = mains;
  }

  feed(m: ChannelsMessage) {
    if (m.type !== "channels" || m.n.length === 0 || !m.raw || m.raw.length < 8) return;
    if (m.reset || m.fs !== this.fs || this.lastIn < 0 || m.n[0] !== this.lastIn + 1) {
      this.fs = m.fs;
      this.restart();
    }
    const sample = new Array<number>(8);
    const lag = this.baselines[0].lag;
    for (let i = 0; i < m.n.length; i++) {
      for (let ch = 0; ch < 8; ch++) sample[ch] = m.raw[ch][i];
      const [x, y, z] = vectorOf(sample);
      const out = [x, y, z, sample[1]].map((v, s) => this.baselines[s].push(this.filters[s](v)));
      this.lastIn = m.n[i];
      if (out[0] === null) continue;   // the baseline filters are still filling up
      if (this.lastN < 0) this.start = m.n[i] - lag;
      this.x.push(out[0]);
      this.y.push(out[1]!);
      this.z.push(out[2]!);
      this.ii.push(out[3]!);
      this.lastN = m.n[i] - lag;
      this.detect();
    }
    this.trim();
    this.updateTemplate();
  }

  /** Everything is forgotten: samples were lost, the filters start again. */
  private restart() {
    const fs = this.fs;
    this.filters = Array.from({ length: 4 }, () => {
      const steps = [
        biquad("lowpass", LOWPASS_HZ, 0.5412, fs),
        biquad("lowpass", LOWPASS_HZ, 1.3066, fs),   // with the first: 4th order Butterworth
        ...(this.mains && this.mains < fs / 2 ? [biquad("notch", this.mains, 30, fs)] : []),
      ];
      return (v: number) => steps.reduce((u, step) => step(u), v);
    });
    this.baselines = Array.from({ length: 4 }, () =>
      new Baseline(Math.round(MEDIAN_S[0] * fs), Math.round(MEDIAN_S[1] * fs)));
    this.x = []; this.y = []; this.z = []; this.ii = [];
    this.speed = []; this.speedSum = 0;
    this.beats = []; this.region = null;
    this.since = 0; this.level = 0;
    this.averagedUpTo = -1;
    this.lastN = -1;
    this.lastIn = -1;
  }

  private detect() {
    const fs = this.fs;
    const i = this.x.length - 1;
    const n = this.lastN;
    const v = i > 0
      ? Math.hypot(this.x[i] - this.x[i - 1], this.y[i] - this.y[i - 1], this.z[i] - this.z[i - 1]) * fs
      : 0;
    this.speed.push(v);
    this.speedSum += v;
    const width = Math.round(INTEGRATE_S * fs);
    if (this.speed.length > width) this.speedSum -= this.speed[this.speed.length - 1 - width];
    const integrated = this.speedSum / Math.min(width, this.speed.length);
    this.since++;

    if (this.since < SETTLE_S * fs) return;
    if (this.since < (SETTLE_S + LEARN_S) * fs) {
      this.level = Math.max(this.level, integrated);
      return;
    }
    const last = this.beats.length ? this.beats[this.beats.length - 1] : -Infinity;
    if (n - last > 2 * fs) this.level *= Math.pow(0.5, 1 / fs);   // no beat for 2 s: lower the bar
    const threshold = 0.35 * this.level;

    if (!this.region) {
      if (integrated > threshold) this.region = { from: n, max: integrated };
      return;
    }
    this.region.max = Math.max(this.region.max, integrated);
    if (integrated > 0.7 * threshold && n - this.region.from < 0.25 * fs) return;

    // The stretch is over: its R peak is the largest |V| in it, or just before it.
    const from = Math.max(0, this.region.from - Math.round(0.1 * fs) - this.start);
    let best = from, bestMag = -1;
    for (let k = from; k <= i; k++) {
      const mag = this.x[k] ** 2 + this.y[k] ** 2 + this.z[k] ** 2;
      if (mag > bestMag) { bestMag = mag; best = k; }
    }
    const r = this.start + best;
    if (r - last > REFRACTORY_S * fs) {
      this.beats.push(r);
      this.level = 0.875 * this.level + 0.125 * this.region.max;
    }
    this.region = null;
  }

  private trim() {
    const drop = this.x.length - Math.round(KEEP_S * this.fs);
    if (drop <= 0) return;
    this.x.splice(0, drop); this.y.splice(0, drop); this.z.splice(0, drop); this.ii.splice(0, drop);
    // speed is only needed for the last 80 ms
    if (this.speed.length > 4 * this.fs) this.speed.splice(0, this.speed.length - Math.round(this.fs));
    this.start += drop;
    while (this.beats.length && this.beats[0] < this.start) this.beats.shift();
  }

  /** Average the last beats again once the newest beat is complete. */
  private updateTemplate() {
    const fs = this.fs;
    const pre = Math.round(PRE_S * fs), post = Math.round(POST_S * fs);
    const complete = this.beats.filter((r) => r - pre >= this.start && r + post <= this.lastN);
    if (!complete.length) {
      if (this.beats.length === 0 && this.template && this.x.length === 0) {
        this.template = null;
        this.version++;
      }
      return;
    }
    const newest = complete[complete.length - 1];
    if (newest === this.averagedUpTo) return;
    this.averagedUpTo = newest;
    const gaps = this.beats.slice(1).map((r, k) => r - this.beats[k]).slice(-AVERAGE_BEATS);
    const rr = gaps.length ? gaps.reduce((a, b) => a + b, 0) / gaps.length / fs : 1;
    // Sort the beats by the shape of their QRS: one group, or two with a pacemaker
    const recent = complete.slice(-3 * AVERAGE_BEATS);
    const sorted = this.sortByShape(recent);
    const len = pre + post + 1;
    const average = (use: number[]) => {
      const axes = [this.x, this.y, this.z, this.ii].map((axis) => {
        const out = new Float32Array(len);
        const column = new Array<number>(use.length);
        for (let k = 0; k < len; k++) {
          use.forEach((r, b) => { column[b] = axis[r - pre + k - this.start]; });
          out[k] = median(column);
        }
        return out;
      });
      return delineate(fs, pre, axes[0], axes[1], axes[2], axes[3], use.length, rr);
    };
    this.groups = sorted.filter((g) => g.length >= 3 || g === sorted[0]).map((g) => average(g.slice(-AVERAGE_BEATS)));
    this.template = this.groups[0];
    this.version++;
  }

  /**
   * Beats of the same QRS shape together, the biggest group first; each beat lined up on its
   * group's first beat (on a wide QRS the largest |V| can jump between two lobes).
   */
  private sortByShape(rs: number[]): number[][] {
    const fs = this.fs;
    const from = Math.round(-0.08 * fs), to = Math.round(0.12 * fs), reach = Math.round(0.12 * fs);
    const ok = (r: number) => r + from - reach - this.start >= 0 && r + to + reach - this.start < this.x.length;
    const corr = (a: number, b: number) => {
      let ab = 0, aa = 0, bb = 0;
      for (let k = from; k <= to; k++) {
        const i = a + k - this.start, j = b + k - this.start;
        for (const axis of [this.x, this.y, this.z]) { ab += axis[i] * axis[j]; aa += axis[i] ** 2; bb += axis[j] ** 2; }
      }
      return aa > 0 && bb > 0 ? ab / Math.sqrt(aa * bb) : 0;
    };
    const best = (seed: number, r: number) => {
      let c = -1, at = r;
      for (let s = -reach; s <= reach; s++) {
        const v = corr(seed, r + s);
        if (v > c) { c = v; at = r + s; }
      }
      return { c, at };
    };
    const seeds: number[] = [];
    const groups: number[][] = [];
    for (const r of rs) {
      if (!ok(r)) continue;
      let placed = false;
      for (let g = 0; g < seeds.length && !placed; g++) {
        const m = best(seeds[g], r);
        if (m.c >= 0.85) { groups[g].push(m.at); this.groupOf.set(r, g); placed = true; }
      }
      if (!placed && seeds.length < 2) { seeds.push(r); groups.push([r]); this.groupOf.set(r, seeds.length - 1); }
    }
    if (!groups.length) return [rs];
    const order = groups.map((_, g) => g).sort((a, b) => groups[b].length - groups[a].length);
    const remap = new Map(order.map((g, k) => [g, k]));
    for (const [r, g] of this.groupOf) this.groupOf.set(r, remap.get(g) ?? g);
    if (this.groupOf.size > 400) this.groupOf = new Map([...this.groupOf].slice(-200));
    return order.map((g) => groups[g]);
  }

  /** The vector at a sample number, between samples linearly; null where nothing is kept. */
  at(n: number, out: Vec3 = [0, 0, 0]): Vec3 | null {
    const f = n - this.start;
    const k = Math.floor(f);
    if (k < 0 || k + 1 >= this.x.length) return null;
    const w = f - k;
    out[0] = this.x[k] + (this.x[k + 1] - this.x[k]) * w;
    out[1] = this.y[k] + (this.y[k + 1] - this.y[k]) * w;
    out[2] = this.z[k] + (this.z[k + 1] - this.z[k]) * w;
    return out;
  }

  /**
   * The sample number to show at performance.now() = now: DELAY_S behind the stream and
   * moving on smoothly between messages. Call it once per frame.
   */
  playhead(now: number): number | null {
    if (this.lastN < 0) return null;
    const fs = this.fs;
    const target = this.lastN - DELAY_S * fs;
    if (Number.isNaN(this.play) || Math.abs(this.play - target) > 0.5 * fs) {
      this.play = target;
    } else {
      this.play += ((now - this.frameAt) / 1000) * fs;
      this.play += (target - this.play) * 0.03;
    }
    this.frameAt = now;
    this.play = Math.max(this.start, Math.min(this.play, this.lastN - 1));
    return this.play;
  }
}

/** Find the waves of the average beat. Times relative to the R peak, at index pre. */
function delineate(fs: number, pre: number, x: Float32Array, y: Float32Array, z: Float32Array,
  ii: Float32Array, beats: number, rr: number): Template {
  const len = x.length;
  const idx = (s: number) => Math.max(0, Math.min(len - 1, pre + Math.round(s * fs)));
  const sec = (k: number) => (k - pre) / fs;

  // Zero: the PR segment, just before the QRS
  const base = [x, y, z, ii].map((a) => median(Array.from(a.subarray(idx(-0.1), idx(-0.06) + 1))));
  for (let k = 0; k < len; k++) { x[k] -= base[0]; y[k] -= base[1]; z[k] -= base[2]; ii[k] -= base[3]; }
  const mag = new Float32Array(len);
  const speed = new Float32Array(len);
  for (let k = 0; k < len; k++) {
    mag[k] = Math.hypot(x[k], y[k], z[k]);
    if (k) speed[k] = Math.hypot(x[k] - x[k - 1], y[k] - y[k - 1], z[k] - z[k - 1]);
  }

  // QRS: where the vector moves fast, around the R peak
  let peakSpeed = 0;
  for (let k = idx(-0.06); k <= idx(0.06); k++) peakSpeed = Math.max(peakSpeed, speed[k]);
  const slow = 0.06 * peakSpeed;
  let on = pre, off = pre;
  while (on > idx(-0.1) && (speed[on] > slow || speed[on - 1] > slow)) on--;
  while (off < idx(0.12) && (speed[off] > slow || speed[off + 1] > slow)) off++;
  const qrsOn = Math.min(sec(on), -0.015), qrsOff = Math.max(sec(off), 0.015);

  // P: the largest vector before the QRS, and where it falls to a third of that
  const pFrom = idx(Math.max(-0.35, -0.4 * rr)), pTo = idx(qrsOn - 0.04);
  const pk = argmax(mag, pFrom, pTo);
  let pOnK = pk, pOffK = pk;
  while (pOnK > pFrom && mag[pOnK] > mag[pk] / 3) pOnK--;
  while (pOffK < pTo && mag[pOffK] > mag[pk] / 3) pOffK++;

  // T: the largest vector after the QRS, and where it falls to a fifth of that
  const tFrom = idx(qrsOff + 0.06), tTo = idx(Math.min(POST_S - 0.02, 0.7 * rr));
  const tk = argmax(mag, tFrom, tTo);
  let tEndK = tk, tOnK = tk;
  while (tEndK < tTo && mag[tEndK] > mag[tk] / 5) tEndK++;
  while (tOnK > tFrom && mag[tOnK] > mag[tk] / 3) tOnK--;

  const mean = (a: number, b: number): Vec3 => {
    const s: Vec3 = [0, 0, 0];
    for (let k = a; k <= b; k++) { s[0] += x[k]; s[1] += y[k]; s[2] += z[k]; }
    const count = b - a + 1;
    return [s[0] / count, s[1] / count, s[2] / count];
  };
  const qk = argmax(mag, on, off);
  return {
    fs, pre, x, y, z, ii, beats, rr,
    pOn: sec(pOnK), pPeak: sec(pk), pOff: sec(pOffK),
    qrsOn, qrsOff,
    tOn: Math.max(sec(tOnK), qrsOff + 0.02), tPeak: sec(tk), tEnd: sec(tEndK),
    qrsMean: mean(on, off),
    tMean: mean(tOnK, tEndK),
    qrsPeak: [x[qk], y[qk], z[qk]],
  };
}

/**
 * A biquad of the Audio EQ Cookbook (R. Bristow-Johnson), as a function of one sample.
 * It starts as if its first sample had always been there, so an electrode offset does not ring.
 */
function biquad(kind: "lowpass" | "notch", f0: number, q: number, fs: number) {
  const w = (2 * Math.PI * f0) / fs, alpha = Math.sin(w) / (2 * q), cos = Math.cos(w);
  const b = kind === "lowpass" ? [(1 - cos) / 2, 1 - cos, (1 - cos) / 2] : [1, -2 * cos, 1];
  const a0 = 1 + alpha, a1 = (-2 * cos) / a0, a2 = (1 - alpha) / a0;
  const [b0, b1, b2] = b.map((c) => c / a0);
  let s1 = NaN, s2 = 0;
  return (x: number) => {
    if (Number.isNaN(s1)) { s2 = (b2 - a2) * x; s1 = (b1 - a1) * x + s2; }   // DC gain is 1 for both
    const y = b0 * x + s1;
    s1 = b1 * x - a1 * y + s2;
    s2 = b2 * x - a2 * y;
    return y;
  };
}

/**
 * The signal without its baseline: a median over 2 h1 + 1 samples takes out the QRS and the
 * P wave, a median over 2 h2 + 1 samples of that the T wave; what is left is the baseline.
 * Both are centred, so the output is h1 + h2 samples late (lag).
 */
class Baseline {
  readonly lag: number;
  private f: number[] = [];      // input
  private m1: number[] = [];     // first median
  private fFrom = 0;             // index of f[0]
  private m1From = 0;
  private fCount = 0;
  private m1Count = 0;
  private outCount = 0;

  private h1: number;
  private h2: number;

  constructor(h1: number, h2: number) {
    this.h1 = h1;
    this.h2 = h2;
    this.lag = h1 + h2;
  }

  /** Add a sample; returns the sample lag places back without its baseline, or null at first. */
  push(v: number): number | null {
    this.f.push(v);
    this.fCount++;
    // the first median of sample k needs f up to k + h1; at the start the window is cut short
    const k1 = this.fCount - 1 - this.h1;
    if (k1 >= 0) {
      const from = Math.max(this.fFrom, k1 - this.h1);
      this.m1.push(median(this.f.slice(from - this.fFrom, k1 + this.h1 + 1 - this.fFrom)));
      this.m1Count++;
    }
    const k2 = this.m1Count - 1 - this.h2;
    let out: number | null = null;
    if (k2 >= 0) {
      const from = Math.max(this.m1From, k2 - this.h2);
      const base = median(this.m1.slice(from - this.m1From, k2 + this.h2 + 1 - this.m1From));
      out = this.f[k2 - this.fFrom] - base;
      this.outCount++;
    }
    // keep what the next medians and the output still need
    const fKeep = Math.min(this.outCount, this.fCount - 2 * this.h1 - 1);
    if (fKeep - this.fFrom > 512) { this.f.splice(0, fKeep - this.fFrom); this.fFrom = fKeep; }
    const m1Keep = this.m1Count - 2 * this.h2 - 1;
    if (m1Keep - this.m1From > 512) { this.m1.splice(0, m1Keep - this.m1From); this.m1From = m1Keep; }
    return out;
  }
}

function argmax(a: Float32Array, from: number, to: number) {
  let best = from;
  for (let k = from; k <= to; k++) if (a[k] > a[best]) best = k;
  return best;
}

function median(values: number[]) {
  const s = values.slice().sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

// ---- Measures shown on the pages ----

export const length = (v: Vec3) => Math.hypot(v[0], v[1], v[2]);

/** Angle in the frontal plane as on an ECG: 0° to the left, +90° to the feet. */
export function frontalAxis(v: Vec3) {
  return (Math.atan2(v[1], v[0]) * 180) / Math.PI;
}

/** Angle between two vectors in space, in degrees. */
export function angleBetween(a: Vec3, b: Vec3) {
  const cos = (a[0] * b[0] + a[1] * b[1] + a[2] * b[2]) / (length(a) * length(b));
  return (Math.acos(Math.max(-1, Math.min(1, cos))) * 180) / Math.PI;
}

// ---- Where in the beat a moment is ----

export type Wave = "P" | "PR" | "QRS" | "ST" | "T" | "rest";

/**
 * What the heart does at sample number n, from the beats found and the timing of the
 * average beat. The electrical part (wave, fronts) comes from the recording; how the
 * muscle moves after it (atria, ventricles) is a textbook timing, not measured.
 */
export type Phase = {
  wave: Wave;
  /** s since the R peak of the beat n belongs to. */
  sinceR: number;
  /** Progress 0..1 of the P wave, the QRS and the T wave through the heart; outside means before or after. */
  pFront: number;
  qrsFront: number;
  tFront: number;
  /** How far the atria and the ventricles have contracted, 0 relaxed to 1. */
  atria: number;
  ventricles: number;
};

export function phaseAt(vcg: LiveVcg, n: number): Phase | null {
  const t = vcg.template;
  if (!t || !vcg.beats.length) return null;
  const fs = vcg.fs;
  // The beat whose P wave has started by n
  let k = -1;
  for (let b = vcg.beats.length - 1; b >= 0; b--) {
    if ((n - vcg.beats[b]) / fs >= t.pOn - 0.02) { k = b; break; }
  }
  if (k < 0) return null;
  const prev = k > 0 ? (n - vcg.beats[k - 1]) / fs : Infinity;
  return phaseOf(t, (n - vcg.beats[k]) / fs, prev);
}

/** The phase rel s after an R peak, with the R peak before it prevRel s back. */
export function phaseOf(t: Template, rel: number, prevRel = Infinity): Phase {
  return {
    wave: waveAt(t, rel),
    sinceR: rel,
    pFront: (rel - t.pOn) / Math.max(0.02, t.pOff - t.pOn),
    qrsFront: (rel - t.qrsOn) / Math.max(0.02, t.qrsOff - t.qrsOn),
    tFront: (rel - t.tOn) / Math.max(0.04, t.tEnd - t.tOn),
    atria: atrialContraction(rel - t.pPeak),
    ventricles: Math.max(ventricularContraction(rel, t), ventricularContraction(prevRel, t)),
  };
}

export function waveAt(t: Template, rel: number): Wave {
  return rel < t.pOn ? "rest" : rel <= t.pOff ? "P" : rel < t.qrsOn ? "PR" : rel <= t.qrsOff ? "QRS"
    : rel < t.tOn ? "ST" : rel <= t.tEnd ? "T" : "rest";
}

/** The average beat rel s after its R peak, between samples linearly; zero outside it. */
export function templateAt(t: Template, rel: number, out: Vec3 = [0, 0, 0]): Vec3 {
  const f = t.pre + rel * t.fs;
  const k = Math.floor(f);
  if (k < 0 || k + 1 >= t.x.length) { out[0] = out[1] = out[2] = 0; return out; }
  const w = f - k;
  out[0] = t.x[k] + (t.x[k + 1] - t.x[k]) * w;
  out[1] = t.y[k] + (t.y[k + 1] - t.y[k]) * w;
  out[2] = t.z[k] + (t.z[k + 1] - t.z[k]) * w;
  return out;
}

/**
 * The slowed replay of the average beat: where in it (s from the R peak) it is at
 * performance.now() = now, looping once per mean beat-to-beat time.
 */
export function replayAt(t: Template, now: number, slower: number) {
  const { from, loop } = replayLoop(t);
  return from + (((now / 1000) / slower) % loop);
}

/** Where the replay of the average beat starts (s from the R peak) and how long one turn is. */
export function replayLoop(t: Template) {
  const from = Math.max(-t.pre / t.fs, t.pOn - 0.12);
  return { from, loop: Math.max(t.rr, t.tEnd + 0.3 - from) };
}

/** The atria squeeze in the 170 ms after the peak of the P wave. */
export function atrialContraction(sinceP: number) {
  const from = 0.03, length = 0.17;
  const u = (sinceP - from) / length;
  return u <= 0 || u >= 1 ? 0 : Math.sin(Math.PI * u) ** 2;
}

/**
 * The ventricles start to squeeze about 40 ms after the R peak, are smallest around the end
 * of the T wave, and relax over the 180 ms after it.
 */
function ventricularContraction(sinceR: number, t: Template) {
  const start = 0.04, end = Math.max(t.tEnd, start + 0.1), relax = 0.18;
  if (sinceR < start) return 0;
  if (sinceR <= end) return 1 - Math.pow(1 - (sinceR - start) / (end - start), 2.2);
  if (sinceR <= end + relax) return Math.pow(1 - (sinceR - end) / relax, 2);
  return 0;
}
