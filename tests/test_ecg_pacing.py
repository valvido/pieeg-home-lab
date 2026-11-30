"""A paced heart: the simulator, detection (ecg/pacing.py), what every reading says with a
pacemaker, the profile the person enters, the recording report and the hub."""

import json
import random
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from biosignal import Chunk
from ecg import EcgConfig, analyze, findings, pacing
from ecg.monitor import Monitor
from ecg.protocols import Orthostatic, Recovery, Resting
from hub.main import create_app, lead_off_state
from pieeg_io.paced import PacedHeart, PacedSignal, channels, render
from pieeg_io.simulate import FS, FakeServer

from conftest import start_sim, stop_sim, talk
from test_ecg_monitor import FakeMonitor, eight_channels, rhythm, run

PACEMAKER = {"has_pacemaker": True, "lower_rate": 60.0, "mode": "VVI", "lead_position": "rv-tip"}


def simulated(seconds, noise=6.0, seed=0, **options):
    """The board channels of a PacedHeart, with breathing drift, hum and noise as in the simulator."""
    heart = PacedHeart(**options)
    t = np.arange(int(seconds * FS)) / FS
    ch = channels(heart.leads(t))
    rng = np.random.default_rng(seed)
    ch += 150 * np.sin(2 * np.pi * 0.25 * t)[:, None] + 12 * np.sin(2 * np.pi * 50 * t)[:, None]
    return ch + 30000 + rng.normal(0, noise, ch.shape), heart


def monitor_of(x, profile=None):
    m = Monitor(EcgConfig(), FS, profile=profile)
    summary, report = run(m, x, step=25)
    return m, summary, report


def levels(report, level):
    return [f["title"] for f in report["findings"] if f["level"] == level]


# ---- the simulator ---------------------------------------------------------------

def test_the_paced_simulator_makes_what_it_is_told():
    vvi = PacedHeart(av="independent", lower_rate=60)
    vvi.extend(60)
    paced = np.array([t for t, k in vvi.events if k == "paced"])
    assert np.allclose(np.diff(paced), 1.0)                         # exactly the lower rate
    p = np.array([t for t, k in vvi.events if k == "P"])
    assert 60 / np.diff(p).mean() == pytest.approx(75, abs=2)      # the atria on their own

    tracked = PacedHeart(av="tracked", av_delay=0.16)
    tracked.extend(60)
    ev = tracked.events
    for (t0, k0), (t1, k1) in zip(ev, ev[1:]):
        if k0 == "P" and k1 == "paced":
            assert t1 - t0 == pytest.approx(0.16)

    response = PacedHeart(rate_response=True)
    assert response.interval(60) == pytest.approx(1.0) and response.interval(180) < 0.7

    block = PacedHeart(av="block")
    block.extend(60)
    assert {k for _, k in block.events} == {"P", "own"} and block.truth()["paced"] is False

    make = PacedSignal(FS, av="af", spikes=True)
    sample = make(1000, random.Random(1))
    assert len(sample) == 8 and all(np.isfinite(sample))
    assert FakeServer("ecg-paced", {"site": "rv"}).make_sample(10, random.Random(1))
    with pytest.raises(ValueError):
        PacedHeart(site="apex")


# ---- detection -----------------------------------------------------------------

@pytest.mark.parametrize("site", ["lbb", "his", "rv"])
def test_single_chamber_pacing_is_detected_with_its_site(site):
    x, _ = simulated(180, av="independent", site=site)
    m, s, r = monitor_of(x)
    d = m.detection
    assert d["level"] == "likely" and d["kind"] == "VVI" and d["site"] == site
    assert d["lower_rate"] == pytest.approx(60, abs=0.5) and d["lower_rate_interval_ms"] == pytest.approx(1000, abs=5)
    assert d["av"] == "independent" and d["atrial_rate"] == pytest.approx(75, abs=4)
    assert s["pacing"]["paced"] and s["pacing"]["ask"]                  # no profile yet: ask the person
    assert s["rhythm"]["counts"]["P"] >= 55 and s["rhythm"]["counts"]["V"] == 0
    assert r["primary"] == "paced"


