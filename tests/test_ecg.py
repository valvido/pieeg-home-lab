"""The shared filters, the ECG pipeline, the simulated heartbeat and the hub."""

import json
import random

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy import signal

from biosignal import Bandpass, Chunk
from ecg import EcgConfig, EcgPipeline, LiveHeart, analyze, hrv, load_config
from hub.main import create_app
from pieeg_io.simulate import ECG_WAVES, FS, ecg_beat_times, make_ecg_sample

from conftest import ROOT, talk


def simulated_ecg(seconds):
    rng = random.Random(1)
    n = np.arange(1, int(seconds * FS) + 1)
    return n, np.array([make_ecg_sample(int(i), rng) for i in n])


def test_a_large_electrode_offset_makes_no_jump_at_the_start():
    x = np.full((500, 1), 80000.0)   # µV, a typical offset: far larger than any ECG
    assert np.abs(Bandpass(0.5, 40, fs=FS)(x)).max() < 1.0


def test_the_repository_config_loads_and_typos_are_refused(tmp_path):
    cfg = load_config(ROOT / "configs" / "ecg.yaml")
    EcgPipeline(cfg, FS)   # whatever the file says, the pipeline can be built from it
    bad = tmp_path / "ecg.yaml"
    bad.write_text("chanel: 2\n")
    with pytest.raises(ValueError, match="chanel"):
        load_config(bad)


