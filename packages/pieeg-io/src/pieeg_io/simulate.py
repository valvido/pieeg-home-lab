"""
Fake PiEEG Server for testing without hardware.

Behaves like PiEEG Server where it matters for this repo:
  - one stream for all clients, the sample number n keeps counting across reconnections
  - the welcome message with sample rate, channel count and filter state
  - server side filters that change the data for EVERY client, like the real server:
    bandpass 1 to 40 Hz ON by default, notch OFF, switched with
    {"cmd": "set_filter", "enabled": ...} and {"cmd": "set_notch", "enabled": ..., "freq": 50}
  - the noise self test {"cmd": "noise_test"}: for a few seconds every client gets
    the shorted input signal, exactly why you don't run self_test.py during a recording

The signal: an alpha rhythm (10 Hz) that gets stronger every other 10 seconds
("eyes closed"), blinks on channels 1 and 2, 50 Hz mains hum, slow drift and noise.

    pieeg-simulate
    eeg-live-view --host localhost      # in a second Terminal tab

With --signal ecg it sends a heartbeat instead, on all 8 channels: a 12 lead ECG wired
like the Placement tab of the dashboard (Mason-Likar, RA on REF, RL on BIAS). Every
channel is one electrode against RA, so each shows its own shape of the same beat:
channel 1 LA (lead I, R peak about 1 mV), channel 2 LL (lead II), channels 3 to 8 the
chest electrodes V1 to V6. On top: breathing drift, 50 Hz hum and noise, a little more
of each on some channels, as with stickers that sit less well. The heart rate rises
and falls with the breath. ecg_beat_times() returns where the R peaks are, so a beat
detector can be scored against the truth.

With --signal ecg-paced the heart has a pacemaker (paced.py): choose how the atria and the
ventricles relate (--av independent | tracked | af), the lower rate, rate response, the
atrial rate, where the lead paces (--site lbb | his | rv, which sets the shape of the QRS),
how many beats are the person's own or fusion beats, and pacing spikes. --signal ecg-block
is the control case: a complete AV block without a pacemaker, a slow escape rhythm of about
35 per minute with the P waves drifting through it.

    pieeg-simulate --signal ecg-paced --av independent --lower-rate 60 --site rv

Test hooks, used by tests/: {"cmd": "sim_outage", "seconds": 4} stops all traffic like a
WiFi drop, {"cmd": "sim_restart"} closes every connection and resets the server like
a restart of the pieeg-server service, {"cmd": "sim_board", "present": false} behaves like
the real server without a PiEEG-8: welcome message, but no samples, and a noise test
that reports "Device OK" with zero samples.

{"cmd": "read_registers"} answers {"registers": {"LOFF_SENSP": 0, "LOFF_SENSN": 0,
"CONFIG4": 0, ...}}, the lead off registers as this kit's PiEEG Server writes them (all off).
{"cmd": "sim_leadoff", "on": true} pretends lead off detection was switched on, for the
hub's warning. The PiEEG Server version this kit installs is not known to answer
read_registers; the hub then says it could not read them.
"""

import argparse
import asyncio
import json
import math
import random
import time

import numpy as np
import websockets
from scipy import signal

FS = 250
N_CH = 8