def test_a_device_that_follows_the_atria_is_detected_with_its_av_delay():
    x, _ = simulated(180, av="tracked", site="rv", spikes=True, av_delay=0.16)
    m, s, r = monitor_of(x)
    d = m.detection
    assert d["level"] == "likely" and d["kind"] == "tracking" and d["spikes"]
    assert d["av"] == "fixed" and 150 <= d["av_delay_ms"] <= 190      # P to the (late) R peak of a wide QRS
    assert d["site"] == "rv" and d["lower_rate"] is None
    titles = [f["title"] for f in r["findings"]]
    assert any(t.startswith("The ventricles follow the atria") for t in titles)
    assert any(t.startswith("AV delay") for t in titles)
    assert not any("PR interval" in t for t in titles)


def test_without_spikes_a_tracking_device_is_left_to_the_profile():
    """A wide QRS after every P wave looks the same as a bundle branch block: the profile decides."""
    x, _ = simulated(180, av="tracked", site="rv", av_delay=0.16)
    m, s, r = monitor_of(x)
    assert m.detection["level"] != "likely" and not s["pacing"]["paced"]
    m.set_profile({"has_pacemaker": True, "mode": "DDD"})
    s = m.tick(int(m.now * FS) + FS)
    assert s["pacing"]["paced"] and s["pacing"]["kind"] == "tracking" and s["pacing"]["av"] == "fixed"


def test_atrial_fibrillation_with_a_single_chamber_device():
    x, _ = simulated(180, av="af", site="rv")
    m, s, r = monitor_of(x)
    d = m.detection
    assert d["level"] == "likely" and d["kind"] == "af" and d["av"] == "af"
    assert d["lower_rate"] == pytest.approx(60, abs=1)
    counts = s["rhythm"]["counts"]
    assert counts["P"] > 10 and counts["N"] + counts["S"] > 10 and counts["V"] <= 1   # own beats are no PVCs
    assert "Atrial fibrillation with pacing at the lower rate" in levels(r, "check")
    assert "Irregular rhythm without clear P waves" not in levels(r, "check")       # said once, as pacing
    m.set_profile({**PACEMAKER, "reason": "af"})
    r = m.report()
    assert "Atrial fibrillation with pacing at the lower rate" in levels(r, "normal")   # the profile knows


def test_rate_response_is_seen():
    x, _ = simulated(300, av="independent", site="rv", rate_response=True)
    m, s, r = monitor_of(x)
    assert m.detection["level"] == "likely" and m.detection["rate_response"] is True
    assert "Rate response" in levels(r, "normal")


def test_the_normal_simulation_is_never_flagged():
    for seed, swing in ((0, 0.04), (3, 0.02)):
        x = eight_channels(rhythm(300, swing=swing), seconds=300, seed=seed)
        m, s, r = monitor_of(x)
        assert m.detection["level"] == "none", m.detection["evidence"]
        assert not s["pacing"]["paced"] and not s["pacing"]["ask"]
        assert s["rhythm"]["counts"]["P"] == 0 and s["rhythm"]["counts"]["F"] == 0
        assert not any(f["topic"] == "Pacing" for f in r["findings"])
        assert s["hrv"]["rmssd_ms"] > 10 and s["hrv"]["note"] is None


def test_complete_block_without_a_pacemaker_is_a_doctor_finding():
    x, _ = simulated(180, av="block")
    m, s, r = monitor_of(x, profile={"has_pacemaker": False})
    assert m.detection["level"] == "none" and m.detection["block_without_pacing"]
    assert m.detection["av"] == "independent" and m.detection["ventricular_rate"] == pytest.approx(35, abs=2)
    assert "Atria and ventricles beat independently" in levels(r, "check")
    assert not s["pacing"]["paced"]


# ---- every reading, read for pacing ------------------------------------------------------

def test_paced_beats_give_no_false_checks_and_hrv_and_stress_switch_off():
    """A slow sinus node: its P waves say little about the nervous system, so nothing stands in."""
    x, _ = simulated(200, av="independent", site="rv")
    m, s, r = monitor_of(x, profile={"has_pacemaker": True, "reason": "sinus-node"})
    checks = levels(r, "check")
    assert not checks, checks          # no wide QRS, Q wave, ST, long QT or PVC check from paced beats
    titles = [f["title"] for f in r["findings"]]
    assert "Paced QRS 159 ms" in titles or any(t.startswith("Paced QRS") for t in titles)
    assert "ST and T not judged on paced beats" in titles
    assert any(t.startswith("QTc") and "paced" in t for t in titles)
    assert any("at your lower rate" in t for t in titles)
    hrv = s["hrv"]
    assert hrv["rmssd_ms"] is None and hrv["spectrum"] is None and "Not meaningful" in hrv["note"]
    st = s["state"]
    assert not st["available"] and st["paced_off"] and st["level"] is None   # never "much more activated"
    b = s["breathing"]
    assert "rsa" not in b["by_method"] and b["resonance"] is None and b["paced_note"]
    assert m.baseline is None           # no provisional baseline from paced stretches
    assert not s["atrial"]["used"] and "slow sinus node" in s["atrial"]["why_not"]


