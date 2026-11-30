"""A heart with a pacemaker, for the simulator (pieeg-simulate --signal ecg-paced) and the tests.

Everything the ECG pages read for a paced heart is built and tested against this first.
What can be set:

    av            how the atria and the ventricles relate
                  independent  the atria beat on their own, the device paces the ventricles at
                               its lower rate (VVI, as after a complete AV block)
                  tracked      the device follows every P wave and paces the ventricles after
                               a fixed AV delay (VDD or DDD)
                  af           atrial fibrillation: no P waves, an irregular baseline, own beats
                               at irregular distances, the device steps in at its lower rate
                  block        the control case: complete AV block WITHOUT a pacemaker, a slow
                               escape rhythm of about 35 per minute, the P waves drift through it
    lower_rate    per minute, 60 by default
    rate_response the paced rate rises for two minutes in every ten, as with activity
    atrial_rate   per minute, with a little breathing variation
    site          where the lead paces, which sets the shape of the QRS:
                  lbb  left bundle branch area: about 120 ms, a small extra bump at the end in V1
                  his  His bundle: nearly the person's own QRS
                  rv   tip of the right ventricle: wide, the axis pointing up, T opposite
    own_share     the share of beats that are the person's own (the device holds back)
    fusion_share  the share of beats where the own beat and the paced one meet: a shape between
    spikes        the pacing pulse as a one-sample jump just before the paced QRS
    stress_at     from this time (s) on the sinus node is "stressed": 15 per minute faster
                  and much less variable. The ventricles don't follow it (with av independent)

The waves are Gaussians, as in simulate.py: (time from the beat in s, height in µV, width in s)
per lead. Each event is (time of the R peak or of the P wave, kind), kind one of "P", "own",
"paced", "fusion".
"""

import math
import random

import numpy as np

LEADS = ("I", "II", "V1", "V2", "V3", "V4", "V5", "V6")
AV_MODES = ("independent", "tracked", "af", "block")
SITES = ("lbb", "his", "rv")
SPIKE_BEFORE_S = 0.04      # the pulse comes this long before the R peak of the paced beat
OWN_PR_S = 0.13            # P to R of a beat conducted by the person's own AV node
ACTIVE = (120.0, 240.0)    # s within every ACTIVITY_PERIOD_S with raised rate (rate_response)
ACTIVITY_PERIOD_S = 600.0
RATE_RISE = 35.0           # per minute at the peak of the activity
ESCAPE_RATE = 35.0         # per minute, the escape rhythm of the block case


def _sinus():
    from pieeg_io import simulate as sim
    return sim.ECG_WAVES, sim.ECG_LEADS


def _own_waves(lead, width_scale=1.0, qs_scale=1.0):
    """The person's own QRS and T in one lead, without the P wave."""
    waves, leads = _sinus()
    f = leads[lead]
    out = []
    for k, (name, offset, height, width) in enumerate(waves):
        if name == "P":
            continue
        h = f[k] * height * (qs_scale if name in "QS" else 1.0)
        out.append((offset, h, width * (width_scale if name in "QRS" else 1.0)))
    return out


def _p_wave(lead):
    waves, leads = _sinus()
    _, _, height, width = waves[0]
    return [(0.0, leads[lead][0] * height, width)]


# Paced QRS and T per site and lead
_RV = {"I": 650, "II": -850, "V1": -1100, "V2": -1400, "V3": -1200, "V4": -900, "V5": -600, "V6": -350}
_LBB = {  # (main R or S, terminal r' in V1/V2 or a late S, T)
    "I": (800, 0, 150), "II": (700, 0, 150), "V1": (-500, 350, -100), "V2": (-800, 150, 200),
    "V3": (400, -500, 250), "V4": (1000, -150, 250), "V5": (1100, -200, 200), "V6": (900, -150, 150),
}


def _paced_waves(site, lead):
    if site == "rv":
        a = _RV[lead]
        return [(0.0, a, 0.024), (0.034, 0.6 * a, 0.022), (0.30, -0.3 * a, 0.07)]
    if site == "lbb":
        main, late, t = _LBB[lead]
        return [(0.0, main, 0.018), (0.045 if lead in ("V1", "V2") else 0.035, late, 0.013), (0.28, t, 0.06)]
    if site == "his":
        return _own_waves(lead, width_scale=1.3, qs_scale=0.7)
    raise ValueError(f"site must be one of {SITES}, got {site!r}")


SPIKE_UV = {"I": 1200.0, "II": 1800.0, "V1": 900.0, "V2": 900.0, "V3": 800.0, "V4": 700.0, "V5": 600.0, "V6": 500.0}


