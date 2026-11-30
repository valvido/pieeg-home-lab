"""The 12 lead monitor: leads, the average beat, beat labels, breathing, the stress
score, the guided tests, and the hub's /stream/monitor."""

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from biosignal import Chunk
from ecg import EcgConfig, findings, morphology, state
from ecg.leads import LEADS, MATRIX, lead_ok, twelve_leads
from ecg.monitor import Monitor
from hub.main import create_app
from pieeg_io.paced import render
from pieeg_io.simulate import ECG_LEADS, ECG_WAVES, FS, ecg_channels, ecg_value

BREATH_HZ = 0.25


def waves(t, beats, scale):
    """Gaussian waves (offset s, height µV, width s) around every beat time."""
    v = np.zeros_like(t)
    for b in beats:
        near = np.abs(t - b) < 1.0
        for offset, height, width in scale:
            v[near] += height * np.exp(-0.5 * ((t[near] - b - offset) / width) ** 2)
    return v


# A beat from the ventricles: no P, a wide QRS pointing the other way, a T opposite to it
PVC = {"I": (-1.2, 900.0), "II": (-0.8, 700.0), "V1": (1.5, 1200.0), "V2": (1.3, 1200.0),
       "V3": (0.6, 1000.0), "V4": (-0.4, 900.0), "V5": (-0.9, 900.0), "V6": (-1.0, 800.0)}


def eight_channels(normal, early=(), ventricular=(), seconds=None, noise=6.0, seed=0, breathing=True,
                   paced=(), fusion=(), own=(), p_waves=(), site="lbb", spikes=False, af=False):
    """Raw board channels (samples, 8) like the simulator, with beats of three kinds at
    the given times: normal, early with the usual shape, and ventricular. With a pacemaker
    (pieeg_io.paced): paced and fusion beats, own beats without a P wave, and P waves on
    their own, at exactly the given times."""
    seconds = seconds or (max([*normal, *early, *ventricular, *paced, *fusion, *own, *p_waves]) + 1.0)
    t = np.arange(int(seconds * FS)) / FS
    lead = {}
    for name, f in ECG_LEADS.items():
        scale = [(o, f[k] * h, w) for k, (_, o, h, w) in enumerate(ECG_WAVES)]
        lead[name] = waves(t, list(normal) + list(early), scale)
        g, h = PVC[name]
        lead[name] += waves(t, ventricular, [(0.0, g * h, 0.035), (0.30, -np.sign(g) * 350.0, 0.07)])
        if breathing:   # the R wave swings a little with the breath
            lead[name] *= 1 + 0.08 * np.sin(2 * np.pi * BREATH_HZ * t)
    events = sorted([(x, "paced") for x in paced] + [(x, "fusion") for x in fusion]
                    + [(x, "own") for x in own] + [(x, "P") for x in p_waves])
    if events or af:
        extra = render(t, events, site=site, af=af, spikes=spikes)
        for name in lead:
            lead[name] += extra[name]
    i, ii = lead["I"], lead["II"]
    ch = np.c_[i, ii, *[lead[f"V{k}"] + (i + ii) / 3 for k in range(1, 7)]]
    rng = np.random.default_rng(seed)
    ch += 150 * np.sin(2 * np.pi * BREATH_HZ * t)[:, None] + 12 * np.sin(2 * np.pi * 50 * t)[:, None]
    ch += 30000 + rng.normal(0, noise, ch.shape)   # the electrode offset
    return ch


def rhythm(seconds, rr=0.9, swing=0.04, start=0.5):
    """Beat times with the heart rate following the breath."""
    out, t = [], start
    while t < seconds - 1:
        out.append(t)
        t += rr + swing * np.sin(2 * np.pi * BREATH_HZ * t)
    return np.array(out)


def run(monitor, x, step=10, report_every=0):
    """Feed x like the hub does, tick once per second. Returns the last summary and report."""
    n = np.arange(1, len(x) + 1)
    summary = report = None
    last = 0
    for i in range(0, len(x), step):
        monitor.feed(Chunk(x[i:i + step], n[i:i + step], FS))
        now = int(n[min(i + step, len(n)) - 1])
        if now - last >= FS:
            last = now
            summary = monitor.tick(now)
    report = monitor.report()
    return summary, report