# ---- a complete AV block: the sinus node, read from the P waves ---------------------------

AV_BLOCK = {"has_pacemaker": True, "reason": "av-block", "mode": "VVI"}


def truth_of(heart, t0, t1):
    from ecg.hrv import normal_intervals, time_domain
    p = np.array([t for t, k in heart.events if k == "P" and t0 < t <= t1])
    pp = np.diff(p)
    return time_domain(pp, normal_intervals(pp))


@pytest.mark.parametrize("site", ["lbb", "his", "rv"])
def test_with_an_av_block_hrv_and_stress_come_from_the_p_waves(site):
    x, heart = simulated(300, av="independent", site=site)
    m, s, r = monitor_of(x, profile=AV_BLOCK)
    a, truth = s["atrial"], truth_of(heart, 210, 300)
    assert a["used"] and a["found_share"] >= 0.5
    assert a["rate"] == pytest.approx(truth["mean_hr"], abs=1.0)
    hrv = s["hrv"]
    assert hrv["basis"] == "atria" and "P waves" in hrv["note"] and hrv["window_s"] == 90
    assert hrv["rmssd_ms"] == pytest.approx(truth["rmssd_ms"], rel=0.2)
    assert hrv["sdnn_ms"] == pytest.approx(truth["sdnn_ms"], rel=0.2)
    assert m.baseline["basis"] == "atria" and m.baseline["source"] == "provisional"
    st = s["state"]
    assert st["available"] and st["basis"] == "atria" and st["level"] == "baseline"   # a calm, unchanged heart
    assert not st.get("paced_off")
    b = s["breathing"]
    assert b["resonance"] is not None and "rsa" in b["by_method"] and "P waves" in b["paced_note"]
    assert s["hr"] == pytest.approx(60, abs=1)          # the ventricles stay at the device's rate


def test_a_stressed_sinus_node_raises_the_score_though_the_ventricles_dont_follow():
    x, _ = simulated(330, av="independent", site="rv", stress_at=220)
    m, s, r = monitor_of(x, profile=AV_BLOCK)
    st = s["state"]
    assert st["available"] and st["basis"] == "atria" and st["level"] == "high"
    assert st["hr_delta"] == pytest.approx(15, abs=3)
    assert s["hr"] == pytest.approx(60, abs=1)


def test_the_p_waves_stand_in_only_when_they_show_the_sinus_node():
    x, _ = simulated(150, av="af", site="rv")
    m, s, _ = monitor_of(x, profile={**AV_BLOCK, "reason": None})
    assert not s["atrial"]["used"] and "fibrillate" in s["atrial"]["why_not"]
    x, _ = simulated(150, av="tracked", site="rv", spikes=True)
    m, s, _ = monitor_of(x, profile={"has_pacemaker": True, "mode": "DDD"})
    assert not s["atrial"]["used"]                       # the ventricles follow the atria anyway


def test_the_atrial_rhythm_merges_looks_and_skips_hidden_p_waves():
    from ecg.atria import AtrialRhythm
    a = AtrialRhythm()
    p = np.arange(0.0, 60.0, 0.8)
    seen = np.delete(p, np.arange(3, len(p), 4))          # every fourth P wave hidden under a QRS
    a.add(seen[seen < 32], 0, 32)
    a.add(seen[seen > 28] + 0.002, 28, 60)                # an overlapping look: the same P waves again
    assert len(a.times) == len(seen)
    end, pp, normal = a.intervals()
    assert np.allclose(pp[normal], 0.8, atol=0.003) and not normal[pp > 1.2].any()
    assert a.hr(0, 60) == pytest.approx(75, abs=0.5)
    assert a.found_share(0, 60) == pytest.approx(0.75, abs=0.05)
    assert a.stats(0, 60)["share_normal"] == 1.0         # unseen is not irregular


