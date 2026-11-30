"""Shared test helpers: a running simulate.py on a free port, and a way to talk to it.

Run all tests from the repository root:

    uv run pytest
"""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "missions"))
# How each script is started: a module of an installed package, or a file in missions/.
MODULES = {
    "check_setup.py": "pieeg_io.check_setup", "record.py": "pieeg_io.record",
    "simulate.py": "pieeg_io.simulate", "self_test.py": "pieeg_io.self_test",
    "get_example_data.py": "pieeg_io.get_example_data",
    "live_view.py": "eeg.live_view", "spectrum.py": "eeg.spectrum",
}


def command(name: str) -> list:
    if name in MODULES:
        return [sys.executable, "-m", MODULES[name]]
    return [sys.executable, str(ROOT / "missions" / name)]

os.environ.setdefault("MPLBACKEND", "Agg")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_sim(*args):
    """Start simulate.py on a free port. Returns (port, process)."""
    port = free_port()
    proc = subprocess.Popen([*command("simulate.py"), "--port", str(port), *args],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("simulate.py did not start")
    return port, proc


def stop_sim(proc):
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture
def sim():
    """Start simulate.py, yield its port, stop it afterwards."""
    port, proc = start_sim()
    yield port
    stop_sim(proc)


@pytest.fixture
def sim_ecg():
    """simulate.py sending a heartbeat instead of EEG."""
    port, proc = start_sim("--signal", "ecg")
    yield port
    stop_sim(proc)


def talk(port: int, *commands) -> dict:
    """Open a short extra connection, send commands, return the welcome message."""
    import websockets

    async def go():
        async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
            welcome = json.loads(await ws.recv())
            for c in commands:
                await ws.send(json.dumps(c))
            await asyncio.sleep(0.2)
            return welcome

    return asyncio.run(go())


def script(name: str, *args, cwd, timeout=90, background=False):
    """Run one of the scripts like a user would."""
    cmd = [*command(name), *map(str, args)]
    if background:
        return subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def only_recording(folder: Path):
    """The single CSV in folder and its sidecar."""
    csvs = sorted(folder.glob("*.csv"))
    assert len(csvs) == 1, csvs
    return csvs[0], json.loads(csvs[0].with_suffix(".json").read_text())
