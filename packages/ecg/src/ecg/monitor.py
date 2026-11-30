"""The live 12 lead monitor: everything that can be read from the eight channels while
the stream runs. The Monitor tab of the dashboard shows it.

    monitor = Monitor(cfg, fs)
    monitor.feed(chunk)        # every batch of samples, all 8 channels
    monitor.tick(now_n)        # once per second: rate, rhythm, HRV, breathing, stress score
    monitor.report()           # every few seconds: the average beat in 12 leads and the findings

Beats are found in all leads together: the spatial magnitude of the eight independent
leads (I, II, V1 to V6) runs through the same detector as the single channel ECG
(beats.py). A sticker that comes loose is left out of the magnitude.

Every beat is then labelled by comparing its QRS in all leads with the usual shapes. Up to
two shapes are learned (shape groups): the first one, and a second one that keeps coming
back, e.g. the paced beats and the person's own. Which group is which comes from the
pacing context (pacing.py): without a pacemaker the first group is the person's own and
the second one a recurring extra beat.

    N  normal: the person's own usual shape, on time
    S  early, the usual shape: the pattern of a premature atrial beat
    V  a different shape and wide or early: the pattern of a premature ventricular beat
    X  a different shape, neither early nor wide: most often noise or movement
    P  paced: the shape the pacemaker makes
    F  fusion: the person's own beat and the paced one meet, a shape between the two
    U  not classified (its signal was lost in a gap)

Only distances between two N beats count for HRV, as in a Holter report: paced beats come
at the device's interval and say nothing about the nervous system.
"""

import re
from collections import Counter, deque
from dataclasses import dataclass

import numpy as np

from biosignal import Bandpass, Chain, Chunk, Notch
from ecg import findings, morphology, pacing, respiration
from ecg.atria import MIN_FOUND, AtrialRhythm
from ecg import state as stress
from ecg.beats import BeatDetector
from ecg.config import EcgConfig
from ecg.hrv import frequency_domain, normal_intervals, time_domain
from ecg.leads import LEADS, MATRIX, lead_ok, twelve_leads
from ecg.protocols import PROTOCOLS

STICKERS = ("LA", "LL", "V1", "V2", "V3", "V4", "V5", "V6")   # channel 1..8, as on the Placement tab
REMEMBER_S = 600.0      # beats are kept this long
BUFFER_S = 30.0         # s of signal kept for the shape of the beats
MORPH_S = 20.0          # s the average beat is taken from
NOW_S, WINDOW_S, SILENT_S = 10.0, 60.0, 3.0
FREQ_S = 300.0          # LF and HF need at least 2 minutes, this many are used
BASELINE_S = 180.0      # the provisional baseline: the first calm 3 minutes
TREND_EVERY_S, TREND_POINTS = 10.0, 90   # 15 minutes of trend
CHECK_S = 2.0
FLAT_UV, WILD_UV = 1.0, 2000.0  # RMS of a channel outside this: not usable
QRS_WIN = (-0.10, 0.16)         # s around the R peak compared between beats (wide enough for a paced QRS)
BASE_WIN = (-0.14, -0.10)       # s, the level before the QRS
SHIFT_S = 0.14                  # s a beat may be moved to line up with a shape group: on a wide QRS the
                                # peak of the magnitude can jump from one lobe to the other
EARLY = 0.80                    # a beat earlier than this share of the usual distance is early
SHAPE_CORR = 0.90
TEMPLATE_BEATS = 20
INDEP = morphology.INDEPENDENT
GROUP_SEED = 4                  # this many beats of one new shape make a second shape group
ATRIA_WINDOW_S = 90.0           # s of P waves behind HRV and the score: a third of them hide under QRS complexes
PACING_EVERY_S = 5.0            # s between two looks at the pacing evidence
FLOOR_S = 300.0                 # s of beat distances behind the rate floor
SPIKE_UV, SPIKE_CHANNELS = 200.0, 6
PAUSE_MARGIN = 1.10             # a beat distance this much over the lower rate interval is too long
NOT_ODD = ("N", "P", "F")       # beats that do not count as extra beats for the stress score


class ShapeGroup:
    """One learned QRS shape: the last TEMPLATE_BEATS beats of it in all leads."""

    def __init__(self, gid: int):
        self.id = gid
        self.templates: deque = deque(maxlen=TEMPLATE_BEATS)
        self.widths: deque = deque(maxlen=TEMPLATE_BEATS)
        self.amps: deque = deque(maxlen=TEMPLATE_BEATS)

    def ready(self, k: int = 5) -> bool:
        return len(self.templates) >= k

    def add(self, qrs, width, amp):
        self.templates.append(qrs)
        self.amps.append(amp)
        if width is not None:
            self.widths.append(width)

    def template(self):
        return np.median(np.array(self.templates), axis=0)

    def width(self):
        return float(np.median(self.widths)) if self.widths else None

    def amp(self):
        return float(np.median(self.amps))


@dataclass
class Beat:
    n: float                    # sample number of the R peak
    t: float                    # s
    run_start: bool             # samples were lost before it: the distance to the last beat is unknown
    kind: str | None = None
    amp: float = np.nan         # µV, spatial size of the QRS
    axis: float = np.nan        # degrees, frontal QRS direction
    width_ms: float | None = None
    corr: float | None = None
    group: int | None = None    # the shape group it matched
    rr: float | None = None     # s since the beat before, if nothing was lost
    early: bool = False
    wide: bool = False
    amp_ok: bool = True
    spike: bool = False         # a pacing pulse just before it
    corrs: dict | None = None   # similarity with each shape group