def test_the_guided_tests_run_on_the_p_waves_with_an_av_block():
    from ecg import state
    from ecg.protocols import ATRIA_NOTE

    class FakeAtria(FakeMonitor):   # what AtrialRhythm gives: the readings of FakeMonitor, from P waves
        def baseline_from(self, t0, t1):
            b = state.baseline_from(self, t0, t1)
            return None if b is None else {**b, "basis": "atria"}

    class Blocked:
        pacing = {"paced": True, "kind": "VVI", "rate_response": False}
        atria_used = True

        def __init__(self, rate, seconds):
            self.atria = FakeAtria(rate, seconds)

    o = Orthostatic(0.0).result(Blocked(lambda t: 60.0 if t < 150 else 78 + 17 * np.exp(-(t - 150) / 20), 340))
    assert o["ok"] and o["basis"] == "atria" and o["notes"][0] == ATRIA_NOTE and "device" not in o
    assert o["rise_bpm"] == pytest.approx(34, abs=4) and o["ratio_30_15"] > 1.04
    rest = Resting(0.0).result(Blocked(lambda t: 70.0, 200))
    assert rest["ok"] and rest["basis"] == "atria" and rest["rmssd_ms"] is not None
    m = Monitor(EcgConfig(), FS)
    m.protocol, m.now = Resting(0.0), 200.0
    m.protocol.result = lambda _: dict(rest)
    m._run_protocol(200.0)
    assert m.baseline["basis"] == "atria" and m.baseline["source"] == "resting check"


def test_a_baseline_is_only_compared_with_the_same_kind_of_reading():
    from ecg import state
    base = {"hr": 62.0, "rmssd_ms": 45.0, "ln_rmssd": float(np.log(45.0)), "ln_rmssd_sd": 0.15, "hr_sd": 2.5,
            "breathing": 14.0, "basis": "beats"}
    out = state.score({"hr": 62, "rmssd_ms": 45, "n_normal": 60}, base, 14, 0, basis="atria")
    assert not out["available"] and "can't be compared" in out["notes"][0]
    rate_only = state.score({"hr": 77, "rmssd_ms": None, "n_normal": 0}, {**base, "basis": "atria"}, 14, 0, basis="atria")
    assert rate_only["available"] and rate_only["level"] == "high" and not rate_only["reliable"]


def test_own_and_fusion_beats_are_told_apart_and_never_called_pvcs():
    beats = np.arange(1.0, 179.0, 1.0)
    own_at, fusion_at = set(range(20, 178, 9)), set(range(25, 178, 13)) - set(range(20, 178, 9))
    paced = [t for k, t in enumerate(beats) if k not in own_at and k not in fusion_at]
    own = [beats[k] - 0.14 for k in sorted(own_at)]      # the person's own beat, before the device would pace
    fusion = [beats[k] for k in sorted(fusion_at)]
    x = eight_channels([], paced=paced, own=own, fusion=fusion, p_waves=np.arange(0.7, 179, 0.8),
                       site="rv", seconds=180)
    m, s, r = monitor_of(x, profile=PACEMAKER)
    total = m.counts_total
    settled = [b for b in m.beats if b.t > 10]      # the first seconds: the usual shape is being learned
    assert total["V"] == 0 and sum(b.kind == "X" for b in settled) <= 2
    late = [b for b in m.beats if b.t > 60]

    def kind_at(t):   # the detected R peak lies within 0.1 s of the event, on one lobe or the other
        near = min(late, key=lambda b: abs(b.t - t))
        return near.kind if abs(near.t - t) < 0.1 else None

    own_kinds = [kind_at(t) for t in own if t > 61]
    fusion_kinds = [kind_at(t) for t in fusion if t > 61]
    assert own_kinds.count("N") + own_kinds.count("S") >= len(own_kinds) - 1
    assert fusion_kinds.count("F") >= len(fusion_kinds) - 2
    assert s["rhythm"]["pattern"] is None
    assert s["pacing"]["own_beats"] >= 4 and s["pacing"]["fusion_beats"] >= 2


def test_a_pause_longer_than_the_lower_rate_allows_gets_its_own_note():
    beats = list(np.arange(1.0, 100.0, 1.0))
    beats = beats[:90] + [b + 0.4 for b in beats[90:]]      # 1.4 s once, at 60/min the device allows 1.0 s
    x = eight_channels([], paced=beats, site="lbb", seconds=101)
    m, s, r = monitor_of(x, profile={**PACEMAKER, "lead_position": "septum"})
    assert s["rhythm"]["over_lower_rate"] == 1 and s["rhythm"]["pauses"] == 0
    assert any("longer than your pacemaker allows" in t for t in levels(r, "note"))


