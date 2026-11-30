"""The live 12 lead monitor: everything that can be read from the eight channels while
the stream runs. The Monitor tab of the dashboard shows it.

    monitor = Monitor(cfg, fs)
    monitor.feed(chunk)        # every batch of samples, all 8 channels
    monitor.tick(now_n)        # once per second: rate, rhythm, HRV, breathing, stress score
    monitor.report()           # every few seconds: the average beat in 12 leads and the findings

Beats are found in all leads together: the spatial magnitude of the eight independent
leads (I, II, V1 to V6) runs through the same detector as the single channel ECG
(beats.py). A sticker that comes loose is left out of the magnitude.

Every beat is then labelled by comparing its QRS in all leads with the usual one:

    N  normal: the usual shape, on time
    S  early, the usual shape: the pattern of a premature atrial beat
    V  a different shape and wide or early: the pattern of a premature ventricular beat
    X  a different shape, neither early nor wide: most often noise or movement
    U  not classified (its signal was lost in a gap)

Only distances between two N beats count for HRV, as in a Holter report.
"""

import re
from collections import Counter, deque
from dataclasses import dataclass

import numpy as np

from biosignal import Bandpass, Chain, Chunk, Notch
from ecg import findings, morphology, respiration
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
QRS_WIN = (-0.08, 0.12)         # s around the R peak compared between beats
BASE_WIN = (-0.12, -0.08)       # s, the level before the QRS
EARLY = 0.80                    # a beat earlier than this share of the usual distance is early
SHAPE_CORR = 0.90
TEMPLATE_BEATS = 20
INDEP = morphology.INDEPENDENT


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