def make_sample(n: int, rng: random.Random):
    t = n / FS
    eyes_closed = int(t // 10) % 2 == 1
    alpha_amp = 25.0 if eyes_closed else 6.0
    blink = 0.0
    phase = t % 4.0
    if not eyes_closed and 1.0 < phase < 1.25:
        blink = 150.0 * math.sin(math.pi * (phase - 1.0) / 0.25)
    out = []
    for ch in range(N_CH):
        wax = 0.65 + 0.35 * math.sin(2 * math.pi * 0.35 * t + ch)  # alpha waxes and wanes
        v = alpha_amp * wax * math.sin(2 * math.pi * 10.0 * t + ch * 0.3)
        v += 12.0 * math.sin(2 * math.pi * 50.0 * t)          # mains hum
        v += 8.0 * math.sin(2 * math.pi * 0.2 * t + ch)        # slow drift
        v += rng.gauss(0, 4.0)
        if ch < 2:
            v += blink                                         # Fp1, Fp2
        out.append(v)
    return out


ECG_RR = 0.92          # s, mean time between beats (65 beats per minute)
ECG_RR_SWING = 0.04    # s, how far a beat moves with the breath
ECG_BREATH_HZ = 0.25   # 15 breaths per minute
# The waves of one beat: (name, time after the R peak in s, height in µV, width in s)
ECG_WAVES = (("P", -0.20, 110.0, 0.025), ("Q", -0.028, -120.0, 0.010), ("R", 0.0, 1000.0, 0.011),
             ("S", 0.030, -220.0, 0.011), ("T", 0.26, 280.0, 0.055))


def ecg_beat_time(k: int) -> float:
    """Time in seconds (sample number / FS) of the R peak of beat k."""
    return k * ECG_RR + ECG_RR_SWING * math.sin(2 * math.pi * ECG_BREATH_HZ * k * ECG_RR)


def ecg_beat_times(seconds: float) -> list:
    """The R peak times within the first `seconds` of the simulated ECG."""
    out, k = [], 1
    while ecg_beat_time(k) < seconds:
        out.append(ecg_beat_time(k))
        k += 1
    return out


# How tall each wave (P, Q, R, S, T) is in each lead, as a factor of ECG_WAVES. Rough
# textbook shapes of a healthy heart: the R wave grows from V1 to V4 while the S wave
# shrinks, and the T wave is flat to negative in V1.
ECG_LEADS = {
    "I":  (1.0, 1.0, 1.0, 1.0, 1.0),
    "II": (1.4, 0.6, 1.3, 0.8, 1.2),
    "V1": (0.6, 0.0, 0.3, 4.5, -0.2),
    "V2": (0.6, 0.0, 0.6, 6.5, 1.8),
    "V3": (0.6, 0.3, 1.0, 4.0, 1.7),
    "V4": (0.6, 0.6, 1.5, 2.2, 1.5),
    "V5": (0.6, 0.8, 1.3, 1.1, 1.2),
    "V6": (0.6, 0.8, 1.0, 0.5, 0.9),
}
# What each channel of the board sees: the electrode on its input against RA on REF.
ECG_CHANNELS = ("LA", "LL", "V1", "V2", "V3", "V4", "V5", "V6")
ECG_HUM = (12.0, 14.0, 10.0, 12.0, 80.0, 11.0, 13.0, 18.0)   # µV of 50 Hz per channel: V3 sits badly
ECG_NOISE = (6.0, 6.0, 7.0, 6.0, 9.0, 6.0, 8.0, 10.0)        # µV, V6 under the arm moves the most


def ecg_value(t: float, lead: str = "I") -> float:
    """The clean ECG in µV at time t, in one of the leads of ECG_LEADS."""
    scale = ECG_LEADS[lead]
    nearest = round(t / ECG_RR)
    v = 0.0
    for k in (nearest - 1, nearest, nearest + 1):
        if k < 1:
            continue
        dt = t - ecg_beat_time(k)
        for f, (_, offset, height, width) in zip(scale, ECG_WAVES):
            v += f * height * math.exp(-0.5 * ((dt - offset) / width) ** 2)
    return v


def ecg_channels(t: float) -> list:
    """The clean ECG in µV on each of the 8 channels: electrode minus RA.

    LA - RA is lead I and LL - RA is lead II. A chest lead Vk is measured against the
    mean of RA, LA and LL, so Vk - RA = Vk + (I + II) / 3."""
    i, ii = ecg_value(t, "I"), ecg_value(t, "II")
    return [i, ii] + [ecg_value(t, f"V{k}") + (i + ii) / 3 for k in range(1, 7)]


def make_ecg_sample(n: int, rng: random.Random):
    t = n / FS
    out = []
    for ch, beat in enumerate(ecg_channels(t)):
        v = beat
        v += ECG_HUM[ch] * math.sin(2 * math.pi * 50.0 * t)          # mains hum
        v += 150.0 * math.sin(2 * math.pi * ECG_BREATH_HZ * t + ch)  # the chest moves with the breath
        v += rng.gauss(0, ECG_NOISE[ch])
        out.append(v)
    return out


SIGNALS = {"eeg": make_sample, "ecg": make_ecg_sample}
PACED_SIGNALS = ("ecg-paced", "ecg-block")   # made by paced.PacedSignal, with options


class LiveFilter:
    """Causal filter with memory, applied sample by sample like PiEEG Server does."""

    def __init__(self, sos):
        self.sos = sos
        self.zi = np.zeros((sos.shape[0], 2, N_CH))

    def apply(self, x):
        y, self.zi = signal.sosfilt(self.sos, np.asarray(x, dtype=float)[None, :], axis=0, zi=self.zi)
        return y[0]


def sample_maker(signal_kind: str, options: dict | None = None):
    """The function (n, rng) -> 8 channel values for a signal kind."""
    if signal_kind in PACED_SIGNALS:
        from pieeg_io.paced import PacedSignal
        options = dict(options or {})
        if signal_kind == "ecg-block":
            options["av"] = "block"
        return PacedSignal(FS, **options)
    return SIGNALS[signal_kind]


class FakeServer:
    def __init__(self, signal_kind: str = "eeg", options: dict | None = None):
        self.make_sample = sample_maker(signal_kind, options)
        self.lead_off = False
        self.clients = set()
        self.rng = random.Random(1)
        self.n = 0
        self.outage_until = 0.0
        self.shorted_until = 0.0
        self.board = True
        self.reset()

    def reset(self):
        """Server defaults: bandpass on, notch off (as in PiEEG Server's PiEEGServer.__init__)."""
        self.set_filter(True)
        self.notch = None
        self.notch_freq = 60.0

    def set_filter(self, enabled, lowcut=1.0, highcut=40.0):
        if not enabled:
            self.bandpass = None
        elif 0 < lowcut < highcut < FS / 2:      # out of range: ignored, like the real server
            self.bandpass = LiveFilter(signal.butter(5, [lowcut, highcut], btype="band", fs=FS, output="sos"))

    def set_notch(self, enabled, freq=60.0, q=30.0):
        if not enabled:
            self.notch = None
        elif 1 <= freq < FS / 2 and 1 <= q <= 1000:
            b, a = signal.iirnotch(freq, q, fs=FS)
            self.notch, self.notch_freq = LiveFilter(signal.tf2sos(b, a)), freq

    def welcome(self):
        return {"status": "connected", "sample_rate": FS, "channels": N_CH,
                "filter": self.bandpass is not None, "notch_filter": self.notch is not None,
                "notch_freq": self.notch_freq if self.notch else 60.0,
                "mock": True, "simulated": True}

    async def handler(self, ws):
        while time.monotonic() < self.outage_until:
            await asyncio.sleep(0.1)          # a dead network: no welcome, no data
        self.clients.add(ws)
        try:
            await ws.send(json.dumps(self.welcome()))
            async for raw in ws:
                await self.command(ws, raw)
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.clients.discard(ws)

    async def command(self, ws, raw):
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        cmd = msg.get("cmd")
        try:
            if cmd == "set_filter":
                self.set_filter(msg.get("enabled", True), float(msg.get("lowcut", 1.0)),
                                float(msg.get("highcut", 40.0)))
            elif cmd == "set_notch":
                self.set_notch(msg.get("enabled", True), float(msg.get("freq", 60.0)),
                               float(msg.get("q", 30.0)))
            elif cmd == "noise_test":
                await self.noise_test(ws, msg)
            elif cmd == "sim_outage":
                self.outage_until = time.monotonic() + float(msg.get("seconds", 4))
            elif cmd == "sim_restart":
                self.reset()
                self.n = 0
                for c in list(self.clients):
                    await c.close(1012, "simulated restart")
            elif cmd == "sim_board":
                self.board = bool(msg.get("present", True))
            elif cmd == "read_registers":
                await ws.send(json.dumps({"registers": self.registers()}))
            elif cmd == "sim_leadoff":
                self.lead_off = bool(msg.get("on", True))
        except (TypeError, ValueError):
            pass

    def registers(self) -> dict:
        """The ADS1299 registers that matter with a pacemaker, as numbers."""
        on = self.lead_off
        return {"LOFF": 0x02 if on else 0x00, "LOFF_SENSP": 0xFF if on else 0x00,
                "LOFF_SENSN": 0xFF if on else 0x00, "CONFIG4": 0x02 if on else 0x00,
                "BIAS_SENSP": 0x00, "BIAS_SENSN": 0x00}

    async def noise_test(self, ws, msg):
        duration = min(max(float(msg.get("duration", 3)), 1), 10)
        await ws.send(json.dumps({"noise_test_status": "running"}))
        if self.board:
            self.shorted_until = time.monotonic() + duration + 0.5
            await asyncio.sleep(duration + 0.5)
            rms = [round(random.uniform(0.6, 1.6), 2) for _ in range(N_CH)]
            collected = int(duration * FS)
        else:
            rms, collected = [0.0] * N_CH, 0        # what the real server reports without a board
        await ws.send(json.dumps({"noise_test_result": {
            "rms": rms, "max_rms": max(rms),
            "verdict": "Device OK. Internal noise within spec. (simulated)",
            "recommendation": "This is the simulator, not real hardware.",
            "duration": duration, "samples_collected": collected}}))

    async def produce(self):
        start, k = time.monotonic(), 0
        while True:
            k += 1
            delay = start + k / FS - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            if not self.board:
                continue                      # no chip, no DRDY, no samples
            self.n += 1
            now = time.monotonic()
            if now < self.shorted_until:
                x = [self.rng.gauss(0, 1.0) for _ in range(N_CH)]   # inputs shorted inside the chip
            else:
                x = self.make_sample(self.n, self.rng)
            if self.bandpass:
                x = self.bandpass.apply(x)
            if self.notch:
                x = self.notch.apply(x)
            if now < self.outage_until or not self.clients:
                continue
            frame = json.dumps({"t": round(time.time(), 6), "n": self.n,
                                "channels": [round(float(v), 2) for v in x]})
            for c in list(self.clients):
                try:
                    await c.send(frame)
                except websockets.exceptions.ConnectionClosed:
                    self.clients.discard(c)


async def main(port: int, host: str, signal_kind: str = "eeg", options: dict | None = None):
    server = FakeServer(signal_kind, options)
    async with websockets.serve(server.handler, host, port):
        print(f"Simulated PiEEG ({signal_kind}) streaming on ws://{host}:{port}  (Ctrl+C to stop)", flush=True)
        await server.produce()


def cli():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=1616)
    p.add_argument("--bind", default="127.0.0.1", help="use 0.0.0.0 to reach it from other devices")
    p.add_argument("--signal", choices=sorted(SIGNALS) + list(PACED_SIGNALS), default="eeg",
                   help="eeg: alpha and blinks (default). ecg: a 12 lead heartbeat on all 8 channels. "
                        "ecg-paced: the same heart with a pacemaker. ecg-block: complete AV block, no pacemaker")
    paced = p.add_argument_group("with --signal ecg-paced")
    paced.add_argument("--av", choices=("independent", "tracked", "af"), default="independent",
                       help="independent: VVI, the atria beat on their own (default). tracked: the device "
                            "follows the P waves (VDD/DDD). af: atrial fibrillation with a single chamber device")
    paced.add_argument("--lower-rate", type=float, default=60.0, help="per minute (default 60)")
    paced.add_argument("--rate-response", action="store_true", help="the rate rises for 2 minutes in every 10")
    paced.add_argument("--atrial-rate", type=float, default=75.0, help="per minute (default 75)")
    paced.add_argument("--av-delay", type=float, default=160.0, help="ms, with --av tracked (default 160)")
    paced.add_argument("--site", choices=("lbb", "his", "rv"), default="lbb",
                       help="lbb: left bundle (default), his: His bundle, rv: tip of the right ventricle")
    paced.add_argument("--own", type=float, default=0.0, help="share of the person's own beats, 0 to 1")
    paced.add_argument("--fusion", type=float, default=0.0, help="share of fusion beats, 0 to 1")
    paced.add_argument("--spikes", action="store_true", help="draw the pacing pulse before each paced beat")
    a = p.parse_args()
    options = None
    if a.signal in PACED_SIGNALS:
        options = {"av": a.av, "lower_rate": a.lower_rate, "rate_response": a.rate_response,
                   "atrial_rate": a.atrial_rate, "av_delay": a.av_delay / 1000, "site": a.site,
                   "own_share": a.own, "fusion_share": a.fusion, "spikes": a.spikes}
    try:
        asyncio.run(main(a.port, a.bind, a.signal, options))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    cli()