def test_pipeline_removes_hum_and_drift_and_keeps_the_r_peaks():
    n, x = simulated_ecg(30)
    r = EcgPipeline(EcgConfig(), FS).process(Chunk(x, n, FS))
    assert not r.reset
    np.testing.assert_array_equal(r.raw, x[:, 0])
    settled = slice(5 * FS, None)
    f, p_raw = signal.welch(r.raw[settled], fs=FS, nperseg=4 * FS)
    _, p_clean = signal.welch(r.clean[settled], fs=FS, nperseg=4 * FS)
    hum, drift = np.argmin(np.abs(f - 50)), np.argmin(np.abs(f - 0.25))
    assert p_clean[hum] < 0.01 * p_raw[hum]
    assert p_clean[drift] < 0.2 * p_raw[drift]
    # every true beat shows as a peak of the clean trace, within 20 ms
    peaks, _ = signal.find_peaks(r.clean, height=500, distance=FS // 4)
    truth = np.array([t for t in ecg_beat_times(30) if t > 5 and t < 29.5])
    found = n[peaks] / FS
    assert all(np.abs(found - t).min() < 0.02 for t in truth)
    assert len(found[(found > 5) & (found < 29.5)]) == len(truth)


def test_pipeline_gives_the_same_trace_live_and_offline():
    n, x = simulated_ecg(8)
    offline = EcgPipeline(EcgConfig(), FS).process(Chunk(x, n, FS)).clean
    live = EcgPipeline(EcgConfig(), FS)
    parts = [live.process(Chunk(x[i:i + 10], n[i:i + 10], FS)) for i in range(0, len(x), 10)]
    assert not any(p.reset for p in parts)
    np.testing.assert_allclose(np.concatenate([p.clean for p in parts]), offline, atol=1e-9)


def test_pipeline_starts_the_filters_again_after_lost_samples():
    n, x = simulated_ecg(8)
    p = EcgPipeline(EcgConfig(), FS)
    assert not p.process(Chunk(x[:500], n[:500], FS)).reset
    after_gap = p.process(Chunk(x[900:1400], n[900:1400], FS))
    assert after_gap.reset
    fresh = EcgPipeline(EcgConfig(), FS).process(Chunk(x[900:1400], n[900:1400], FS))
    np.testing.assert_allclose(after_gap.clean, fresh.clean)
    # a gap inside one chunk
    keep = np.r_[0:300, 600:1000]
    inside = EcgPipeline(EcgConfig(), FS).process(Chunk(x[keep], n[keep], FS))
    assert inside.reset and len(inside.clean) == len(keep)


def test_hub_streams_the_simulated_ecg_and_restores_the_server_filters(sim_ecg):
    assert talk(sim_ecg)["filter"] is True
    with TestClient(create_app("127.0.0.1", sim_ecg)) as client:
        with client.websocket_connect("/stream/ecg") as ws:
            messages = [json.loads(ws.receive_text()) for _ in range(40)]
        status = client.get("/status").json()
        assert talk(sim_ecg)["filter"] is False      # raw while the hub runs
    assert status["connected"] and status["error"] is None
    assert status["ecg"]["channel"] == 1
    n = np.concatenate([m["n"] for m in messages])
    clean = np.concatenate([m["clean"] for m in messages])
    assert all(m["type"] == "ecg" and m["fs"] == FS for m in messages)
    assert len(n) == len(clean) > FS and np.all(np.diff(n) == 1)
    assert clean.max() > 500                         # at least one R peak came through
    assert talk(sim_ecg)["filter"] is True           # and back on afterwards


def test_the_simulated_heartbeat_is_on_every_channel_in_its_own_shape():
    n, x = simulated_ecg(10)
    settled = 3 * FS   # past the start of the filters
    clean = [EcgPipeline(EcgConfig(channel=ch), FS).process(Chunk(x, n, FS)).clean[settled:] for ch in range(1, 9)]
    for ch, y in enumerate(clean, start=1):
        assert np.ptp(y) > 800, f"channel {ch} shows no clear heartbeat"
    v1, v4 = clean[2], clean[5]
    assert -v1.min() > v1.max()                      # V1 (channel 3): the deep S wave dominates
    assert v4.max() > 1.5 * -v4.min()                # V4 (channel 6): the tall R wave dominates


def test_hub_streams_every_channel_with_a_contact_check(sim_ecg):
    with TestClient(create_app("127.0.0.1", sim_ecg)) as client:
        with client.websocket_connect("/stream/channels") as ws:
            messages = [json.loads(ws.receive_text()) for _ in range(90)]
    assert all(m["type"] == "channels" and m["fs"] == FS for m in messages)
    n = np.concatenate([m["n"] for m in messages])
    raw = np.concatenate([m["raw"] for m in messages], axis=1)
    clean = np.concatenate([m["clean"] for m in messages], axis=1)
    assert raw.shape == clean.shape == (8, len(n)) and np.all(np.diff(n) == 1)
    assert np.all(np.ptp(clean[:, FS:], axis=1) > 800)   # a heartbeat on all eight
    checks = [m["check"] for m in messages if m.get("check")]
    assert checks and len(checks[-1]) == 8
    hum = [c["hum"] for c in checks[-1]]
    assert 70 < hum[4] < 90 and 9 < hum[0] < 15          # V3 sits badly in the simulator


# ---- beats, HRV and the analysis of a recording -----------------------------

def ecg_with_beats_at(beat_times, seconds, noise=6.0, seed=0):
    """A raw ECG channel (µV) with R peaks at the given times: electrode offset,
    breathing drift, hum and noise, like the simulator, but with any rhythm."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    x = 80000 + 150 * np.sin(2 * np.pi * 0.25 * t) + 12 * np.sin(2 * np.pi * 50 * t) + rng.normal(0, noise, len(t))
    for beat in beat_times:
        a, b = max(0, int((beat - 0.4) * FS)), min(len(t), int((beat + 0.6) * FS))
        for _, offset, height, width in ECG_WAVES:
            x[a:b] += height * np.exp(-0.5 * ((t[a:b] - beat - offset) / width) ** 2)
    return x


def a_ten_minute_rhythm():
    """About 63 beats per minute that follow the breath, with three early beats (at 100,
    250 and 400 s), one pause of 2.4 s (at 500 s) and a fast minute (300 to 360 s)."""
    rng = np.random.default_rng(1)
    beats, early = [1.0], [100.0, 250.0, 400.0]
    while beats[-1] < 598:
        t = beats[-1]
        usual = 0.95 + 0.04 * np.sin(2 * np.pi * 0.25 * t) + rng.normal(0, 0.01)
        if 300 < t < 360:
            usual *= 0.55
        if early and t > early[0]:
            early.pop(0)
            beats += [t + 0.6 * usual, t + 0.6 * usual + 1.35 * usual]
        elif 500 < t < 501:
            beats.append(t + 2.4)
        else:
            beats.append(t + usual)
    return np.array(beats[:-1])


def test_detector_finds_every_simulated_beat_and_times_it_well():
    n, x = simulated_ecg(60)
    p = EcgPipeline(EcgConfig(), FS)
    r = p.process(Chunk(x, n, FS))
    found = np.r_[r.beats, p.finish()[0]] / FS
    truth = np.array(ecg_beat_times(60))
    assert len(found) == len(truth)
    # the live filters delay the peak by a constant 10 ms or so; the distances are what counts
    assert np.abs(np.diff(found) - np.diff(truth)).max() < 0.002


def test_detector_finds_the_same_beats_whatever_the_chunk_size():
    n, x = simulated_ecg(40)
    whole = EcgPipeline(EcgConfig(), FS)
    expected = np.r_[whole.process(Chunk(x, n, FS)).beats, whole.finish()[0]]
    live, found, i, rng = EcgPipeline(EcgConfig(), FS), [], 0, random.Random(3)
    while i < len(x):
        k = rng.choice([1, 3, 10, 10, 57, 400])
        found.append(live.process(Chunk(x[i:i + k], n[i:i + k], FS)).beats)
        i += k
    found.append(live.finish()[0])
    np.testing.assert_allclose(np.concatenate(found), expected, atol=1e-9)


def test_detector_follows_an_upside_down_and_a_weaker_signal_and_recovers_from_noise():
    beats = np.arange(1.0, 119.0, 0.8)
    x = ecg_with_beats_at(beats, 120) - 80000
    x[60 * FS:] *= 0.3                                                   # an electrode gets worse
    x[30 * FS:35 * FS] += np.random.default_rng(5).normal(0, 4000, 5 * FS)   # someone moves
    p = EcgPipeline(EcgConfig(), FS)
    r = p.process(Chunk(-x, np.arange(len(x)), FS))                      # R peaks point down
    found = np.r_[r.beats, p.finish()[0]] / FS
    quiet = beats[(beats < 29) | (beats > 42)]
    assert all(np.abs(found - t).min() < 0.03 for t in quiet)
    assert len(found[(found < 29) | (found > 42)]) == len(quiet)


def test_analysis_of_a_resting_recording():
    beats = a_ten_minute_rhythm()
    report = analyze(ecg_with_beats_at(beats, 600), FS, EcgConfig(), start_time="2026-11-30T14:50:00+01:00")
    json.dumps(report, allow_nan=False)   # plain numbers only
    assert report["beats"] == len(beats)
    assert report["duration"] == {"recorded_s": 600.0, "elapsed_s": 600.0, "missing_s": 0.0,
                                  "unusable_s": 0.0, "usable_pct": 100.0}
    assert report["heart_rate"]["mean"] == pytest.approx(60 / np.diff(beats).mean(), abs=0.2)
    assert 300 <= report["heart_rate"]["max_at_s"] < 360 and report["heart_rate"]["max"] > 100
    assert report["events"]["counts"] == {"pause": 1, "early": 3, "fast": 1, "slow": 0, "over_lower_rate": 0}
    by_kind = {e["type"]: e for e in report["events"]["list"]}
    assert by_kind["pause"]["t_s"] == pytest.approx(500.5, abs=1) and by_kind["pause"]["duration_s"] == pytest.approx(2.4, abs=0.02)
    assert by_kind["fast"]["t_s"] == 300 and by_kind["fast"]["duration_s"] == 60
    assert [round(e["t_s"]) for e in report["events"]["list"] if e["type"] == "early"] == [101, 251, 401]
    # HRV from the detected beats equals HRV from the true beat times
    rr = np.diff(beats)
    normal = hrv.normal_intervals(rr)
    truth = hrv.time_domain(rr, normal)
    assert report["hrv"]["n"] == truth["n"]
    assert report["hrv"]["rmssd_ms"] == pytest.approx(truth["rmssd_ms"], abs=1.0)
    assert report["hrv"]["sdnn_ms"] == pytest.approx(truth["sdnn_ms"], abs=1.0)
    assert report["hrv"]["frequency"]["hf_ms2"] > 0                      # the breath, at 0.25 Hz
    peak = report["average_beat"]
    assert peak["t_ms"][int(np.argmax(peak["uv"]))] == 0 and max(peak["uv"]) == pytest.approx(1000, rel=0.1)
    assert [h["label"] for h in report["hourly"]] == ["14:00", "15:00"]
    assert len(report["trend"]["t"]) == 61 and len(report["tachogram"]["rr_ms"]) == len(beats) - 1


def test_analysis_of_a_long_recording_with_a_gap_and_noise():
    hour = ecg_with_beats_at(np.arange(1.0, 3599.0, 0.8), 3600).astype("<f4")
    hour[1800 * FS:1860 * FS] += np.random.default_rng(2).normal(0, 5000, 60 * FS)   # a minute of noise
    raw = np.concatenate([hour, hour[:1800 * FS]])
    segments = [{"index": 0, "t": 1000.0}, {"index": 3600 * FS, "t": 1000.0 + 3600 + 600}]   # 10 minutes lost
    report = analyze(raw, FS, EcgConfig(), segments, start_time="2026-11-30T08:30:00+01:00")
    json.dumps(report, allow_nan=False)
    assert report["duration"]["recorded_s"] == 5400 and report["duration"]["missing_s"] == 600
    assert 60 <= report["duration"]["unusable_s"] <= 75
    assert report["heart_rate"]["mean"] == pytest.approx(75, abs=0.2)
    assert report["events"]["counts"] == {"pause": 0, "early": 0, "fast": 0, "slow": 0, "over_lower_rate": 0}   # not the gap, not the noise
    assert report["trend"]["bin_s"] == 60 and report["tachogram"] is None
    assert report["hrv"]["sdann_ms"] is not None and report["hrv"]["frequency"] is None
    assert [(h["label"], h["recorded_min"]) for h in report["hourly"]] == [("08:00", 30.0), ("09:00", 30.0), ("10:00", 30.0)]
    assert report["hourly"][1]["hr_mean"] == pytest.approx(75, abs=0.3)


def test_a_recording_without_heartbeats_says_so():
    report = analyze(np.random.default_rng(0).normal(0, 5, 30 * FS), FS)
    assert report["heart_rate"] is None and "Too few heartbeats" in report["notes"][0]
    assert analyze(np.empty(0), FS)["beats"] == 0


def test_live_summary_follows_the_stream():
    heart = LiveHeart(FS)
    assert heart.summary(0)["signal"] == "waiting"
    beats = np.array(ecg_beat_times(90))
    heart.add(beats * FS)
    s = heart.summary(90 * FS)
    assert s["signal"] == "ok" and s["hr"] == pytest.approx(65.2, abs=1.5)
    assert s["rmssd_ms"] is not None and s["irregular"] == 0 and s["beats"] == len(beats)
    assert heart.summary(95 * FS)["signal"] == "lost"


# ---- recordings made through the hub -----------------------------------------

def test_hub_records_a_resting_ecg_and_reports_on_it(sim_ecg, tmp_path):
    with TestClient(create_app("127.0.0.1", sim_ecg, recordings=tmp_path)) as client:
        assert client.get("/sessions").json() == []
        assert client.post("/sessions", json={"kind": "nap"}).status_code == 422
        assert client.post("/sessions", json={"kind": "resting", "seconds": 1}).status_code == 422
        with client.websocket_connect("/stream/ecg") as ws:
            ws.receive_text()                                    # the hub is connected and streaming
            started = client.post("/sessions", json={"kind": "resting", "label": "after lunch!", "seconds": 12})
            assert started.status_code == 200, started.text
            sid = started.json()["id"]
            assert sid.endswith("_resting_after_lunch")
            assert client.post("/sessions", json={"kind": "holter"}).status_code == 409   # one at a time
            assert client.get("/status").json()["recording"] == sid
            assert client.delete(f"/sessions/{sid}").status_code == 409
            messages = []
            while client.get("/status").json()["recording"]:
                messages.append(json.loads(ws.receive_text()))
        meta = client.get(f"/sessions/{sid}").json()
        assert meta["status"] == "complete" and meta["end_reason"] == "planned length reached"
        assert meta["n_samples"] == pytest.approx(12 * FS, abs=5) and meta["missing_samples"] == 0
        assert meta["n_channels"] == 8 and meta["channel"] == 1
        raw = np.fromfile(tmp_path / f"{sid}.f32", "<f4").reshape(-1, 8)
        assert len(raw) == meta["n_samples"]
        assert np.all(np.ptp(raw, axis=0) > 800)                 # all eight leads were kept

        # the live stream carried the beats and the numbers of the live view
        beats = np.concatenate([m["beats"] for m in messages])
        assert 8 <= len(beats) <= 14 and np.all(np.diff(beats) > 0.7 * FS)
        stats = [m["stats"] for m in messages if "stats" in m]
        assert stats[-1]["signal"] == "ok" and 55 < stats[-1]["hr"] < 75

        report = client.get(f"/sessions/{sid}/report").json()
        assert 11 <= report["beats"] <= 14 and 60 < report["heart_rate"]["mean"] < 70
        assert (tmp_path / f"{sid}.report.json").exists()
        assert client.get("/sessions").json()[0]["summary"]["beats"] == report["beats"]
        strip = client.get(f"/sessions/{sid}/strip", params={"start": 4, "seconds": 5}).json()
        assert len(strip["t"]) == len(strip["clean"]) == 5 * FS and strip["t"][0] == 4.0
        assert 4 <= len(strip["beats"]) <= 7 and max(strip["clean"]) > 500

        assert client.get("/sessions/..%2Fsecrets").status_code == 404
        assert client.delete(f"/sessions/{sid}").status_code == 200
        assert list(tmp_path.iterdir()) == [] and client.get(f"/sessions/{sid}/report").status_code == 404


def test_hub_holter_recording_is_stopped_by_hand_and_survives_a_hub_that_dies(sim_ecg, tmp_path):
    with TestClient(create_app("127.0.0.1", sim_ecg, recordings=tmp_path)) as client:
        with client.websocket_connect("/stream/ecg") as ws:
            ws.receive_text()
            sid = client.post("/sessions", json={"kind": "holter"}).json()["id"]
            for _ in range(60):
                ws.receive_text()
            assert client.get(f"/sessions/{sid}/report").json()["n_samples"] > 0   # a look while it runs
            stopped = client.post(f"/sessions/{sid}/stop").json()
        assert stopped["status"] == "complete" and stopped["end_reason"] == "stopped in the dashboard"
        assert stopped["planned_duration_s"] == 24 * 3600 and stopped["n_samples"] > FS
        # a second one that is still running when the hub ends
        with client.websocket_connect("/stream/ecg") as ws:
            ws.receive_text()
            left = client.post("/sessions", json={"kind": "holter"}).json()["id"]
            for _ in range(30):
                ws.receive_text()
    side = json.loads((tmp_path / f"{left}.json").read_text())
    assert side["status"] == "incomplete" and side["end_reason"] == "the hub was closed"
    # and one whose hub was killed: the sidecar still says "recording"
    side["status"] = "recording"
    (tmp_path / f"{left}.json").write_text(json.dumps(side))
    with TestClient(create_app("127.0.0.1", sim_ecg, recordings=tmp_path)) as client:
        again = client.get(f"/sessions/{left}").json()
        assert again["status"] == "interrupted" and again["n_samples"] == side["n_samples"]
        assert client.get(f"/sessions/{left}/report").json()["beats"] >= 0


def test_hub_free_recording_keeps_every_channel_and_downloads_as_csv(sim_ecg, tmp_path):
    layout = {"ch1": "LA", "ch2": "LL", "ch3": "V1", "ref": "RA", "bias": "RL"}
    with TestClient(create_app("127.0.0.1", sim_ecg, recordings=tmp_path)) as client:
        with client.websocket_connect("/stream/channels") as ws:
            ws.receive_text()
            started = client.post("/sessions", json={"kind": "free", "label": "screening", "electrodes": layout})
            assert started.status_code == 200, started.text
            sid = started.json()["id"]
            for _ in range(75):                                  # about 3 seconds
                ws.receive_text()
            meta = client.post(f"/sessions/{sid}/stop").json()
        assert meta["status"] == "complete" and meta["electrodes"] == layout
        assert meta["n_channels"] == 8 and meta["n_samples"] > 2 * FS
        assert client.get("/sessions").json()[0]["n_channels"] == 8

        response = client.get(f"/sessions/{sid}/csv")
        assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
        lines = response.text.strip().split("\n")
        assert lines[0] == "t,n,ch1,ch2,ch3,ch4,ch5,ch6,ch7,ch8"
        rows = np.array([[float(v) for v in line.split(",")] for line in lines[1:]])
        assert rows.shape == (meta["n_samples"], 10)
        assert np.all(np.diff(rows[:, 1]) == 1) and rows[0, 1] == meta["segments"][0]["n"]
        assert np.allclose(np.diff(rows[:, 0]), 1 / FS, atol=1e-3)
        saved = np.fromfile(tmp_path / f"{sid}.f32", "<f4").reshape(-1, 8)
        assert np.allclose(rows[:, 2:], saved, atol=0.006)


def test_a_recording_from_before_all_channels_were_kept_still_reads(tmp_path):
    from hub.sessions import Sessions
    n, x = simulated_ecg(12)
    x[:, 0].astype("<f4").tofile(tmp_path / "old.f32")         # the ECG channel only
    meta = {"id": "old", "kind": "resting", "status": "complete", "start_time": None,
            "sample_rate_hz": FS, "n_samples": len(n), "channel": 1,
            "segments": [{"index": 0, "n": 1, "t": 1000.0}]}
    (tmp_path / "old.json").write_text(json.dumps(meta))
    sessions = Sessions(tmp_path, EcgConfig())
    assert 11 <= sessions.report("old")["beats"] <= 14
    csv = "".join(sessions.csv("old")).strip().split("\n")
    assert csv[0] == "t,n,ch1" and len(csv) == len(n) + 1 and csv[1].startswith("1000.000,1,")