class Monitor:
    def __init__(self, cfg: EcgConfig | None = None, fs: float = 250.0, baseline: dict | None = None):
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
        self._templates: deque = deque(maxlen=TEMPLATE_BEATS)
        self._widths: deque = deque(maxlen=TEMPLATE_BEATS)
        self._amps: deque = deque(maxlen=TEMPLATE_BEATS)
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

        out["rhythm"] = self._rhythm = self._rhythm_now(now, out)
        out["breathing"] = self._breathing_now(now)
        out["rhythm"]["follows_breath"] = self._follows_breath(out["breathing"])
        out["hrv"] = self._hrv_now(now, td)

        recent = [b for b in self.beats if b.t > now - WINDOW_S and b.kind not in (None, "U")]
        odd = sum(b.kind != "N" for b in recent) / len(recent) if recent else 0.0
        now_stats = {"hr": out["hr_minute"], "rmssd_ms": td["rmssd_ms"] if td else None,
                     "n_normal": td["n"] if td else 0}
        if self.baseline is None and self.protocol is None:
            self._try_provisional_baseline(now)
        out["state"] = stress.score(now_stats, self.baseline, out["breathing"]["rate"], odd)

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
        a0 = round(BASE_WIN[0] * self.fs)
        b1 = round(QRS_WIN[1] * self.fs)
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
            seg = self._clean[i + a0:i + b1] @ MATRIX.T
            y = seg - seg[:base_len].mean(axis=0)
            qrs = y[qrs_from:][:, list(INDEP)]          # (samples, 8 independent leads)
            centre = -round(QRS_WIN[0] * self.fs)
            mag = np.sqrt(np.sum(qrs[:, use] ** 2, axis=1))
            near = slice(max(0, centre - round(0.03 * self.fs)), centre + round(0.03 * self.fs) + 1)
            beat.amp = float(mag[near].max())
            area = y[qrs_from + centre - round(0.05 * self.fs):qrs_from + centre + round(0.07 * self.fs)].sum(axis=0)
            beat.axis = float(np.degrees(np.arctan2(area[5], area[0])))
            beat.width_ms = self._width(qrs[:, use], centre)

            rr = None if prev is None or beat.run_start else beat.t - prev.t
            usual = float(np.median(self._nn_rr)) if len(self._nn_rr) >= 3 else None
            early = rr is not None and usual is not None and rr < EARLY * usual
            if len(self._templates) >= 5:
                template = np.median(np.array(self._templates), axis=0)
                beat.corr = self._similarity(qrs[:, use], template[:, use])
                t_width = float(np.median(self._widths)) if self._widths else beat.width_ms
                t_amp = float(np.median(self._amps))
                wide = beat.width_ms is not None and t_width is not None and (
                    beat.width_ms >= max(120.0, t_width + 40.0))
                same = beat.corr >= SHAPE_CORR and not (
                    beat.width_ms is not None and t_width is not None and beat.width_ms > t_width + 30.0)
                if not 0.25 * t_amp < beat.amp < 4.0 * t_amp:
                    kind = "X"
                elif same:
                    kind = "S" if early else "N"
                elif wide or (early and beat.corr < 0.8):
                    kind = "V"
                else:
                    kind = "X"
            else:
                kind = "N"                              # learning the usual shape
            beat.kind = kind
            self.counts_total[kind] += 1
            if kind == "N":
                self._templates.append(qrs)
                self._amps.append(beat.amp)
                if beat.width_ms is not None:
                    self._widths.append(beat.width_ms)
                if rr is not None and prev is not None and prev.kind == "N":
                    self._nn_rr.append(rr)
            prev = beat

    def _width(self, qrs, centre):
        v = np.sqrt(np.sum(np.diff(qrs, axis=0) ** 2, axis=1))
        lo, hi = max(0, centre - round(0.04 * self.fs)), centre + round(0.04 * self.fs)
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
        s = self.stats(t0, t1)
        if s is None or s["rmssd_ms"] is None or s["share_normal"] < 0.8 or s["covered_s"] < 0.85 * (t1 - t0):
            return None
        parts = [self.stats(a, a + 30) for a in np.arange(t0, t1 - 29, 30)]
        parts = [p for p in parts if p and p["rmssd_ms"]]
        ln_sd = float(np.std([np.log(p["rmssd_ms"]) for p in parts], ddof=1)) if len(parts) >= 3 else None
        hr_sd = float(np.std([p["hr"] for p in parts], ddof=1)) if len(parts) >= 3 else None
        breathing = self.breathing(t0, t1)
        return {"hr": round(s["hr"], 1), "rmssd_ms": round(s["rmssd_ms"], 1), "sdnn_ms": round(s["sdnn_ms"], 1),
                "ln_rmssd": round(float(np.log(s["rmssd_ms"])), 3),
                "ln_rmssd_sd": round(max(ln_sd or 0.0, stress.MIN_LN_SD), 3),
                "hr_sd": round(max(hr_sd or 0.0, stress.MIN_HR_SD), 2),
                "breathing": None if breathing is None else round(breathing, 1),
                "beats": s["n"], "share_normal": round(s["share_normal"], 2)}

    # ---- the parts of tick() -------------------------------------------------------

    def _rhythm_now(self, now, out):
        end, rr, normal, plausible, joined = self._series
        recent = [b for b in self.beats if b.t > now - WINDOW_S and b.kind is not None]
        counts = Counter(b.kind for b in recent if b.kind != "U")
        sequence = "".join(b.kind for b in recent if b.kind in "NSVX")
        pattern = ("run" if "VVV" in sequence else "couplet" if "VV" in sequence
                   else "bigeminy" if "VNVNVN" in sequence or "NVNVNV" in sequence else None)
        minute = end > now - WINDOW_S
        steps = rr[minute & plausible]
        irregularity = None
        if len(steps) >= 10:
            irregularity = round(float(np.sqrt(np.mean(np.diff(steps) ** 2)) / steps.mean()), 3)
        long_rr = rr[minute & joined]
        pauses = int(np.sum(long_rr >= self.cfg.pause_s))
        return {"hr": out["hr_minute"] or out["hr"], "counts": {k: int(counts.get(k, 0)) for k in "NSVX"},
                "counts_total": {k: int(self.counts_total.get(k, 0)) for k in "NSVXU"},
                "pattern": pattern, "irregularity": irregularity, "pauses": pauses,
                "longest_rr_s": round(float(long_rr.max()), 2) if len(long_rr) else None,
                "window_s": out["window_s"]}

    def _breathing_now(self, now):
        b = [x for x in self.beats if x.t > now - respiration.WINDOW_S and x.kind not in (None, "U")]
        out = {"rate": None, "clarity": None, "by_method": {}, "wave": [], "wave_hz": respiration.GRID_HZ,
               "source": None, "rsa_bpm": None, "resonance": None, "peak_per_min": None}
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

    def _hrv_now(self, now, td):
        end, rr, normal, _, _ = self._series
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
        b = self.baseline_from(now - BASELINE_S, now)
        if b and self._rhythm.get("counts", {}).get("V", 0) < 3:
            self.baseline = {**b, "source": "provisional"}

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
        if p.kind == "resting" and result.get("ok"):
            self.baseline = {k: result[k] for k in ("hr", "rmssd_ms", "sdnn_ms", "ln_rmssd", "ln_rmssd_sd",
                                                     "hr_sd", "breathing", "beats", "share_normal")}
            self.baseline["source"] = "resting check"
            self.baseline["posture"] = result.get("posture")
        self.protocol = None

    # ---- every few seconds: the shape --------------------------------------------

    def report(self) -> dict:
        """The average beat of the last MORPH_S in 12 leads, its measurements, and the findings."""
        out = {"ok": False, "reason": None, "fs": self.fs, "t0_ms": morphology.SPAN[0] * 1000}
        need = int(8 * self.fs)
        if len(self._raw) < need:
            out["reason"] = "Collecting signal: the average beat needs about 10 seconds."
            return out
        raw = self._raw[-int(MORPH_S * self.fs):]
        n0 = int(self._n[-len(raw)])
        r = [b.n - n0 for b in self.beats if b.kind == "N" and n0 <= b.n < n0 + len(raw)]
        if len(r) < 5:
            out["reason"] = "Not enough regular beats yet for an average beat."
            return out
        x = morphology.zero_phase(raw, self.fs, (0.5, self.cfg.bandpass[1]), self.cfg.notch, self.cfg.notch_q)
        avg = morphology.average_beat(twelve_leads(x), self.fs, np.array(r))
        if avg is None:
            out["reason"] = "Not enough regular beats yet for an average beat."
            return out
        beat, noise, used = avg
        end, rr, normal, _, _ = self._series if hasattr(self, "_series") else self._intervals()
        sel = normal & (end > self.now - MORPH_S)
        rr_s = float(np.median(rr[sel])) if sel.sum() >= 3 else float(np.median(np.diff(r)) / self.fs)
        centre = -round(morphology.SPAN[0] * self.fs)
        qrs = beat[centre - round(0.06 * self.fs):centre + round(0.08 * self.fs)]
        size = np.ptp(qrs, axis=0)
        from_channels = lead_ok(self.channel_ok)
        ok = [bool(from_channels[k] and noise[k] < max(40.0, 0.15 * size[k])) for k in range(12)]
        m = morphology.measure(beat, self.fs, rr_s, noise, ok)
        if m is None:
            out["reason"] = "The QRS could not be found in the average beat."
            return out
        lead_ok_named = dict(zip(LEADS, ok))
        found = (findings.signal_findings(lead_ok_named, self.channel_ok, STICKERS)
                 + findings.rhythm_findings(self._rhythm, m, self.cfg)
                 + findings.shape_findings(m, lead_ok_named))
        out.update(ok=True, beats_used=used, window_s=round(len(raw) / self.fs, 1),
                   leads={name: np.round(beat[:, k], 1).tolist() for k, name in enumerate(LEADS)},
                   lead_ok=lead_ok_named, measure=m, findings=found)
        return out