def test_the_guided_tests_give_no_verdicts_that_are_the_devices_programming():
    fixed = {"paced": True, "kind": "VVI", "rate_response": False}

    class Paced(FakeMonitor):
        pacing = fixed

        def paced_share(self, t0, t1):
            return 0.97

        def stats(self, t0, t1):   # paced beats are not normal-to-normal
            return {**super().stats(t0, t1), "share_normal": 0.0, "rmssd_ms": None}

    o = Orthostatic(0.0).result(Paced(lambda t: 60.0, 340))
    assert o["ok"] and o["meaningful"] is False and o["ratio_30_15"] is None and o["lying_rmssd_ms"] is None
    assert not any("weak" in n for n in o["notes"]) and "not meaningful" in o["notes"][0]

    Paced.pacing = {**fixed, "rate_response": True}
    rec = Recovery(100.0).result(Paced(lambda t: 120.0 if t < 100 else 60.0 + 60 * np.exp(-(t - 100) / 80), 240))
    assert rec["ok"] and rec["device"] == "rate-response"
    assert not any("slow" in n.lower() for n in rec["notes"]) and "rate response" in rec["notes"][0]

    Paced.pacing = {**fixed, "kind": "tracking"}
    o = Orthostatic(0.0).result(Paced(lambda t: 60.0 if t < 150 else 80.0, 340))
    assert o["meaningful"] and o["device"] == "tracking" and o["rise_bpm"] > 15

    rest = Resting(0.0).result(Paced(lambda t: 60.0, 200))
    assert rest["ok"] and rest["paced"] and rest["rmssd_ms"] is None and rest["paced_share"] == 0.97
    m = Monitor(EcgConfig(), FS)
    m.protocol, m.now = Resting(0.0), 200.0
    m.protocol.result = lambda _: dict(rest)
    m._run_protocol(200.0)
    assert m.baseline is None           # a paced resting check is not a stress baseline


# ---- the profile -------------------------------------------------------------------

def test_what_the_person_enters_wins_over_detection():
    x, _ = simulated(180, av="independent", site="lbb")
    m, s, r = monitor_of(x, profile={"has_pacemaker": False})
    ctx = s["pacing"]
    assert m.detection["level"] == "likely" and not ctx["paced"] and not ctx["ask"]
    assert ctx["no_pacemaker_but_evidence"] and any("no pacemaker" in n for n in ctx["notes"])
    assert "This ECG looks paced" in levels(r, "note")          # a note, not a pop-up
    assert s["rhythm"]["counts"]["P"] == 0                       # read as the person said

    m.set_profile({"has_pacemaker": True, "lower_rate": 70.0, "lead_position": "rv-tip"})
    ctx = m.pacing
    assert ctx["paced"] and ctx["source"] == "profile" and ctx["lower_rate"] == 70.0 and ctx["site"] == "rv"
    assert any("Changed?" in n for n in ctx["notes"])
    assert any("left bundle" in n for n in ctx["notes"])         # the shape says otherwise
    assert m.report()["findings"]


def test_the_profile_is_checked():
    good = pacing.clean_profile({"has_pacemaker": True, "lower_rate": "60", "mode": "DDDR", "model": " x" * 100})
    assert good["lower_rate"] == 60.0 and len(good["model"]) == 80
    for bad in ({}, {"has_pacemaker": "yes"}, {"has_pacemaker": True, "lower_rate": 10},
                {"has_pacemaker": True, "mode": "XYZ"}, {"has_pacemaker": True, "color": "red"}):
        with pytest.raises(ValueError):
            pacing.clean_profile(bad)
    ctx = pacing.context({"level": "likely", "lower_rate": 60.0}, None)
    assert ctx["ask"] and ctx["paced"] and ctx["source"] == "detected"
    assert not pacing.context({"level": "possible"}, None)["paced"]
    assert pacing.context({"level": "none"}, {"has_pacemaker": True, "mode": "VDD"})["kind"] == "tracking"


# ---- the recording report --------------------------------------------------------------