class Monitor:
    def __init__(self, cfg: EcgConfig | None = None, fs: float = 250.0, baseline: dict | None = None,
                 profile: dict | None = None):
        self.cfg, self.fs = cfg or EcgConfig(), fs
        steps = [Bandpass(*self.cfg.bandpass, fs=fs, order=self.cfg.bandpass_order)]
        if self.cfg.notch:
            steps.append(Notch(self.cfg.notch, fs=fs, q=self.cfg.notch_q))
        self.filter = Chain(*steps)
        self.detector = BeatDetector(fs)
        self.beats: deque[Beat] = deque()
        self.counts_total = Counter()
        self.channel_ok = [True] * 8
        self.baseline = baseline
        self.protocol = None
        self.results: dict = {}
        self.finished: list = []        # results not yet collected by the hub
        self.trend: deque = deque(maxlen=TREND_POINTS)
        self.now = 0.0
        self._breaths: deque = deque()  # (t, rate, clarity)
        self.groups = [ShapeGroup(0), ShapeGroup(1)]
        self.roles = {0: "own", 1: "other"}
        self._candidates: deque = deque(maxlen=12)   # beats of no group: a second group may form
        self.profile = profile          # what the person said about their pacemaker (pacing.py)
        self.detection = pacing.detect({})
        self.pacing = pacing.context(self.detection, profile)
        self._pacing_t = None
        self._group_measure: dict = {}  # shape group -> measure() of its average beat
        # With a complete AV block the sinus node still follows the nervous system: its P waves
        # stand in for the beats in HRV, the stress score and the guided tests (atria.py)
        self.atria = AtrialRhythm(self.breathing)
        self.atria_used = False
        self.atria_why = None
        self._nn_rr: deque = deque(maxlen=8)
        self._rhythm: dict = {}
        self._last_n = None
        self._trend_t = None
        self._restart()

    # ---- the stream ------------------------------------------------------

    def _restart(self):
        self.filter.reset()
        self.detector.reset()
        self._run_n = None
        self._break = True
        self._n = np.empty(0, dtype=np.int64)
        self._raw = np.empty((0, 8))
        self._clean = np.empty((0, 8))

    def feed(self, chunk: Chunk) -> dict:
        """Add samples of all 8 channels. Returns the clean signal of the chunk
        (samples, 8), whether samples were lost before it, and the new beats."""
        if chunk.data.shape[1] < 8:
            raise ValueError(f"the monitor needs 8 channels, the chunk has {chunk.data.shape[1]}")
        gap = not chunk.follows(self._last_n)
        starts = np.flatnonzero(np.diff(chunk.n) != 1) + 1
        cleans, found = [], []
        for k, (raw, n) in enumerate(zip(np.split(chunk.data[:, :8], starts), np.split(chunk.n, starts))):
            if not len(raw):
                continue
            if k or gap:
                found += self._add(self.detector.flush()[0])
                self._restart()
            if self._run_n is None:
                self._run_n = int(n[0])
            clean = self.filter(raw)
            self._keep(n, raw, clean)
            found += self._add(self.detector.process(self._magnitude(clean))[0])
            cleans.append(clean)
        if len(chunk):
            self._last_n = int(chunk.n[-1])
        return {"clean": np.concatenate(cleans) if cleans else np.empty((0, 8)),
                "reset": gap or not chunk.continuous, "beats": found}

    def _magnitude(self, clean):
        use = [k for k, ok in zip(INDEP, self._lead_ok()) if ok] or list(INDEP)
        leads = clean @ MATRIX[use].T
        return np.sqrt(np.sum(leads ** 2, axis=1))

    def _lead_ok(self):
        ok = lead_ok(self.channel_ok)
        return [ok[k] for k in INDEP]

    def _keep(self, n, raw, clean):
        keep = int(BUFFER_S * self.fs)
        self._n = np.concatenate([self._n, n])[-keep:]
        self._raw = np.concatenate([self._raw, raw])[-keep:]
        self._clean = np.concatenate([self._clean, clean])[-keep:]

    def _add(self, positions) -> list:
        out = []
        for p in positions:
            n = self._run_n + float(p)
            self.beats.append(Beat(n=n, t=n / self.fs, run_start=self._break))
            self._break = False
            out.append(n)
        return out

    # ---- once per second ----------------------------------------------------

    def tick(self, now_n: int) -> dict:
        """Everything that changes from second to second, ready to be sent as JSON."""
        now = self.now = now_n / self.fs
        self._check_channels()
        self._classify()
        while self.beats and now - self.beats[0].t > REMEMBER_S:
            self.beats.popleft()
        if self._pacing_t is None or now - self._pacing_t >= PACING_EVERY_S:
            self._pacing_t = now
            self._update_pacing(now)
        self._series = self._intervals()
        out = {"signal": "waiting", "beats_total": int(sum(self.counts_total.values())),
               "channels_ok": self.channel_ok, "stickers": STICKERS,
               "hr": None, "hr_minute": None, "window_s": 0.0}
        if self.beats:
            out["signal"] = "ok" if now - self.beats[-1].t <= SILENT_S else "lost"
        out["hr"] = self.hr(now - NOW_S, now) if out["signal"] == "ok" else None

        end, rr, normal, plausible, kinds_ok = self._series
        minute = end > now - WINDOW_S
        if minute.any():
            out["window_s"] = round(float(min(WINDOW_S, now - end[minute][0])), 1)
        td = time_domain(rr[minute], normal[minute]) if minute.sum() >= 10 else None
        out["hr_minute"] = round(td["mean_hr"], 1) if td else None
        if self.pacing["paced"] and minute.sum() >= 10:   # paced beats are not NN: every beat counts
            out["hr_minute"] = self.hr(now - WINDOW_S, now)

        out["rhythm"] = self._rhythm = self._rhythm_now(now, out)
        out["breathing"] = self._breathing_now(now)
        out["rhythm"]["follows_breath"] = self._follows_breath(out["breathing"])
        out["atrial"] = self._atrial_now(now)
        if self.atria_used:
            series = self.atria.intervals()
            a_end, a_pp, a_normal = series
            a_min = a_end > now - ATRIA_WINDOW_S
            td = time_domain(a_pp[a_min], a_normal[a_min]) if a_min.sum() >= 10 else None
            out["hrv"] = self._hrv_now(now, td, series)
            out["hrv"]["window_s"] = ATRIA_WINDOW_S
        else:
            out["hrv"] = self._hrv_now(now, td)

        recent = [b for b in self.beats if b.t > now - WINDOW_S and b.kind not in (None, "U")]
        odd = sum(b.kind not in NOT_ODD for b in recent) / len(recent) if recent else 0.0
        if self.atria_used and td is None:   # the rate alone, from every P to P distance seen
            rate = self.atria.hr(now - ATRIA_WINDOW_S, now)
            td = {"mean_hr": rate, "rmssd_ms": None, "n": 0} if rate else None
        now_stats = {"hr": round(td["mean_hr"], 1) if self.atria_used and td else out["hr_minute"],
                     "rmssd_ms": td["rmssd_ms"] if td else None, "n_normal": td["n"] if td else 0}
        if (self.atria_used and self.baseline and self.baseline.get("source") == "provisional"
                and self.baseline.get("basis", "beats") != "atria"):
            self.baseline = None      # a provisional baseline of the beats: make one of the P waves instead
        if self.baseline is None and self.protocol is None:
            self._try_provisional_baseline(now)
        if self.atria_used:   # the sinus node: scored as a heart without a pacemaker, against a P wave baseline
            out["state"] = stress.score(now_stats, self.baseline, out["breathing"]["rate"], 0.0, basis="atria")
        else:
            out["state"] = stress.score(now_stats, self.baseline, out["breathing"]["rate"], odd,
                                        paced=self.pacing["paced"], paced_share=out["rhythm"]["paced_share"])
        out["pacing"] = self.pacing_summary()

        self._run_protocol(now)
        out["protocol"] = self.protocol.state(now) if self.protocol else None
        out["results"] = self.results
        out["baseline"] = self.baseline
        if self._trend_t is None or now - self._trend_t >= TREND_EVERY_S:
            self._trend_t = now
            self.trend.append({"t": round(now, 1), "hr": out["hr"], "rmssd_ms": now_stats["rmssd_ms"],
                               "breathing": out["breathing"]["rate"], "score": out["state"]["score"]})
        out["trend"] = list(self.trend)
        out["tachogram"] = self._tachogram(now)
        return out

    def _check_channels(self):
        keep = int(CHECK_S * self.fs)
        if len(self._clean) < keep:
            return
        piece = self._clean[-keep:]
        rms = np.sqrt(np.mean((piece - piece.mean(axis=0)) ** 2, axis=0))
        self.channel_ok = [bool(FLAT_UV < r < WILD_UV) for r in rms]

    def _classify(self):
        """Label every beat whose QRS is in the buffer by now."""
        if not len(self._n):
            for b in self.beats:
                if b.kind is None and b.t < self.now - 2:
                    b.kind = "U"
            return
        first, last = int(self._n[0]), int(self._n[-1])
        shift_max = round(SHIFT_S * self.fs)
        a0 = round(BASE_WIN[0] * self.fs) - shift_max
        b1 = round(QRS_WIN[1] * self.fs) + shift_max
        base_len = round((BASE_WIN[1] - BASE_WIN[0]) * self.fs)
        qrs_from = round((QRS_WIN[0] - BASE_WIN[0]) * self.fs)
        use = [i for i, ok in enumerate(self._lead_ok()) if ok] or list(range(len(INDEP)))
        prev = None
        for beat in self.beats:
            if beat.kind is not None:
                prev = beat
                continue
            c = int(round(beat.n))
            if c + b1 > last:
                break                                    # its QRS is not complete yet
            if c + a0 < first:
                beat.kind = "U"
                self.counts_total["U"] += 1
                prev = beat
                continue
            i = c - first

            def window(shift=0):
                seg = self._clean[i + a0 + shift_max + shift:i + b1 - shift_max + shift] @ MATRIX.T
                return seg - seg[:base_len].mean(axis=0)

            y = window()
            qrs = y[qrs_from:][:, list(INDEP)]          # (samples, 8 independent leads)
            centre = -round(QRS_WIN[0] * self.fs)
            mag = np.sqrt(np.sum(qrs[:, use] ** 2, axis=1))
            near = slice(max(0, centre - round(0.03 * self.fs)), centre + round(0.03 * self.fs) + 1)
            beat.amp = float(mag[near].max())
            area = y[qrs_from + centre - round(0.05 * self.fs):qrs_from + centre + round(0.07 * self.fs)].sum(axis=0)
            beat.axis = float(np.degrees(np.arctan2(area[5], area[0])))
            def width_at(shift=0):
                j = i + shift
                lo = max(0, j - round(0.2 * self.fs))
                seg = self._clean[lo:j + round(0.25 * self.fs)] @ MATRIX.T
                return self._width(seg[:, list(INDEP)][:, use], j - lo)

            beat.width_ms = width_at()
            beat.spike = self._spike(i)

            first_group = self.groups[0]
            moved = 0
            if not first_group.ready():
                # learning the usual shape; a P wave caught as a beat must not become it
                if first_group.ready(1) and beat.amp > 3 * first_group.amp():
                    for b in self.beats:
                        if b.group == 0 and b.kind not in (None, "U"):
                            self._relabel(b, group=None)
                    self.groups[0] = first_group = ShapeGroup(0)
                if first_group.ready(1) and beat.amp < first_group.amp() / 3:
                    beat.amp_ok = False
                else:
                    beat.group = 0
                    first_group.add(qrs, beat.width_ms, beat.amp)
            else:
                beat.corrs, best = {}, None
                for g in self.groups:
                    if not g.ready(3):
                        continue
                    template = g.template()[:, use]
                    corr, k = self._similarity(qrs[:, use], template), 0
                    if corr < SHAPE_CORR:   # the R peak may sit on another lobe of the same QRS
                        for s in range(-shift_max, shift_max + 1, 2):
                            c2 = self._similarity(window(s)[qrs_from:][:, list(INDEP)][:, use], template)
                            if c2 > corr:
                                corr, k = c2, s
                        for s in (k - 1, k + 1):
                            if abs(s) <= shift_max:
                                c2 = self._similarity(window(s)[qrs_from:][:, list(INDEP)][:, use], template)
                                if c2 > corr:
                                    corr, k = c2, s
                    beat.corrs[g.id] = corr
                    t_width, t_amp = g.width(), g.amp()
                    amp = beat.amp if not k else float(np.sqrt(np.sum(
                        window(k)[qrs_from:][:, list(INDEP)][:, use] ** 2, axis=1))[near].max())
                    width = beat.width_ms if not k else width_at(k)
                    same = corr >= SHAPE_CORR and not (
                        width is not None and t_width is not None and width > t_width + 30.0)
                    amp_ok = 0.25 * t_amp < amp < 4.0 * t_amp
                    if g.id == 0:
                        beat.corr, beat.amp_ok = corr, amp_ok
                        beat.wide = beat.width_ms is not None and t_width is not None and (
                            beat.width_ms >= max(120.0, t_width + 40.0))
                    if same and amp_ok and (best is None or corr > best[1]):
                        best = (g, corr, k)
                if best is not None:
                    beat.group = best[0].id
                    moved = best[2]
                    if moved:   # the same moment of the beat as in its group: distances stay true
                        beat.n += moved
                        beat.t = beat.n / self.fs
                        qrs = window(moved)[qrs_from:][:, list(INDEP)]
                        beat.amp = float(np.sqrt(np.sum(qrs[:, use] ** 2, axis=1))[near].max())
                        beat.width_ms = width_at(moved)
                        beat.amp_ok = True
                else:
                    self._candidate(beat, qrs[:, use], qrs)
            beat.rr = None if prev is None or beat.run_start else beat.t - prev.t
            usual = float(np.median(self._nn_rr)) if len(self._nn_rr) >= 3 else None
            beat.early = beat.rr is not None and usual is not None and beat.rr < EARLY * usual
            if best_group := (self.groups[beat.group] if beat.group is not None and first_group.ready()
                              and beat.corrs is not None else None):
                if not beat.early:
                    best_group.add(qrs, beat.width_ms, beat.amp)
            beat.kind = self._kind_of(beat)
            self.counts_total[beat.kind] += 1
            if beat.rr is not None and prev is not None and beat.group is not None and prev.group == beat.group \
                    and not beat.early and beat.kind != "X":
                self._nn_rr.append(beat.rr)
            prev = beat

    def _candidate(self, beat, shape, qrs):
        """A beat of no shape group. Once GROUP_SEED beats of one new shape came, they make
        the second group."""
        second = self.groups[1]
        if second.ready(1):
            return
        self._candidates.append((beat, shape, qrs))
        alike = [c for c in self._candidates if self._similarity(c[1], shape) >= SHAPE_CORR]
        if len(alike) < GROUP_SEED:
            return
        for b, _, q in alike:
            second.add(q, b.width_ms, b.amp)
            if b is not beat:
                self._relabel(b, group=1)
            else:
                b.group = 1
        self._candidates.clear()

    def _kind_of(self, beat) -> str:
        role = self.roles.get(beat.group) if beat.group is not None else None
        if beat.group == 0 and not self.groups[0].ready() and role == "own":
            return "N"
        if beat.group is None and not self.groups[0].ready():
            return "X"
        paced = next((g for g, r in self.roles.items() if r == "paced"), None)
        if role == "own":
            if paced is not None and self._fusion_like(beat, paced, strict=True):
                return "F"
            return "S" if beat.early else "N"
        if role == "paced":
            return "P"
        if not beat.amp_ok:
            return "X"
        if role is None and paced is not None and not beat.early and self._fusion_like(beat, paced):
            return "F"
        if beat.wide or (beat.early and (beat.corr or 0) < 0.8):
            return "V"
        return "X"

    def _fusion_like(self, beat, paced: int, strict: bool = False) -> bool:
        """Between the paced shape and the own one, and when the device would pace. strict:
        the beat matched the own shape, so it must come exactly at the pacing interval."""
        c = (beat.corrs or {}).get(paced)
        if c is None or c < (0.75 if strict else 0.45):
            return False
        lri = self.pacing.get("lower_rate_interval_s")
        if lri and beat.rr is not None and self.pacing.get("kind") != "tracking":
            return abs(beat.rr - lri) <= (0.02 if strict else 0.10) * lri   # the peak of a fusion beat may sit elsewhere
        return not strict

    def _relabel(self, beat, group="keep"):
        if group != "keep":
            beat.group = group
        if beat.kind in (None, "U"):
            return
        new = self._kind_of(beat)
        if new != beat.kind:
            self.counts_total[beat.kind] -= 1
            self.counts_total[new] += 1
            beat.kind = new

    def _spike(self, i) -> bool:
        """A one-sample jump in most channels in the 100 ms before the R peak at buffer index i."""
        lo, hi = i - round(0.10 * self.fs), i - 1
        if lo < 1 or hi + 1 >= len(self._raw):
            return False
        x = self._raw[lo - 1:hi + 2]
        d2 = np.abs(x[1:-1] - (x[:-2] + x[2:]) / 2)
        quiet = self._raw[max(0, i - round(0.5 * self.fs)):lo]
        if len(quiet) < 5:
            return False
        q2 = np.abs(quiet[1:-1] - (quiet[:-2] + quiet[2:]) / 2)
        floor = np.maximum(SPIKE_UV, 10 * np.median(q2, axis=0))
        return bool(np.any(np.sum(d2 > floor, axis=1) >= SPIKE_CHANNELS))

    def _width(self, qrs, centre):
        v = np.sqrt(np.sum(np.diff(qrs, axis=0) ** 2, axis=1))
        lo, hi = max(0, centre - round(0.08 * self.fs)), centre + round(0.04 * self.fs)
        if hi <= lo or v[lo:hi].max() <= 0:
            return None
        vmax = float(v[lo:hi].max())
        busy = np.flatnonzero(v > 0.3 * vmax)
        on = morphology._walk(v, int(busy[0]), -1, 0.1 * vmax, 2, len(v))
        off = morphology._walk(v, int(busy[-1]), +1, 0.1 * vmax, 2, len(v))
        if on is None or off is None:
            return None
        return round((off + 1 - on) * 1000.0 / self.fs, 1)

    @staticmethod
    def _similarity(x, template):
        """Correlation of one QRS with the usual one, lead by lead, weighted by how
        big the QRS is in each lead."""
        num = den = 0.0
        for k in range(x.shape[1]):
            a, b = x[:, k] - x[:, k].mean(), template[:, k] - template[:, k].mean()
            w = float(np.sum(b * b))
            if w <= 0 or np.sum(a * a) <= 0:
                continue
            num += w * float(np.sum(a * b) / np.sqrt(np.sum(a * a) * w))
            den += w
        return round(num / den, 3) if den else 0.0

    def _intervals(self):
        b = list(self.beats)
        if len(b) < 2:
            e = np.empty(0)
            return e, e, e.astype(bool), e.astype(bool), e.astype(bool)
        t = np.array([x.t for x in b])
        kinds = [x.kind for x in b]
        rr, end = np.diff(t), t[1:]
        cont = np.array([not x.run_start for x in b[1:]])
        nn = cont & np.array([kinds[i] == "N" and kinds[i + 1] == "N" for i in range(len(b) - 1)])
        known = np.array([kinds[i] not in ("X", "U", None) and kinds[i + 1] not in ("X", "U", None)
                          for i in range(len(b) - 1)])
        joined = cont & known                      # both beats classified, nothing lost between them
        plausible = joined & (rr >= 0.25) & (rr <= 3.0)
        return end, rr, normal_intervals(rr, nn), plausible, joined

    # ---- what the tests and the score read ---------------------------------------

    def stats(self, t0: float, t1: float) -> dict | None:
        end, rr, normal, plausible, _ = self._intervals()
        sel = (end > t0) & (end <= t1)
        if sel.sum() < 10:
            return None
        td = time_domain(rr[sel], normal[sel])
        if td is None:
            return None
        return {"hr": td["mean_hr"], "rmssd_ms": td["rmssd_ms"], "sdnn_ms": td["sdnn_ms"], "n": td["n"],
                "share_normal": float(normal[sel].sum() / sel.sum()),
                "covered_s": float(end[sel][-1] - end[sel][0])}

    def hr(self, t0: float, t1: float) -> float | None:
        end, rr, _, plausible, _ = self._series if hasattr(self, "_series") else self._intervals()
        sel = (end > t0) & (end <= t1) & plausible
        return round(60.0 / float(rr[sel].mean()), 1) if sel.sum() >= 2 else None

    def breathing(self, t0: float, t1: float) -> float | None:
        rates = [r for t, r, c in self._breaths if t0 <= t <= t1 and c >= 0.25]
        return float(np.median(rates)) if rates else None

    def rr_after(self, t: float) -> list:
        end, rr, _, plausible, _ = self._intervals()
        return rr[(end > t) & plausible].tolist()

    def baseline_from(self, t0: float, t1: float) -> dict | None:
        """Heart rate, RMSSD and their spread in calm rest between t0 and t1."""
        b = stress.baseline_from(self, t0, t1)
        return None if b is None else {**b, "basis": "beats"}

    # ---- the parts of tick() -------------------------------------------------------

    def _rhythm_now(self, now, out):
        end, rr, normal, plausible, joined = self._series
        recent = [b for b in self.beats if b.t > now - WINDOW_S and b.kind is not None]
        counts = Counter(b.kind for b in recent if b.kind != "U")
        sequence = "".join(b.kind for b in recent if b.kind in "NSVXPF")
        pattern = ("run" if "VVV" in sequence else "couplet" if "VV" in sequence
                   else "bigeminy" if re.search(r"(V[NSPF]){3}|([NSPF]V){3}", sequence) else None)
        minute = end > now - WINDOW_S
        steps = rr[minute & plausible]
        irregularity = None
        if len(steps) >= 10:
            irregularity = round(float(np.sqrt(np.mean(np.diff(steps) ** 2)) / steps.mean()), 3)
        long_rr = rr[minute & joined]
        pauses = int(np.sum(long_rr >= self.cfg.pause_s))
        classified = sum(counts.get(k, 0) for k in "NSVPF")
        lri = self.pacing.get("lower_rate_interval_s")
        too_long = long_rr[long_rr > PAUSE_MARGIN * lri] if lri else np.empty(0)
        return {"hr": out["hr_minute"] or out["hr"], "counts": {k: int(counts.get(k, 0)) for k in "NSVXPF"},
                "counts_total": {k: int(self.counts_total.get(k, 0)) for k in "NSVXPFU"},
                "pattern": pattern, "irregularity": irregularity, "pauses": pauses,
                "longest_rr_s": round(float(long_rr.max()), 2) if len(long_rr) else None,
                "paced_share": round((counts.get("P", 0) + counts.get("F", 0)) / classified, 3) if classified else None,
                "over_lower_rate": int(len(too_long)),
                "longest_over_lower_rate_s": round(float(too_long.max()), 2) if len(too_long) else None,
                "window_s": out["window_s"]}

    def _breathing_now(self, now):
        b = [x for x in self.beats if x.t > now - respiration.WINDOW_S and x.kind not in (None, "U")]
        out = {"rate": None, "clarity": None, "by_method": {}, "wave": [], "wave_hz": respiration.GRID_HZ,
               "source": None, "rsa_bpm": None, "resonance": None, "peak_per_min": None, "paced_note": None}
        if len(b) >= respiration.MIN_BEATS:
            t = np.array([x.t for x in b])
            normal = np.array([x.kind == "N" for x in b])
            rr = np.r_[np.nan, np.diff(t)]
            rr[~(normal & np.r_[False, normal[:-1]])] = np.nan
            rr[np.r_[True, [x.run_start for x in b[1:]]]] = np.nan
            amp = np.where(normal, [x.amp for x in b], np.nan)
            axis = np.where(normal, [x.axis for x in b], np.nan)
            if np.isfinite(axis).any():   # unwrap around the usual direction, so -179° and +179° are close
                mid = np.nanmedian(axis)
                axis = (axis - mid + 180) % 360 - 180
            if self.pacing["paced"]:
                # the paced rate does not follow the breath: only the size and direction of the QRS do
                amp = np.array([x.amp for x in b])
                axis = np.array([x.axis for x in b])
                if np.isfinite(axis).any():
                    axis = (axis - np.nanmedian(axis) + 180) % 360 - 180
                out.update(respiration.breathing(t, {"amplitude": amp, "axis": axis}, now))
                out["paced_note"] = ("The pacemaker sets the heart rate, so it does not follow the breath: "
                                     "breathing is read from the size and direction of the QRS only, and "
                                     "resonance is left out.")
                if self.atria_used:   # the sinus node still swings with the breath
                    a_end, a_pp, a_normal = self.atria.intervals()
                    pp = np.where(a_normal, a_pp, np.nan)
                    rsa = respiration.breathing(a_end, {"rsa": pp}, now)["by_method"].get("rsa")
                    if rsa is not None:
                        out["by_method"]["rsa"] = rsa
                    out.update(respiration.resonance(a_end, pp, now))
                    out["paced_note"] = ("The pacemaker sets the ventricles, so the breathing rate is read from the size "
                                         "and direction of the QRS. The heart rate swing and resonance come from your "
                                         "P waves: your sinus node still follows the breath.")
            else:
                out.update(respiration.breathing(t, {"rsa": rr, "amplitude": amp, "axis": axis}, now))
                out.update(respiration.resonance(t, rr, now))
            if out["rate"] is not None:
                self._breaths.append((now, out["rate"], out["clarity"]))
        while self._breaths and now - self._breaths[0][0] > REMEMBER_S:
            self._breaths.popleft()
        return out

    @staticmethod
    def _follows_breath(breathing):
        rsa = breathing["by_method"].get("rsa")
        return bool(rsa and breathing["rate"] and abs(rsa - breathing["rate"]) <= 3 and (breathing["clarity"] or 0) >= 0.3)

    def _hrv_now(self, now, td, series=None):
        """series: (end, intervals, normal) to read from instead of the beats (the P waves)."""
        end, rr, normal = series if series is not None else self._series[:3]
        out = {"window_s": WINDOW_S}
        for key in ("mean_nn_ms", "sdnn_ms", "rmssd_ms", "pnn50", "sd1_ms", "sd2_ms", "n"):
            v = td.get(key) if td else None
            out[key] = None if v is None else round(float(v), 1)
        sel = end > now - FREQ_S
        fd = frequency_domain(end[sel], rr[sel], normal[sel]) if sel.sum() >= 60 else None
        out["lf_ms2"] = round(fd["lf_ms2"], 0) if fd else None
        out["hf_ms2"] = round(fd["hf_ms2"], 0) if fd else None
        out["lf_hf"] = round(fd["lf_hf"], 2) if fd and fd["lf_hf"] is not None else None
        out["spectrum"] = {"freq_hz": np.round(fd["freq_hz"], 4).tolist(),
                           "power": np.round(fd["power_ms2_per_hz"], 1).tolist()} if fd else None
        out["freq_window_s"] = round(float(min(FREQ_S, now - end[sel][0])), 0) if sel.any() else 0
        # the Poincaré plot: each normal beat distance against the next
        pair = normal[:-1] & normal[1:] & (end[1:] > now - FREQ_S)
        out["poincare"] = np.round(np.c_[rr[:-1][pair], rr[1:][pair]] * 1000).astype(int).tolist()
        out["note"] = None
        out["basis"] = "beats" if series is None else "atria"
        if series is not None:
            out["note"] = ("From your P waves: with the AV block your sinus node still follows your nervous system, "
                           "while the pacemaker sets the ventricles. A little less precise than from R peaks.")
        elif self.pacing["paced"]:
            if (out["n"] or 0) < 20:
                for key in ("mean_nn_ms", "sdnn_ms", "rmssd_ms", "pnn50", "sd1_ms", "sd2_ms", "lf_ms2", "hf_ms2", "lf_hf"):
                    out[key] = None
                out["spectrum"], out["poincare"] = None, []
                out["note"] = ("Not meaningful while the pacemaker sets the rhythm: paced beats come at the device's "
                               "interval, so their variation says nothing about the nervous system.")
            else:
                out["note"] = "From your own beats only: paced and fusion beats are left out."
        return out

    def _tachogram(self, now, seconds=120.0):
        end, rr, _, _, _ = self._series
        b = list(self.beats)[1:]
        keep = [i for i in range(len(end)) if end[i] > now - seconds and not b[i].run_start and rr[i] <= 3.0]
        return {"t": [round(float(end[i] - now), 2) for i in keep],
                "rr_ms": [round(float(rr[i] * 1000)) for i in keep],
                "kind": [b[i].kind or "?" for i in keep]}

    def _try_provisional_baseline(self, now):
        if not self.beats or now - self.beats[0].t < BASELINE_S:
            return
        if self.atria_used:
            b = self.atria.baseline_from(now - BASELINE_S, now)
            if b:
                self.baseline = {**b, "source": "provisional"}
            return
        recent = [b for b in self.beats if b.t > now - BASELINE_S and b.kind not in (None, "U")]
        if recent and sum(b.kind in ("P", "F") for b in recent) > 0.1 * len(recent):
            return   # never a baseline from paced stretches
        b = self.baseline_from(now - BASELINE_S, now)
        if b and self._rhythm.get("counts", {}).get("V", 0) < 3:
            self.baseline = {**b, "source": "provisional"}

    # ---- the pacemaker ------------------------------------------------------------

    def set_profile(self, profile: dict | None):
        """What the person said about their pacemaker (or None). Applies at once."""
        self.profile = profile
        self._apply_pacing()
        self.atria_used, self.atria_why = self._use_atria(self.now)

    def _update_pacing(self, now):
        if now - getattr(self, "_shape_t", -1e9) >= 15.0:   # the shape of each group, for the pacing site
            self._shape_t = now
            self.report()
        self.detection = pacing.detect(self._pacing_features(now))
        self._apply_pacing()
        self.atria_used, self.atria_why = self._use_atria(now)

    def _use_atria(self, now) -> tuple[bool, str | None]:
        """Whether the P waves stand in for the beats, and why not if they don't."""
        ctx = self.pacing
        if not ctx["paced"]:
            return False, None
        reason = (ctx.get("profile") or {}).get("reason")
        if ctx.get("af"):
            return False, "The atria fibrillate: there are no P waves to read the sinus node from."
        if reason == "sinus-node":
            return False, "Your pacemaker is for a slow sinus node, so its P waves don't show your nervous system well."
        if reason not in (None, "av-block") or ctx.get("av") != "independent":
            return False, None
        share = self.atria.found_share(now - WINDOW_S, now)
        if share is None or share < MIN_FOUND:
            return False, (f"Only {share:.0%} of your P waves were found in the last minute: the signal is too "
                           "noisy to read the sinus node from them." if share is not None else None)
        return True, None

    def _apply_pacing(self):
        self.pacing = pacing.context(self.detection, self.profile)
        roles = {0: "own", 1: "other"}
        g = self.detection.get("paced_group")
        if self.pacing["paced"] and g is not None:
            roles = {g: "paced", 1 - g: "own"}
        if roles != self.roles:
            self.roles = roles
            for b in self.beats:
                if b.group is not None or b.kind in ("F", "V", "X"):
                    self._relabel(b)

    def _pacing_features(self, now) -> dict:
        """The evidence of the last minutes, for pacing.detect()."""
        recent = [b for b in self.beats if b.t > now - FLOOR_S and b.kind not in (None, "U")]
        rr, rr_of, a = [], {}, None
        for b in recent:   # unclear beats (often a P wave caught as a beat) are stepped over
            if b.run_start:
                a = None
            if b.kind == "X" and not b.amp_ok:
                continue          # small: most often a P wave caught as a beat
            if b.kind == "X" and b.group is None:
                a = None          # unclear: the distances around it are unknown
                continue
            if a is not None and 0.3 <= b.t - a.t <= 2.5:
                rr.append(b.t - a.t)
                rr_of[id(b)] = b.t - a.t
            a = b
        floor = pacing.rate_floor(rr)
        out = {"beats": len(recent), "floor": floor, "groups": [],
               "ventricular_rate": round(60.0 / float(np.median(rr)), 1) if rr else None}
        tol = max(pacing.FLOOR_TOL, pacing.FLOOR_TOL * floor["rr_s"]) if floor else None
        for g in self.groups:
            mine = [b for b in recent if b.group == g.id]
            if len(mine) < 3:
                continue
            gaps = [rr_of[id(b)] for b in mine if id(b) in rr_of]
            at = float(np.mean([abs(x - floor["rr_s"]) <= tol for x in gaps])) if floor and gaps else 0.0
            out["groups"].append({"id": g.id, "n": len(mine), "width_ms": g.width(), "at_floor": round(at, 3),
                                  "amp": round(g.amp(), 1)})
        last = [b for b in recent if b.t > now - WINDOW_S]
        spiked = [b for b in last if b.spike]
        out["spike_share"] = len(spiked) / len(last) if last else 0.0
        if spiked and out["spike_share"] >= 0.5:
            out["spike_group"] = Counter(b.group for b in spiked).most_common(1)[0][0]
        out["shape"] = dict(self._group_measure)
        out.update(self._p_analysis())
        # one look of 30 s can be unclear (e.g. two P waves to three beats, in step): keep the last answer a minute
        av = out.get("av") or {}
        if av.get("av"):
            self._av_seen = (now, av)
        elif getattr(self, "_av_seen", None) and now - self._av_seen[0] <= 60:
            out["av"] = {**self._av_seen[1], "p_count": av.get("p_count", 0)}
        if out["af_share"] is not None:   # smoothed: one 30 s look is not enough to tell
            prev = getattr(self, "_af_share", None)
            self._af_share = out["af_share"] if prev is None else 0.7 * prev + 0.3 * out["af_share"]
            out["af_share"] = round(self._af_share, 3)
        # rate response: the floor beats running evenly faster than the floor for 30 s or more
        if floor and floor["even"] and out["groups"]:
            g = max(out["groups"], key=lambda x: x["at_floor"])["id"]
            run_from, prev = None, None
            for b in self.beats:
                x = rr_of.get(id(b))
                fast = (b.group == g and x is not None and x < 0.95 * floor["rr_s"]
                        and (prev is None or abs(x - prev) <= 0.02 * x))
                if fast:
                    run_from = b.t if run_from is None else run_from
                    if b.t - run_from >= 30:
                        out["rate_response"] = True
                        break
                else:
                    run_from = None
                prev = x
        return out

    def _p_analysis(self) -> dict:
        """The P waves in the buffer with every beat's QRS-T taken away."""
        if len(self._clean) < 10 * self.fs:
            return {"av": None, "af_share": None}
        first = int(self._n[0])
        leads = self._clean @ MATRIX.T
        r, groups, blank = [], [], []
        newest = (first + len(leads)) / self.fs
        for b in self.beats:
            if not first <= b.n < first + len(leads) or b.kind == "U":
                continue
            if b.kind is None:          # not classified yet: its QRS-T is still in the residual
                blank.append(b.n - first)
                newest = min(newest, b.t)
                continue
            if b.kind == "X" and not b.amp_ok:
                continue          # a small "beat" is most often a P wave: it stays in the residual
            if b.kind in ("X", "V", "F") or b.group is None:
                blank.append(b.n - first)
            else:
                r.append(b.n - first)
                groups.append(b.group)
        if len(r) < 6:
            return {"av": None, "af_share": None}
        resid = pacing.residual(leads, self.fs, r, groups, blank)
        p = pacing.p_waves(resid, self.fs)
        self.atria.add((first + pacing.refine_p(resid, self.fs, p)) / self.fs, lo=first / self.fs + 1.0, hi=newest - 0.6)
        av = pacing.av_relation(p / self.fs, np.array(r) / self.fs, len(leads) / self.fs)
        return {"av": av, "af_share": round(pacing.af_share(resid, self.fs, r, p), 3)}

    def _atrial_now(self, now) -> dict:
        """The sinus node from the P waves: rate, HRV of the last minute, and whether it is used."""
        s = self.atria.stats(now - ATRIA_WINDOW_S, now)
        share = self.atria.found_share(now - WINDOW_S, now)
        return {"used": self.atria_used, "why_not": self.atria_why,
                "rate": round(s["hr"], 1) if s else None,
                "rmssd_ms": None if not s or s["rmssd_ms"] is None else round(s["rmssd_ms"], 1),
                "sdnn_ms": round(s["sdnn_ms"], 1) if s else None, "n": s["n"] if s else 0,
                "found_share": None if share is None else round(share, 2)}

    def pacing_summary(self) -> dict:
        """The pacing context for the summary and /status, with the beat counts of the last minute."""
        recent = [b for b in self.beats if b.t > self.now - WINDOW_S and b.kind not in (None, "U", "X")]
        n = Counter(b.kind for b in recent)
        total = sum(n.values())
        return {**{k: v for k, v in self.pacing.items() if k != "detected"},
                "detected": {k: v for k, v in self.detection.items()},
                "paced_share": round((n["P"] + n["F"]) / total, 3) if total else None,
                "own_beats": int(n["N"] + n["S"]), "fusion_beats": int(n["F"]), "paced_beats": int(n["P"])}

    def paced_share(self, t0: float, t1: float) -> float | None:
        beats = [b for b in self.beats if t0 < b.t <= t1 and b.kind not in (None, "U", "X")]
        return sum(b.kind in ("P", "F") for b in beats) / len(beats) if beats else None

    # ---- guided tests -----------------------------------------------------

    def start(self, kind: str, **options) -> dict:
        if kind not in PROTOCOLS:
            raise ValueError(f"unknown test {kind!r}, known: {sorted(PROTOCOLS)}")
        self.protocol = PROTOCOLS[kind](self.now, **options)
        return self.protocol.state(self.now)

    def cancel(self):
        self.protocol = None

    def _run_protocol(self, now):
        p = self.protocol
        if p is None or not p.finished(now):
            return
        self._series = self._intervals()
        result = p.result(self)
        result["duration_s"] = p.total
        self.results[p.kind] = result
        self.finished.append(result)
        if p.kind == "resting" and result.get("ok") and result.get("rmssd_ms") is not None:
            self.baseline = {k: result[k] for k in ("hr", "rmssd_ms", "sdnn_ms", "ln_rmssd", "ln_rmssd_sd",
                                                     "hr_sd", "breathing", "beats", "share_normal")}
            self.baseline["basis"] = result.get("basis", "beats")
            self.baseline["source"] = "resting check"
            self.baseline["posture"] = result.get("posture")
        self.protocol = None

    # ---- every few seconds: the shape --------------------------------------------

    def report(self) -> dict:
        """The average beat of the last MORPH_S in 12 leads, its measurements, and the findings.

        With a pacemaker there is one average per kind of beat (paced, own, fusion): `groups`
        holds each, `primary` says which one `leads` and `measure` are (the most common)."""
        out = {"ok": False, "reason": None, "fs": self.fs, "t0_ms": morphology.SPAN[0] * 1000,
               "primary": None, "groups": {}, "pacing": self.pacing_summary()}
        need = int(8 * self.fs)
        if len(self._raw) < need:
            out["reason"] = "Collecting signal: the average beat needs about 10 seconds."
            return out
        raw = self._raw[-int(MORPH_S * self.fs):]
        n0 = int(self._n[-len(raw)])
        inside = [b for b in self.beats if n0 <= b.n < n0 + len(raw)]
        by_kind = {"own": [b.n - n0 for b in inside if b.kind == "N"],
                   "paced": [b.n - n0 for b in inside if b.kind == "P"],
                   "fusion": [b.n - n0 for b in inside if b.kind == "F"]}
        # the shape of each group, also before it is known to be paced (for the pacing site)
        by_group = {g.id: [b.n - n0 for b in inside if b.group == g.id and not b.early] for g in self.groups}
        if max(len(by_kind["own"]), len(by_kind["paced"])) < 5:
            out["reason"] = "Not enough regular beats yet for an average beat."
            return out
        x = morphology.zero_phase(raw, self.fs, (0.5, self.cfg.bandpass[1]), self.cfg.notch, self.cfg.notch_q)
        leads12 = twelve_leads(x)
        end, rr, normal, plausible, _ = self._series if hasattr(self, "_series") else self._intervals()
        sel = normal & (end > self.now - MORPH_S)
        if sel.sum() >= 3:
            rr_s = float(np.median(rr[sel]))
        else:
            sel = plausible & (end > self.now - MORPH_S)
            rr_s = float(np.median(rr[sel])) if sel.sum() >= 3 else 1.0
        from_channels = lead_ok(self.channel_ok)

        def average(positions, least=5):
            if len(positions) < least:
                return None
            avg = morphology.average_beat(leads12, self.fs, np.array(positions))
            if avg is None:
                return None
            beat, noise, used = avg
            centre = -round(morphology.SPAN[0] * self.fs)
            size = np.ptp(beat[centre - round(0.06 * self.fs):centre + round(0.08 * self.fs)], axis=0)
            ok = [bool(from_channels[k] and noise[k] < max(40.0, 0.15 * size[k])) for k in range(12)]
            m = morphology.measure(beat, self.fs, rr_s, noise, ok)
            if m is None:
                return None
            return {"leads": {name: np.round(beat[:, k], 1).tolist() for k, name in enumerate(LEADS)},
                    "lead_ok": dict(zip(LEADS, ok)), "measure": m, "beats_used": used}

        for gid, positions in by_group.items():
            g = average(positions)
            if g is not None:
                self._group_measure[gid] = g["measure"]
        for kind, positions in by_kind.items():
            g = average(positions, least=3 if kind == "fusion" else 5)
            if g is not None:
                out["groups"][kind] = g
        if not out["groups"]:
            out["reason"] = "The QRS could not be found in the average beat."
            return out
        paced = self.pacing["paced"]
        order = ("paced", "own") if paced and len(by_kind["paced"]) >= len(by_kind["own"]) else ("own", "paced")
        primary = next(k for k in order + ("fusion",) if k in out["groups"])
        main = out["groups"][primary]
        m, lead_ok_named = main["measure"], main["lead_ok"]
        own = out["groups"].get("own")
        found = (findings.signal_findings(lead_ok_named, self.channel_ok, STICKERS)
                 + findings.rhythm_findings(self._rhythm, own["measure"] if own else None, self.cfg, self.pacing))
        p = out["groups"].get("paced")
        found += findings.pacing_findings(self.pacing, self._rhythm, p["measure"] if p else None, out["pacing"])
        if primary == "paced":
            found += findings.shape_findings(m, lead_ok_named, paced=True, site=self.pacing.get("site"))
            if own and own["beats_used"] >= 5:
                found += findings.own_beat_findings(own["measure"], own["lead_ok"])
        else:
            found += findings.shape_findings(m, lead_ok_named)
        out.update(ok=True, primary=primary, beats_used=main["beats_used"], window_s=round(len(raw) / self.fs, 1),
                   leads=main["leads"], lead_ok=lead_ok_named, measure=m, findings=found)
        return out