def shapes(site="lbb"):
    """Per kind, per lead: the Gaussian waves of that kind of event."""
    out = {"P": {}, "own": {}, "paced": {}, "fusion": {}}
    for lead in LEADS:
        out["P"][lead] = _p_wave(lead)
        out["own"][lead] = _own_waves(lead)
        out["paced"][lead] = _paced_waves(site, lead)
        out["fusion"][lead] = ([(o, 0.5 * h, w) for o, h, w in out["own"][lead]]
                               + [(o, 0.5 * h, w) for o, h, w in out["paced"][lead]])
    return out


def af_waves(t):
    """The fibrillation waves of the atria per lead, µV: small, fast and never quite regular."""
    phase = 2 * np.pi * 6.0 * t + 3.0 * np.sin(2 * np.pi * 0.11 * t) + 2.0 * np.sin(2 * np.pi * 0.37 * t)
    base = 35.0 * np.sin(phase) * (0.7 + 0.3 * np.sin(2 * np.pi * 0.07 * t))
    gain = {"I": 0.3, "II": 0.6, "V1": 1.0, "V2": 0.7, "V3": 0.4, "V4": 0.3, "V5": 0.2, "V6": 0.2}
    return {lead: g * base for lead, g in gain.items()}


def render(t, events, site="lbb", af=False, spikes=False):
    """The clean ECG of the events at times t (s): {lead: array in µV}."""
    t = np.asarray(t, dtype=float)
    shape = shapes(site)
    out = {lead: np.zeros_like(t) for lead in LEADS}
    if not len(t):
        return out
    times = np.array([e[0] for e in events]) if events else np.empty(0)
    lo, hi = np.searchsorted(times, t[0] - 1.0), np.searchsorted(times, t[-1] + 1.0)
    for at, kind in events[lo:hi]:
        a, b = np.searchsorted(t, at - 0.6), np.searchsorted(t, at + 0.9)
        if a >= b:
            continue
        dt = t[a:b] - at
        for lead in LEADS:
            v = out[lead][a:b]
            for offset, height, width in shape[kind][lead]:
                v += height * np.exp(-0.5 * ((dt - offset) / width) ** 2)
        if spikes and kind in ("paced", "fusion") and len(t) > 1:
            fs = 1.0 / (t[1] - t[0])
            k = int(round((at - SPIKE_BEFORE_S - t[0]) * fs))
            if 0 <= k < len(t):
                for lead in LEADS:
                    out[lead][k] += SPIKE_UV[lead]
    if af:
        for lead, v in af_waves(t).items():
            out[lead] += v
    return out


def channels(leads):
    """The 8 board channels (samples, 8) from the leads: each electrode against RA."""
    i, ii = leads["I"], leads["II"]
    return np.c_[i, ii, *[leads[f"V{k}"] + (i + ii) / 3 for k in range(1, 7)]]