def test_a_paced_recording_is_reported_with_the_lower_rate():
    beats = list(np.arange(1.0, 600.0, 1.0))
    beats = beats[:300] + [b + 0.35 for b in beats[300:]]      # one distance of 1.35 s
    t = np.arange(601 * FS) / FS
    lead = render(t, [(b, "paced") for b in beats], site="lbb")["II"]
    raw = (lead + 30000 + np.random.default_rng(1).normal(0, 6, len(t))).astype("<f4")
    plain = analyze(raw, FS, EcgConfig())
    report = analyze(raw, FS, EcgConfig(), pacemaker={"has_pacemaker": True, "lower_rate": 60.0})
    json.dumps(report, allow_nan=False)
    assert plain["hrv"]["rmssd_ms"] < 5 and plain["pacing"] is None   # what it would say without the profile
    p = report["pacing"]
    assert p["lower_rate"] == 60.0 and p["lower_rate_from"] == "profile" and p["paced_pct"] > 95
    assert p["time_at_lower_rate_pct"] > 95 and "Not meaningful" in p["hrv_note"]
    assert report["hrv"] is None and report["average_beat"] is not None
    assert report["events"]["counts"]["over_lower_rate"] == 1 and report["events"]["counts"]["slow"] == 0
    floor = analyze(raw, FS, EcgConfig(), pacemaker={"has_pacemaker": True})
    assert floor["pacing"]["lower_rate_from"] == "recording" and floor["pacing"]["lower_rate"] == pytest.approx(60, abs=0.5)


def test_findings_of_paced_beats_follow_the_site():
    m = {"intervals": {"qrs_ms": 160, "qtc_fridericia_ms": 520}, "axis_deg": {"qrs": -60},
         "leads": {k: {"r_uv": 800, "q_uv": 0, "s_uv": -800} for k in
                   ("I", "II", "III", "aVR", "aVL", "aVF", "V1", "V2", "V3", "V4", "V5", "V6")}}
    ok = dict.fromkeys(m["leads"], True)
    rv = findings.shape_findings(m, ok, paced=True, site="rv")
    assert all(f["level"] == "normal" for f in rv)
    his = findings.shape_findings(m, ok, paced=True, site="his")
    assert any(f["level"] == "note" and "wider than usual" in f["title"] for f in his)


# ---- the hub -----------------------------------------------------------------------

def test_lead_off_registers():
    assert lead_off_state(None, PACEMAKER)["known"] is False
    off = lead_off_state({"LOFF_SENSP": 0, "LOFF_SENSN": "0x00", "CONFIG4": 0}, PACEMAKER)
    assert off["known"] and off["on"] is False and off["warning"] is None
    on = lead_off_state({"LOFF_SENSP": "0xFF", "LOFF_SENSN": 0, "CONFIG4": 0}, PACEMAKER)
    assert on["on"] and "Lead off detection is ON" in on["warning"]
    assert lead_off_state({"CONFIG4": 2}, None)["warning"] is None       # no pacemaker: no warning


def test_hub_keeps_the_profile_and_warns_about_lead_off(tmp_path):
    port, proc = start_sim("--signal", "ecg-paced", "--site", "rv")
    try:
        with TestClient(create_app("127.0.0.1", port, recordings=tmp_path)) as client:
            assert client.get("/pacemaker").json()["profile"] is None
            assert client.put("/pacemaker", json={"has_pacemaker": True, "lower_rate": 500}).status_code == 422
            saved = client.put("/pacemaker", json=PACEMAKER).json()
            assert saved["profile"]["lower_rate"] == 60.0 and saved["profile"]["updated_at"]
            assert saved["pacing"]["paced"] and saved["pacing"]["source"] == "profile"
            assert json.loads((tmp_path / "pacemaker.json").read_text())["mode"] == "VVI"
            deadline = time.time() + 15
            while time.time() < deadline and not client.get("/status").json()["lead_off"]["known"]:
                time.sleep(0.2)
            status = client.get("/status").json()
            assert status["lead_off"]["on"] is False and status["pacing"]["paced"]
            talk(port, {"cmd": "sim_leadoff", "on": True})
        # a new connection reads the registers again
        with TestClient(create_app("127.0.0.1", port, recordings=tmp_path)) as client:
            deadline = time.time() + 15
            while time.time() < deadline and not client.get("/status").json()["lead_off"]["known"]:
                time.sleep(0.2)
            status = client.get("/status").json()
            assert status["lead_off"]["on"] and "Lead off detection is ON" in status["lead_off"]["warning"]
            assert client.get("/pacemaker").json()["profile"]["lower_rate"] == 60.0   # kept on disk
            assert client.delete("/pacemaker").json()["profile"] is None
            assert client.get("/status").json()["lead_off"]["warning"] is None
    finally:
        stop_sim(proc)