# ---- leads ------------------------------------------------------------------

def test_the_twelve_leads_follow_from_the_eight_channels():
    for t in (0.92, 1.0, 1.15):
        leads = dict(zip(LEADS, twelve_leads(np.array([ecg_channels(t)]))[0]))
        for name in ("I", "II", "V1", "V4", "V6"):
            assert leads[name] == pytest.approx(ecg_value(t, name), abs=1e-6)
        i, ii = leads["I"], leads["II"]
        assert leads["III"] == pytest.approx(ii - i)
        assert leads["aVR"] + leads["aVL"] + leads["aVF"] == pytest.approx(0, abs=1e-6)   # Einthoven
    assert MATRIX.shape == (12, 8)
    ok = lead_ok([True, False, True, True, True, True, True, True])     # LL is loose
    assert not ok[1] and not ok[5] and ok[0] and not ok[6]              # II, aVF, and all V (they need LL)


# ---- the average beat --------------------------------------------------------

def test_the_average_beat_gives_the_simulated_intervals_and_shape():
    x = eight_channels(rhythm(30), breathing=False)
    leads = twelve_leads(morphology.zero_phase(x, FS))
    beat, noise, used = morphology.average_beat(leads, FS, rhythm(30)[1:-1] * FS)
    m = morphology.measure(beat, FS, 0.9, noise)
    iv, L = m["intervals"], m["leads"]
    assert used >= 25 and m["p_wave"]
    assert 160 <= iv["pr_ms"] <= 240              # P peak 200 ms before R
    assert 60 <= iv["qrs_ms"] <= 110
    assert 340 <= iv["qt_ms"] <= 440 and 340 <= iv["qtc_fridericia_ms"] <= 460
    assert 20 <= m["axis_deg"]["qrs"] <= 70        # lead II taller than I: a normal axis
    assert L["I"]["r_uv"] == pytest.approx(1000, rel=0.1)
    assert L["V1"]["s_uv"] < -L["V1"]["r_uv"] and L["V4"]["r_uv"] > -L["V4"]["s_uv"]
    assert all(abs(L[k]["st_uv"]) < 50 for k in LEADS)
    levels = {f["topic"]: f["level"] for f in findings.shape_findings(m, dict.fromkeys(LEADS, True))}
    assert levels["ST"] == levels["QRS"] == levels["Axis"] == levels["QT"] == "normal"


def test_swapped_arm_stickers_are_noticed():
    x = eight_channels(rhythm(30), breathing=False)
    swapped = x.copy()   # LA on REF and RA on channel 1: every channel is now against LA
    swapped[:, 0] = -x[:, 0]
    swapped[:, 1:] = x[:, 1:] - x[:, :1] + 30000
    leads = twelve_leads(morphology.zero_phase(swapped, FS))
    beat, noise, _ = morphology.average_beat(leads, FS, rhythm(30)[1:-1] * FS)
    m = morphology.measure(beat, FS, 0.9, noise)
    titles = [f["title"] for f in findings.shape_findings(m, dict.fromkeys(LEADS, True))]
    assert "Lead I is upside down" in titles


# ---- beats, rhythm, HRV --------------------------------------------------------

def test_the_monitor_labels_early_and_ventricular_beats():
    beats = rhythm(120)
    v_at, s_at = [40, 70, 95], [55, 85]
    normal = [b for k, b in enumerate(beats) if k not in v_at + s_at]
    ventricular = [beats[k - 1] + 0.55 * (beats[k] - beats[k - 1]) for k in v_at]   # early
    early = [beats[k - 1] + 0.65 * (beats[k] - beats[k - 1]) for k in s_at]
    x = eight_channels(normal, early=early, ventricular=ventricular, seconds=120)
    m = Monitor(EcgConfig(), FS)
    summary, report = run(m, x)
    kinds = {round(b.t, 1): b.kind for b in m.beats}
    for t in ventricular:
        assert kinds.get(round(t, 1)) == "V", (t, kinds.get(round(t, 1)))
    for t in early:
        assert kinds.get(round(t, 1)) == "S", (t, kinds.get(round(t, 1)))
    total = m.counts_total
    assert total["V"] == 3 and total["S"] == 2 and total["X"] == 0
    assert total["N"] >= len(normal) - 2
    assert summary["signal"] == "ok" and summary["hr_minute"] == pytest.approx(60 / 0.9, abs=3)
    # HRV only from N to N: the extra beats do not blow it up
    assert summary["hrv"]["rmssd_ms"] < 80
    assert report["ok"]
    assert summary["rhythm"]["counts"]["V"] == 2          # at about 63 and 85 s: in the last minute
    assert any(f["topic"] == "Beats" and "wide" in f["title"] for f in report["findings"])