class PacedHeart:
    """Makes the events as time goes on. The truth of what it made is in .truth()."""

    def __init__(self, av="independent", lower_rate=60.0, atrial_rate=75.0, site="lbb",
                 rate_response=False, own_share=0.0, fusion_share=0.0, av_delay=0.16, spikes=False, seed=1,
                 stress_at=None):
        if av not in AV_MODES:
            raise ValueError(f"av must be one of {AV_MODES}, got {av!r}")
        if site not in SITES:
            raise ValueError(f"site must be one of {SITES}, got {site!r}")
        if not 30 <= lower_rate <= 120:
            raise ValueError("lower_rate must be 30 to 120 per minute")
        self.av, self.lower_rate, self.atrial_rate, self.site = av, float(lower_rate), float(atrial_rate), site
        self.rate_response, self.own_share, self.fusion_share = rate_response, own_share, fusion_share
        self.av_delay, self.spikes, self.stress_at = av_delay, spikes, stress_at
        self.rng = random.Random(seed)
        self.events: list = []
        self._until = 0.0
        self._next_p = 0.6
        self._last_v = 0.3
        self._pending_p: list = []

    def truth(self) -> dict:
        return {"av": self.av, "lower_rate": self.lower_rate, "site": self.site, "atrial_rate": self.atrial_rate,
                "av_delay_ms": self.av_delay * 1000 if self.av == "tracked" else None,
                "rate_response": self.rate_response, "paced": self.av != "block"}

    def interval(self, t: float) -> float:
        """The device's pacing interval at time t (s)."""
        rate = self.lower_rate
        if self.rate_response:
            u = t % ACTIVITY_PERIOD_S
            if ACTIVE[0] <= u <= ACTIVE[1]:
                rate += RATE_RISE * math.sin(math.pi * (u - ACTIVE[0]) / (ACTIVE[1] - ACTIVE[0])) ** 2
        return 60.0 / rate

    def _p_after(self, p):
        """The sinus node: the rate follows the breath, and no two beats are quite alike."""
        if self.stress_at is not None and p >= self.stress_at:
            return p + 60.0 / (self.atrial_rate + 15) + 0.012 * math.sin(2 * math.pi * 0.23 * p) + self.rng.gauss(0, 0.005)
        return p + 60.0 / self.atrial_rate + 0.04 * math.sin(2 * math.pi * 0.23 * p) + self.rng.gauss(0, 0.008)

    def _ventricle(self, t_v):
        """A ventricular event that the device would pace at t_v: own, fusion or paced."""
        x = self.rng.random()
        if x < self.own_share:
            return "own"
        if x < self.own_share + self.fusion_share:
            return "fusion"
        return "paced"

    def extend(self, until: float):
        """Make the events up to `until` s."""
        while self._until < until:
            self._until += 60.0
            self._make(self._until)
        self.events.sort()

    def _make(self, until):
        ev = self.events
        if self.av in ("independent", "block", "tracked"):
            while self._next_p < until + 2:
                self._pending_p.append(self._next_p)
                if self.av != "tracked":
                    ev.append((self._next_p, "P"))
                self._next_p = self._p_after(self._next_p)
        if self.av == "independent":
            while self._last_v < until:
                gap = self.interval(self._last_v)
                kind = self._ventricle(self._last_v + gap)
                t_v = self._last_v + (0.86 * gap * (1 + 0.02 * self.rng.uniform(-1, 1)) if kind == "own" else gap)
                ev.append((t_v, kind))
                self._last_v = t_v
        elif self.av == "block":
            while self._last_v < until:
                self._last_v += 60.0 / ESCAPE_RATE * (1 + 0.01 * self.rng.uniform(-1, 1))
                ev.append((self._last_v, "own"))
        elif self.av == "af":
            while self._last_v < until:
                own = 0.45 + self.rng.expovariate(1 / 0.6)
                gap = self.interval(self._last_v)
                if own < gap:
                    self._last_v += own
                    ev.append((self._last_v, "own"))
                else:
                    self._last_v += gap
                    kind = "fusion" if self.rng.random() < self.fusion_share else "paced"
                    ev.append((self._last_v, kind))
        elif self.av == "tracked":
            while self._pending_p and self._pending_p[0] < until:
                p = self._pending_p.pop(0)
                if p - self._last_v > self.interval(self._last_v):   # too slow: the device paces the atria too
                    p = self._last_v + self.interval(self._last_v) - self.av_delay
                    self._next_p = self._p_after(p)
                    self._pending_p = [x for x in self._pending_p if x > p + 0.3]
                ev.append((p, "P"))
                kind = self._ventricle(p + self.av_delay)
                t_v = p + (OWN_PR_S if kind == "own" else self.av_delay)
                ev.append((t_v, kind))
                self._last_v = t_v

    def leads(self, t):
        """The clean leads at times t (s), {lead: µV}."""
        t = np.asarray(t, dtype=float)
        if len(t):
            self.extend(float(t[-1]) + 2.0)
        return render(t, self.events, self.site, af=self.av == "af", spikes=self.spikes)


class PacedSignal:
    """A sample maker for the simulator: (n, rng) -> 8 channel values, like make_ecg_sample.
    The clean heart is made one second at a time, then hum, breathing and noise are added."""

    def __init__(self, fs: float = 250, **options):
        self.fs = fs
        self.heart = PacedHeart(**options)
        self._block = None
        self._from = None

    def __call__(self, n: int, rng: random.Random):
        from pieeg_io import simulate as sim
        size = int(self.fs)
        start = (n // size) * size
        if self._from != start:
            t = np.arange(start, start + size) / self.fs
            self._block = channels(self.heart.leads(t))
            self._from = start
        t = n / self.fs
        out = []
        for ch, beat in enumerate(self._block[n - start]):
            v = float(beat)
            v += sim.ECG_HUM[ch] * math.sin(2 * math.pi * 50.0 * t)
            v += 150.0 * math.sin(2 * math.pi * sim.ECG_BREATH_HZ * t + ch)
            v += rng.gauss(0, sim.ECG_NOISE[ch])
            out.append(v)
        return out