def test_the_monitor_reads_breathing_and_sinus_arrhythmia():
    x = eight_channels(rhythm(90, swing=0.06), seconds=90)
    m = Monitor(EcgConfig(), FS)
    summary, report = run(m, x)
    b = summary["breathing"]
    assert b["rate"] == pytest.approx(15, abs=1.5) and b["clarity"] > 0.3
    assert b["by_method"]["rsa"] == pytest.approx(15, abs=1.5)
    assert b["by_method"]["amplitude"] == pytest.approx(15, abs=1.5)
    assert b["rsa_bpm"] > 3 and len(b["wave"]) > 100
    assert summary["rhythm"]["follows_breath"]
    titles = [f["title"] for f in report["findings"]]
    assert "Sinus arrhythmia" in titles or "Sinus rhythm" in titles


def test_the_monitor_survives_lost_samples_and_a_loose_sticker():
    x = eight_channels(rhythm(40), seconds=40)
    x[:, 5] = 30000 + np.random.default_rng(1).normal(0, 1, len(x)) * 0.1   # V4 flat: nothing connected
    m = Monitor(EcgConfig(), FS)
    n = np.arange(1, len(x) + 1)
    keep = (n < 15 * FS) | (n > 17 * FS)                                  # 2 s lost
    x, n = x[keep], n[keep]
    for i in range(0, len(x), 10):
        m.feed(Chunk(x[i:i + 10], n[i:i + 10], FS))
        if i % FS < 10:
            s = m.tick(int(n[min(i + 9, len(n) - 1)]))
    assert s["channels_ok"][5] is False and sum(s["channels_ok"]) == 7
    assert any(b.run_start for b in list(m.beats)[1:])
    assert s["rhythm"]["pauses"] == 0                  # the gap is not a pause
    r = m.report()
    assert r["ok"] and r["lead_ok"]["V4"] is False and r["lead_ok"]["V5"] is True
    assert any(f["topic"] == "Signal" for f in r["findings"])


# ---- the stress score -----------------------------------------------------------

BASE = {"hr": 62.0, "rmssd_ms": 45.0, "ln_rmssd": float(np.log(45.0)), "ln_rmssd_sd": 0.15,
        "hr_sd": 2.5, "breathing": 14.0}


def test_the_stress_score_compares_with_the_baseline():
    assert not state.score({"hr": 60, "rmssd_ms": 40, "n_normal": 60}, None, 14, 0)["available"]
    same = state.score({"hr": 62, "rmssd_ms": 45, "n_normal": 60}, BASE, 14, 0)
    assert same["level"] == "baseline" and same["reliable"]
    tense = state.score({"hr": 72, "rmssd_ms": 25, "n_normal": 70}, BASE, 14, 0)
    assert tense["level"] == "high" and tense["score"] > 2 and tense["hr_delta"] == 10
    calm = state.score({"hr": 58, "rmssd_ms": 70, "n_normal": 55}, BASE, 6, 0)
    assert calm["level"] == "calmer" and any("Slow breathing" in n for n in calm["notes"])
    noisy = state.score({"hr": 62, "rmssd_ms": 45, "n_normal": 60}, BASE, 14, 0.2)
    assert not noisy["reliable"]


# ---- guided tests -----------------------------------------------------------------

def test_a_resting_check_becomes_the_baseline():
    x = eight_channels(rhythm(200), seconds=200)
    m = Monitor(EcgConfig(), FS)
    n = np.arange(1, len(x) + 1)
    started = False
    for i in range(0, len(x), 25):
        m.feed(Chunk(x[i:i + 25], n[i:i + 25], FS))
        if i % FS < 25:
            m.tick(int(n[min(i + 24, len(n) - 1)]))
            if not started and m.now > 5:
                assert m.start("resting", posture="lying")["phase"] == "settle"
                started = True
    result = m.results["resting"]
    assert result["ok"] and result["posture"] == "lying"
    assert result["hr"] == pytest.approx(60 / 0.9, abs=3) and result["rmssd_ms"] > 10
    assert m.baseline["source"] == "resting check" and m.protocol is None
    assert m.finished == [result]
    with pytest.raises(ValueError):
        m.start("marathon")


class FakeMonitor:
    """Beats at a heart rate that follows a function of time."""

    def __init__(self, rate, seconds):
        t, self.t = 0.0, []
        while t < seconds:
            self.t.append(t)
            t += 60.0 / rate(t)
        self.t = np.array(self.t)
        self.rr = np.diff(self.t)
        self.end = self.t[1:]

    def hr(self, t0, t1):
        sel = (self.end > t0) & (self.end <= t1)
        return 60 / self.rr[sel].mean() if sel.sum() >= 2 else None

    def stats(self, t0, t1):
        sel = (self.end > t0) & (self.end <= t1)
        rr = self.rr[sel]
        return {"hr": 60 / rr.mean(), "rmssd_ms": float(np.sqrt(np.mean(np.diff(rr * 1000) ** 2))) + 20,
                "sdnn_ms": 30.0, "n": int(sel.sum()), "share_normal": 1.0, "covered_s": t1 - t0}

    def rr_after(self, t):
        return self.rr[self.end > t].tolist()

    def breathing(self, t0, t1):
        return 14.0


def test_standing_up_and_recovering_from_exercise():
    from ecg.protocols import Orthostatic, Recovery

    def standing(t):   # 60 lying; on standing up a jump to 95 that settles at 78
        return 60.0 if t < 150 else 78 + 17 * np.exp(-(t - 150) / 20)
    o = Orthostatic(0.0)
    assert o.state(149)["phase"] == "get-ready" and o.state(152)["phase"] == "stand"
    r = o.result(FakeMonitor(standing, 340))
    assert r["ok"] and r["lying_hr"] == pytest.approx(60, abs=1)
    assert r["rise_bpm"] == pytest.approx(34, abs=4) and r["sustained_rise_bpm"] == pytest.approx(18, abs=3)
    assert r["ratio_30_15"] > 1.04

    def after_run(t):  # 160 until t = 100, then down by 30 in the first minute
        return 160.0 if t < 100 else 120 + 40 * np.exp(-(t - 100) / 50)
    rec = Recovery(100.0)
    res = rec.result(FakeMonitor(after_run, 240))
    assert res["ok"] and res["peak_hr"] == pytest.approx(160, abs=1)
    assert res["hrr_60_bpm"] == pytest.approx(28, abs=3)
    assert "usual, faster recovery" in res["notes"][-1]


# ---- the hub ------------------------------------------------------------------------

def test_hub_streams_the_monitor_and_runs_a_test(sim_ecg, tmp_path):
    with TestClient(create_app("127.0.0.1", sim_ecg, recordings=tmp_path)) as client:
        with client.websocket_connect("/stream/monitor") as ws:
            messages = [json.loads(ws.receive_text()) for _ in range(60)]
            started = client.post("/monitor/tests", json={"kind": "resting", "posture": "sitting"})
            assert started.status_code == 200 and started.json()["kind"] == "resting"
            assert client.post("/monitor/tests", json={"kind": "recovery"}).status_code == 409
            assert client.post("/monitor/tests", json={"kind": "nap"}).status_code == 422
            while True:
                m = json.loads(ws.receive_text())
                if "summary" in m:
                    break
            assert m["summary"]["protocol"]["kind"] == "resting"
            assert client.delete("/monitor/tests").json() == {"cancelled": True}
        assert client.get("/monitor/history").json() == []
    assert all(m["type"] == "monitor" for m in messages)
    leads = {k: np.concatenate([m["leads"][k] for m in messages]) for k in LEADS}
    assert len(leads["II"]) == len(np.concatenate([m["n"] for m in messages]))
    assert np.allclose(leads["III"], leads["II"] - leads["I"], atol=0.2)
    assert "report" in messages[0]                       # a newcomer gets the 12 lead report at once
    assert any("summary" in m for m in messages)
