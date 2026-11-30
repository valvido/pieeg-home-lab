<div align="center">

<img src="docs/images/hero.png" alt="PiEEG Home Lab: a classical bust of Athena with an electrode sticker on the left forehead, its cable routed over the ear, next to a real EEG trace with alpha bursts" width="100%">

[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Hardware](https://img.shields.io/badge/hardware-PiEEG--8%20·%20ADS1299-f2b84b)
![Host](https://img.shields.io/badge/host-Raspberry%20Pi%203-c51a4a)
![Data](https://img.shields.io/badge/data-CSV%20·%20JSON-8a2be2)
![Not a medical device](https://img.shields.io/badge/not%20a-medical%20device-lightgrey)

**An EEG lab on a Raspberry Pi. Stick, clip, plug in, see your brain.**

[Equipment](docs/equipment.md) · [Step by step](#step-by-step) · [How it works](docs/how-it-works.md) · [Code](#code) · [Dashboard](#dashboard) · [Missions](docs/missions.md) · [Troubleshooting](docs/troubleshooting.md)

</div>

---

## Contents

1. [Overview](#overview)
2. [Equipment](#equipment)
3. [Safety](#safety)
4. [Step by step](#step-by-step): from the box to your first alpha wave
5. [Code](#code): live view, recording and analysis on the laptop
6. [Dashboard](#dashboard): the signal live in the browser, starting with the heart
7. [Missions](#missions)
8. [Repository structure](#repository-structure)
9. [References and citation](#references-and-citation)

---

## Overview

This kit records EEG with the open source **[PiEEG-8](https://docs.pieeg.com/hardware/devices/pieeg-8/)** shield, built around the Texas Instruments **ADS1299**, the same 24 bit biopotential converter used in OpenBCI and many research amplifiers. The Raspberry Pi runs **[PiEEG Server](https://github.com/pieeg-club/PiEEG-server)** and streams 250 samples per second over WiFi. Everything else happens on the laptop: a browser dashboard for the first look, and Python for live plots, recording and spectral analysis.

There's no EEG cap in this kit on purpose. It starts with electrode stickers on skin without hair (forehead and behind the ears), which is enough for blinks, eye movements, muscle activity and the alpha rhythm. More channels on bare skin (temples, eye corners) are [Mission 4](docs/missions.md#mission-4-more-channels-on-bare-skin). Positions through hair need dry electrodes, a later upgrade.

The same board measures more than the brain. The repository is organised so that every signal gets its own project on top of shared code: one client for the stream, one set of filters, one hub and one [dashboard in the browser](#dashboard). The heart (ECG) is the first project; brain (EEG) and muscle (EMG) dashboards follow.

<img src="docs/images/system.png" alt="System overview: electrodes, PiEEG-8 on Raspberry Pi, powerbank, WiFi, laptop" width="100%">

| | |
|---|---|
| Channels | 8 + Reference + Bias available, 1 to 2 used to start (Fp1, Fp2) |
| Resolution / rate | 24 bit, 250 Hz |
| Electrodes | Ag/AgCl stickers, forehead and mastoids |
| Power | Battery only (powerbank) |
| Analysis | Python 3.10+, NumPy, SciPy, Matplotlib |
| Dashboard | FastAPI hub on the laptop, React page in the browser, everything on localhost |
| Status | Pi, PiEEG Server, code and tests validated on 31 October 2026. The PiEEG-8 itself has not been on this Pi yet, so everything the board does (noise test, first alpha) is written from PiEEG's documentation and awaits part 2 of [docs/validation.md](docs/validation.md) |

---

## Equipment

<img src="docs/images/kit.png" alt="All parts in the box" width="100%">

| # | Part | Spec | Source |
|---|---|---|---|
| ① | **Raspberry Pi 3 Model B** + 16 GB MicroSD | BCM2837, 1 GB, 2.4 GHz WiFi, set up with PiEEG Server | own |
| ② | **PiEEG-8 board** | ADS1299, 24 bit, 250 Hz, 8 ch + Ref + Bias, 2.54 mm male header | [Elecrow](https://www.elecrow.com/pieeg.html) |
| ③ | **Ag/AgCl electrode stickers**, 60 pcs | 2.6 cm foam, snap button, single use | [Somnomedics SEN010C](https://shop.somnomedics.de/en/Single-adhesive-electrode-Ag-AgCl-foam-2.6-cm-OE/SEN010C) |
| ④ | **Dupont to alligator clip cables**, 10 pcs | female 2.54 mm ↔ clip, 20 cm | [BerryBase DUPAC20](https://www.berrybase.de/en/10pin-jumper/dupont-kabel-female-krokodilklemme-trennbar-20cm?c=338) |
| ⑤ | **Dupont extension jumpers**, 2 ribbons of 40 | male to female 2.54 mm, one ribbon 20 cm and one 50 cm, peel off one per lead | [BerryBase DUPK-40-FM-20](https://www.berrybase.de/en/40pin-jumper-dupont-cable-male-female-separable/length-0-20-m) and [DUPK-40-FM-50](https://www.berrybase.de/en/40pin-jumper-dupont-cable-male-female-separable/length-0-50-m) |
| ⑥ | **Powerbank** + official Micro USB cable | 5 V, 3 A recommended by PiEEG (Raspberry Pi specifies 2.5 A for the Pi 3) | [BerryBase RPI-MUSB-1](https://www.berrybase.de/offizielles-raspberry-pi-micro-usb-kabel-rot-1-0m) |
| ⑦ | Alcohol wipes | skin prep | dm |

<p>
<img src="https://raw.githubusercontent.com/pieeg-club/PiEEG-docs/main/public/images/hardware/2026/10/pieeg8_board.jpg" alt="PiEEG-8 board" height="170">
<img src="docs/photos/raspberry-pi-3b-top.jpg" alt="The Raspberry Pi 3 Model B in this kit" height="170">
<img src="https://raw.githubusercontent.com/pieeg-club/PiEEG-docs/main/public/images/hardware/2026/10/pieeg8_on_pi.jpg" alt="PiEEG-8 mounted on a Raspberry Pi" height="170">
</p>
<sub>Left and right: PiEEG-8, photos by PiEEG (<a href="https://docs.pieeg.com/hardware/devices/pieeg-8/">official documentation</a>). Middle: the Raspberry Pi in this kit.</sub>

What each part does and why it was chosen: **[docs/equipment.md](docs/equipment.md)**

---

## Safety

> [!CAUTION]
> **Battery only.** The PiEEG-8 has **no electrical isolation**. While electrodes are on your skin, the Raspberry Pi runs from a **powerbank that is not charging**, and the laptop runs **on battery, charger unplugged**. No wall power, no HDMI and no Ethernet cable anywhere in the setup. [docs/safety.md](docs/safety.md)

> [!WARNING]
> **Pacemaker or ICD?** Used on battery as the [safety rules](docs/safety.md) say, the board sends far less than a microampere through the body, at least a hundred times below anything known to disturb a pacemaker, so ECG and EEG are fine. Read [Pacemakers and ICDs](docs/safety.md#pacemakers-and-icds) once: four things must never happen with an implant (anything on the mains while the stickers are on, lead off detection switched on, magnets near the device, the Pi on the chest). For other implanted electronics, ask that implant's clinic first.

> [!NOTE]
> PiEEG is a research and education tool, **not a medical device**. Nothing it shows is a diagnosis.

---

## Step by step

The MicroSD is already prepared ([how it was done](docs/setup-raspberry-pi.md)), and the Pi answers to `tina.local`. "You" below is whoever wears the electrodes. The researcher and the participant can be two different people, see [recording someone else](docs/recording-someone-else.md). From opening the box to the first alpha wave takes about 10 minutes. These steps follow the official [PiEEG-8 How to Start](https://docs.pieeg.com/hardware/devices/pieeg-8/setup/), adapted to this kit.

### Step 1 · Mount the board

Pi unplugged. Line the PiEEG-8 up with the 40 pin header so it sits over the Pi, then press it straight down until every pin is seated.

<img src="docs/images/assembly.png" alt="Line up, press down, done" width="100%">

<img src="https://raw.githubusercontent.com/pieeg-club/PiEEG-docs/main/public/images/hardware/2026/10/pieeg8_on_pi.jpg" alt="PiEEG-8 correctly mounted on the Raspberry Pi" width="380">

<sub>Correctly mounted. Photo: PiEEG.</sub>

### Step 2 · Place the electrodes

In every session, power goes in last and comes out first ([connection order](docs/safety.md#connection-order)).

Wipe the skin with an alcohol wipe and let it dry. Then three stickers:

| Sticker | Position | Name |
|---|---|---|
| Left forehead, lower edge just above the eyebrow, centered over the pupil | front left | **Fp1** |
| Bony bump behind the left ear | left mastoid, M1 | **Ref** |
| Bony bump behind the right ear | right mastoid, M2 | **Bias** |

PiEEG's official setup puts Ref and Bias on ear clips at the earlobes. A sticker doesn't fit an earlobe, so this kit uses the mastoids right behind them, the other standard EEG reference site.

<img src="docs/images/placement.png" alt="Electrode positions on the forehead and behind the ears" width="100%">

### Step 3 · Connect the cables

Each lead has two parts: an extension jumper (⑤) and a clip cable (④). The jumper's female end goes onto the pin, the clip cable's black female end onto the jumper's male end, and the alligator clip onto the metal snap in the middle of the sticker. Push each joint fully home.

<img src="docs/images/wiring.png" alt="Electrode header: Ref, Biasout, E8 to E1, and which sticker each clip goes to" width="100%">

| Pin on the board | Clip goes to |
|---|---|
| **E1** | left forehead (Fp1) |
| **Ref** | behind left ear |
| **Biasout** | behind right ear |
| E2 | optional: right forehead (Fp2) |
| E3 to E8 | empty |

### Step 4 · Position and power

Each lead is about 40 cm: a 20 cm jumper plus a 20 cm clip cable. The clip cables alone don't reach: measured on an adult head and shoulders model (MakeHuman), along the skin and then through the air to the pins, the paths are

| Where the Pi is | Fp1 (E1) | M1 (Ref) | M2 (Bias) |
|---|---|---|---|
| Sitting: shelf at shoulder height, just beside your left shoulder | 28 cm | 20 cm | 33 cm |
| Lying on your back: pillow, beside your left ear | 19 cm | 9 cm | 23 cm, around the front of the neck |

Behind the head doesn't work: Fp1 is about 45 cm away. Every lead should hang loose. If one pulls on its sticker, move the Pi closer or chain a second jumper onto that lead. Power goes in last: plug the Micro USB cable into **PWR IN** and into the powerbank (charged, and not plugged into the wall). The LED on the PiEEG-8 lights up.

<img src="https://raw.githubusercontent.com/pieeg-club/PiEEG-docs/main/public/images/hardware/2026/10/pieeg8_led.png" alt="The PiEEG-8 LED lights up when the board has power" width="420">

<sub>Image: PiEEG.</sub>

Wait about a minute while the Pi boots and joins the WiFi.

**Connect to the Pi from the laptop.** Open a terminal (on a Mac: <kbd>⌘</kbd> + <kbd>Space</kbd>, type `Terminal`, Enter; on Windows: PowerShell) and type:

```bash
ssh jure@tina.local
```

The first time, type `yes` to trust the Pi, then the Pi's password (nothing appears while you type it). The Pi answers with its welcome: whether the server, the page and the power are OK, the links, a session in four steps and the commands you need on the Pi. `exit` leaves. The same links work without the terminal: **[http://tina.local:8080](http://tina.local:8080)** is the kit's own page (manual, checklist, live signal), and the dashboard is step 6.

<img src="deploy/welcome-preview.png" alt="The Pi's SSH welcome: the PiEEG Home Lab title, the Athena bust and a real EEG trace in the terminal, then live status, links, a session in four steps and commands" width="640">

### Step 5 · Check the setup (optional, 10 seconds)

On the laptop, after the [code setup](#code):

```bash
uv run pieeg-check-setup --noise-test
```

Checks the whole chain in one go: WiFi, Pi, PiEEG Server, 8 channel mode, samples from the board, and PiEEG's official noise check, where the ADS1299 shorts its own inputs and measures what's left. Every line `[ok]` means the hardware is ready, whatever the stickers are doing. The noise check shorts the inputs for every program reading the stream for a few seconds, so never run it during a recording.

### Step 6 · Open the dashboard

The dashboard is the kit's graphical view. The Pi itself runs without a desktop (Raspberry Pi OS Lite, to leave its 1 GB of RAM to the server), so everything visual happens in the laptop's browser.

On the laptop (charger unplugged, same WiFi) open **[http://tina.local:1617](http://tina.local:1617)** in Safari or Chrome and click **Connect**. Then:

1. Check it shows **8 channels** (16 means the server isn't in PiEEG-8 mode, see [troubleshooting](docs/troubleshooting.md#pieeg-server)).
2. **Bandpass** is already on: PiEEG Server starts with 1 to 40 Hz, and the button shows that range. Leave it. Inside its menu, the **Enabled** button shows the current state, and clicking it switches the filter off.
3. **Notch**: open it, set **Freq** to **50**, then click **Disabled** so it turns into **Enabled**. The dashboard starts at 60 Hz, Germany runs at 50 Hz.

These filters run on the Pi and change the data for every program that reads the stream. `record.py` switches them off while it records, so recordings are raw, and back on afterwards ([why](docs/how-it-works.md#filters-on-the-server)).

<img src="https://raw.githubusercontent.com/pieeg-club/PiEEG-docs/main/public/images/hardware/2025/05/pieeg-1024x485.jpg" alt="PiEEG Server dashboard" width="100%">

<sub>PiEEG Server dashboard. Screenshot: PiEEG, <a href="https://docs.pieeg.com/hardware/devices/pieeg-8/software/">official documentation</a>. With one electrode, only channel 1 shows a real signal. Channels 2 to 8 are empty inputs and look like noise.</sub>

### Step 7 · Check the signal

Sit still, relax your face, look at one point.

| Test | What you should see on channel 1 |
|---|---|
| Sit still, eyes open | A small, restless line |
| Blink hard | A big slow spike, several times taller than the resting line |
| Look left, then right | Slow steps up and down: eye movement (EOG) |
| Clench your jaw | A burst of fast noise: muscle (EMG), not brain |
| Close your eyes, relax 20 to 30 s | A rhythm around 10 Hz and a peak at 8 to 13 Hz in the spectrum: **alpha** |

Alpha is strongest at the back of the head. On the forehead it's weaker, so give it time and watch the spectrum rather than the raw line. Full checklist: **[docs/first-test.md](docs/first-test.md)**. Something off: **[docs/troubleshooting.md](docs/troubleshooting.md)**.

> [!NOTE]
> **About the µV numbers.** PiEEG Server converts each 24 bit sample with 4.5 V / 16 777 215, about 0.268 µV per count. The ADS1299 datasheet puts full scale (+VREF / gain) at code 0x7FFFFF, so one count is 4.5 V / 8 388 607, about 0.536 µV at the gain 1 PiEEG programs. Read against the datasheet, every µV value from the server, and so every µV in this repo, is **half the true value**. Shapes, timing, frequencies and every comparison between recordings are unaffected. [Mission 5](docs/missions.md#mission-5-read-the-datasheet) is to verify this independently and report it upstream; until that's done the repo keeps PiEEG's numbers unchanged, so they stay comparable with PiEEG's own dashboard and example data.

### Step 8 · Finish

Unplug the powerbank, peel off the stickers (single use), then recharge the powerbank with nothing connected to it.

---

## Code

The Pi handles the hardware. Your Python runs on the laptop and reads the live stream over WiFi.

### Setup (once)

The code is installed with [uv](https://docs.astral.sh/uv/), which also brings the right Python (3.10 or newer) if the laptop has none.

```bash
brew install uv            # macOS. Other systems: https://docs.astral.sh/uv/getting-started/installation/
git clone https://github.com/jurecerkez-code/pieeg-home-lab.git
cd pieeg-home-lab
uv sync
```

`uv sync` installs everything into `.venv` with the exact versions in `uv.lock`, the ones the tests passed with. Every command below starts with `uv run` and is run from the `pieeg-home-lab` folder. On Windows the commands are the same in PowerShell, and `tina.local` works on Windows 10 and 11.

> [!IMPORTANT]
> The first time Python connects to the Pi, macOS asks **"Allow Python to find devices on your local network?"** Click **Allow**. Missed it? System Settings → Privacy & Security → Local Network → turn on Terminal.

### Run

```bash
uv run eeg-live-view                                           # live traces + running spectrum (channels 1 and 2)
uv run pieeg-record --seconds 60 --label eyes_open             # → recordings/*.csv + .json (add --subject sub-02 for someone else)
uv run pieeg-record --seconds 60 --label eyes_closed
uv run eeg-spectrum recordings/*eyes_open.csv recordings/*eyes_closed.csv
```

`record.py` always records the raw signal: it switches PiEEG Server's filters off while it records and back on afterwards. It writes every sample to disk as it arrives, reconnects by itself if the WiFi drops, and notes every gap and event in the `.json` sidecar. `uv run pieeg-record --help` lists the options (electrode positions, notes, more).

### Without hardware

Real recordings from PiEEG, converted to this repo's format:

```bash
uv run pieeg-example-data                                   # → recordings/example_*.csv
uv run eeg-spectrum recordings/example_*.csv
```

Or a live simulated stream:

```bash
uv run pieeg-simulate                     # Terminal tab 1: fake PiEEG (alpha, blinks, 50 Hz hum)
uv run eeg-live-view --host localhost   # Terminal tab 2 (⌘T)
```

| Command | Code | Purpose |
|---|---|---|
| `pieeg-check-setup` | [`check_setup.py`](packages/pieeg-io/src/pieeg_io/check_setup.py) | Checks laptop, WiFi, Pi, PiEEG Server and board in one go, names the first broken link |
| | [`stream.py`](packages/pieeg-io/src/pieeg_io/stream.py) | Client for the PiEEG Server WebSocket stream (`ws://tina.local:1616`), reconnects by itself |
| `eeg-live-view` | [`live_view.py`](packages/eeg/src/eeg/live_view.py) | Live bandpass filtered traces and a Welch spectrum |
| `pieeg-record` | [`record.py`](packages/pieeg-io/src/pieeg_io/record.py) | Raw recording to CSV with a JSON metadata sidecar |
| `eeg-spectrum` | [`spectrum.py`](packages/eeg/src/eeg/spectrum.py) | Power spectrum, alpha peak frequency and alpha power |
| `pieeg-example-data` | [`get_example_data.py`](packages/pieeg-io/src/pieeg_io/get_example_data.py) | Downloads PiEEG's example recordings and converts them |
| `pieeg-self-test` | [`self_test.py`](packages/pieeg-io/src/pieeg_io/self_test.py) | Board noise test (inputs shorted), PiEEG's official hardware check |
| `pieeg-simulate` | [`simulate.py`](packages/pieeg-io/src/pieeg_io/simulate.py) | Simulated PiEEG Server: same stream, same filters, answers the self test. `--signal ecg` sends a 12 lead heartbeat on all 8 channels, `--signal ecg-paced` the same heart with a pacemaker, `--signal ecg-block` a complete AV block without one |
| `python missions/mission_1_notch.py` | [`mission_1_notch.py`](missions/mission_1_notch.py) | Mission 1 with automatic PASS/FAIL check |

Stream format, CSV columns and sidecar fields: [docs/how-it-works.md](docs/how-it-works.md#data-formats-in-this-repo).

### Tests

`tests/` runs every script against the simulator: raw recordings, filters switched back on, nothing lost when the WiFi drops or the server restarts, and the ECG pipeline from the simulated heartbeat to the hub's stream. The page in the browser has no tests of its own; GitHub checks that it builds. GitHub runs them on every push (`.github/workflows/tests.yml`). Locally, from the repository root:

```bash
uv run pytest
```

Besides the scripts, the suite checks that the documents agree with each other: the pinned PiEEG Server version, the setup commands on the Pi's page against `docs/setup-raspberry-pi.md`, the Pi's name and ports, and the electrode montage. Run it before pushing a change to any of them.

---

## Dashboard

The signal live in the browser, processed by this repository's own code. This is a different page from PiEEG Server's built in dashboard at `tina.local:1617` in [step 6](#step-6--open-the-dashboard), which shows the board's signal without any of the analysis here. The start page has one card per signal. **Heart · ECG** works today; the brain (EEG) and muscle (EMG) cards are placeholders until those projects exist.

<img src="docs/images/dashboard-home.png" alt="The dashboard's start page with three cards: Heart ECG with an Open link, Brain EEG and Muscle EMG marked Coming soon" width="100%">

<img src="docs/images/dashboard-ecg.png" alt="The ECG dashboard: status lights for the hub and the PiEEG, the filtered ECG trace with nine heartbeats in eight seconds, and the raw signal below it" width="100%">

<sub>Both screenshots show the simulated heartbeat, not a recording from a person.</sub>

### Run it

Once: install [Node.js](https://nodejs.org/) (`brew install node`), then `cd apps/web && npm install`.

Three terminals, all starting in the `pieeg-home-lab` folder:

```bash
uv run pieeg-simulate --signal ecg     # 1: a simulated heartbeat on all 8 channels. Leave this out with the real PiEEG
uv run hub --pieeg-host localhost      # 2: the hub. With the real PiEEG just: uv run hub
cd apps/web && npm run dev             # 3: the page, then open http://localhost:5173
```

The two lights at the top of the ECG page say whether the page reaches the hub and whether the hub reaches the PiEEG. If one is grey, the page says what to start.

With the real board the ECG lead goes on channel 1, and the safety rule is the same as for EEG: battery only, see [docs/safety.md](docs/safety.md).

### Where the stickers go

The **Placement** tab of the ECG dashboard (`http://localhost:5173/#/ecg/placement`) shows where the ten stickers of a 12 lead ECG go in the Mason–Likar placement, where the arm and leg electrodes sit on the torso. Choose the body that is closest to yours: a woman with smaller breasts, a woman with larger breasts, or a man. Each is rendered like the head in FIG. 04, from the front, both front quarters and the left. Scroll or pinch to zoom, drag to move, and choose an electrode in the list to zoom in on it and read how to find the spot. It needs neither the hub nor the PiEEG.

With breasts, V4, V5 and V6 go under the left breast on the chest wall, and V3 stays half way between V2 and V4 even if that is on the breast. That is the usual clinical convention; the two women show it.

The list also says which input of the PiEEG-8 each sticker is meant for (RA on REF, RL on BIAS, the other eight on channels 1 to 8). The live page reads one channel only, the one set in `configs/ecg.yaml`: with this placement that is channel 1, LA against RA, which is lead I.

### All channels at once

The **Channels** tab (`http://localhost:5173/#/ecg/channels`) shows all eight inputs live, one trace each, labelled with the sticker the Placement tab puts there. Use it after the stickers are on and before you record: every channel should show the heartbeat, each in its own shape. Switch between **Filtered** (the bandpass and notch of `configs/ecg.yaml`) and **Raw**.

Above each trace are three numbers from the last 2 seconds: the **offset** of the raw signal, the **RMS** (size of the filtered signal, heartbeat and noise together) and the **hum** (the mains frequency in the raw signal). A channel whose RMS is almost zero is marked *flat*: nothing is connected, or the input is shorted. More than 50 µV of hum is marked *check contact*: press the sticker on, or clean the skin and use a fresh one. These limits are rough and set in [`ChannelsPage.tsx`](apps/web/src/projects/ecg/ChannelsPage.tsx), not taken from a standard.

The simulator puts a different lead on each channel (lead I, lead II, V1 to V6, each against RA) and gives V3 more hum than the others, so the check has something to find.

### The 12 lead monitor

The **Monitor** tab (`http://localhost:5173/#/ecg/monitor`) reads everything the eight channels allow while the stream runs. With the Placement tab's stickers every channel is one electrode against RA, so all twelve standard leads follow by arithmetic ([`ecg/leads.py`](packages/ecg/src/ecg/leads.py)). The hub computes the rest in [`ecg/monitor.py`](packages/ecg/src/ecg/monitor.py):

- **Heart rate and beats.** Beats are found in all leads together, and each one is compared with the usual one: *normal*, *early with the usual shape* (the pattern of an atrial extra beat), *different shape* (wide or early, the pattern of a ventricular extra beat) or *unclear* (mostly movement). Pauses, couplets and bigeminy are counted.
- **HRV** from normal-to-normal beats only: SDNN, RMSSD, pNN50, the Poincaré plot, and after 2 minutes LF, HF and the spectrum.
- **Breathing from the ECG**, without a belt: the heart rate, the size of the QRS and its direction all swing with each breath. A pacer (5.5 to 7 per minute) and a *resonance* number show how smoothly the heart rate follows slow breathing.
- **Stress and calm**: the last minute against your own baseline. Heart rate up and RMSSD down means more activated. The baseline is a resting check, or the first calm 3 minutes of the session. Notes say when breathing, movement or extra beats make the score unreliable. LF/HF is shown, but not used as a stress index ([`ecg/state.py`](packages/ecg/src/ecg/state.py) says why).
- **The 12 lead ECG**: the median beat of the last 20 seconds on ECG paper, with PR, QRS, QT, QTc (Fridericia and Bazett), the P, QRS and T axes, and every wave in every lead ([`ecg/morphology.py`](packages/ecg/src/ecg/morphology.py)).
- **What a doctor would look at**: a systematic reading in plain words, with textbook limits for adults: rate, rhythm, PR, QRS width, axis, voltage, Q waves, R wave progression, ST, T and QTc. It also notices swapped arm stickers ([`ecg/findings.py`](packages/ecg/src/ecg/findings.py)).
- **Guided tests**, run in the hub so they continue with the page closed: a 3 minute **resting check** (lying right after waking gives the most meaningful day-to-day HRV trend, and the result becomes the stress baseline), a **stand-up test** (heart rate rise and the 30:15 ratio) and **heart rate recovery** after exercise. Results are kept in `recordings/ecg/checks/history.jsonl`, and the resting checks are drawn over the days.

None of this is a diagnosis. Home stickers move, the torso placement changes the limb leads, and the filters change small waves. With chest pain, fainting or a racing heart that does not stop, call a doctor, not this page. With the simulator the page shows a PR interval of about 210 ms: the simulator draws its P wave that early.

### With a pacemaker

A paced heart reads differently: paced beats come at the device's interval, are wide by nature, and move the ST segment and the T wave by themselves. Read as an ordinary ECG, they would give an HRV near zero, a stress score of "much more activated", a bundle branch block, ST and long QT checks, and every own beat counted as an extra beat. The ECG tabs read them for what they are ([`ecg/pacing.py`](packages/ecg/src/ecg/pacing.py)):

- **Detection.** Over a few minutes the monitor collects the evidence: a rate the heart never goes below and sits on exactly (the lower rate), whether the P waves (found on their own, with every beat's QRS and T taken away) drift through the beats, follow them at a fixed delay, or are missing over a fibrillating baseline, the width and direction of the paced QRS (which says where the lead paces: left bundle, His bundle or the tip of the right ventricle), rate response, and pacing spikes. Timing alone is never enough: some healthy hearts beat very evenly. Every beat gets one more label, **P** (paced) or **F** (fusion: an own beat and a paced one meet).
- **Your details.** When the ECG looks paced, every ECG tab asks once: *Do you have one?* The **Pacemaker** button in the header opens the form at any time: chambers, lead position, lower and upper rate, rate response, mode, AV delay, the reason, ICD. Everything is optional, and values found in your ECG are filled in and marked *from your ECG*. What you enter wins over what the ECG suggests. It is kept in `recordings/ecg/pacemaker.json` and saved with every recording.
- **Every number, read for pacing.** HRV and the stress score use your own beats only, and switch off with a note when the pacemaker sets most of the rhythm. Breathing is read from the QRS alone, resonance and the pacer are hidden. The guided tests say when a result is the device's programming (a fixed rate, or rate response) rather than you. The heart rate is judged against your lower rate, and a pause longer than the device allows gets its own note. Wide QRS, axis, Q waves, ST, T and QTc are not judged on paced beats, but still are on your own beats. A new **Pacing** section says how much is paced, how the atria and the ventricles relate, and where the lead paces. The Monitor shows one average beat per kind of beat, the Vector tab one set of loops each, and the Heart tab draws the lead and starts the activation at its tip.
- **With a complete AV block, from the P waves.** The block keeps the sinus node from the ventricles, not from the nervous system: it still speeds up with stress, slows with the breath and rises with fever. With a device that paces only the ventricles, the monitor reads heart rate, HRV, the stress score and its baseline, resonance and the guided tests from the distances between P waves instead ([`ecg/atria.py`](packages/ecg/src/ecg/atria.py)). Each P wave is lined up with the average one, to about 2 ms. About a third of them fall on a paced QRS and can't be seen, so HRV looks back 90 s instead of 60. When too few P waves in a row are visible for RMSSD, the score uses the sinus rate alone and says so. Not used with a slow sinus node or atrial fibrillation (the P waves don't show the nervous system there), or when the device follows the atria (the beats already do).
- **Without a pacemaker**, atria and ventricles that beat independently at a slow rate are the pattern of a complete AV block: a **check** finding that says to see a doctor.

The hub also asks PiEEG Server for the ADS1299's lead off registers and warns if lead off detection is on while a pacemaker profile exists. PiEEG Server 0.49.0 is not known to answer that request; the page then says it could not check. Read [Pacemakers and ICDs](docs/safety.md#pacemakers-and-icds) once: the four never-do things matter more than anything on these pages. Try it with `uv run pieeg-simulate --signal ecg-paced --site rv` (see `--help` for the modes).

### Recording all channels

The Channels tab also records. Type a label, press **Record all channels**, and press **Stop** when you are done. The hub saves all eight channels, unfiltered, while the live view keeps running, so you can watch the signal you are recording. The list below the button shows every recording, and **CSV** downloads one with the same columns as `pieeg-record`: `t` (the Pi's clock), `n` (sample number), `ch1` to `ch8` in microvolts.

The files stay on your laptop, in `recordings/ecg/` of the folder you started the hub in:

| File | Contents |
|---|---|
| `<date>_<time>_free_<label>.f32` | every sample, 8 channels as 32 bit floats: `numpy.fromfile(path, "<f4").reshape(-1, 8)` |
| `<date>_<time>_free_<label>.json` | when, how long, the sticker on each input (LA, LL, V1 to V6, RA on REF, RL on BIAS), and where samples were lost |

Eight channels take about 30 MB per hour. A recording runs until you stop it, at most 24 hours. If the hub is closed or the laptop sleeps, everything up to that moment is kept and the recording is marked *incomplete* or *interrupted*. Only one recording runs at a time.

### How it fits together

```
PiEEG Server on the Pi          ws://tina.local:1616, raw samples at 250 Hz
        │
        ▼
hub on the laptop               reads the stream, runs the ECG pipeline
        │                       ws://localhost:8000/stream/ecg, /stream/channels  and  /status
        ▼
page in the browser             http://localhost:5173
```

| Part | Code | What it does |
|---|---|---|
| Stream client | [`packages/pieeg-io`](packages/pieeg-io/src/pieeg_io/stream.py) | Reads PiEEG Server, reconnects by itself |
| Filters | [`packages/biosignal`](packages/biosignal/src/biosignal/filters.py) | Bandpass and notch that give the same result on a live stream and on a recording. Shared by every project |
| ECG pipeline | [`packages/ecg`](packages/ecg/src/ecg/pipeline.py) | Picks the ECG channel, removes breathing drift and mains hum. Beat detection, heart rate variability and stress measures go here next |
| Hub | [`apps/hub`](apps/hub/src/hub/main.py) | Runs the pipeline on every batch of new samples and sends the result to the page, 25 times per second |
| Page | [`apps/web`](apps/web/src/projects/ecg/EcgPage.tsx) | Draws the filtered and the raw trace |

Like `record.py`, the hub switches PiEEG Server's filters off while it runs and back on when it stops, so the pipeline always starts from the raw signal.

### Settings

[`configs/ecg.yaml`](configs/ecg.yaml) holds the channel, the bandpass and the notch frequency. Change it and restart the hub. A misspelled setting stops the hub with a message that names it.

### Adding a dashboard

1. A package in `packages/<signal>/` with its pipeline, built from the shared filters, and a settings file in `configs/`.
2. A stream in the hub next to `/stream/ecg`.
3. A page in `apps/web/src/projects/<signal>/`, and its `page` set in [`apps/web/src/projects/index.ts`](apps/web/src/projects/index.ts). The card on the start page then opens it instead of showing "Coming soon".

---

## Missions

| # | Mission | Done when |
|---|---|---|
| 0 | **Real data first** | Your detector finds 10 chews and 10 blinks in PiEEG's example file |
| 1 | **Kill the 50 Hz hum** | `mission_1_notch.py` prints PASS twice on PiEEG's `example_dry.csv` |
| 2 | **Find your alpha peak** | Individual alpha frequency to 0.5 Hz, eyes open vs closed |
| 4 | **More channels on bare skin** | 4 channels incl. eye corners, a left/right eye movement plot |
| 5 | **Read the datasheet** | Every step from 3 raw bytes to one µV value explained |

Details and hints: **[docs/missions.md](docs/missions.md)**. Results, with the recording and plot behind each one: **[docs/lab-notebook.md](docs/lab-notebook.md)**

---

## Repository structure

```
pieeg-home-lab/
├── README.md
├── CITATION.cff
├── LICENSE
├── pyproject.toml           the uv workspace: every package below, installed by `uv sync`
├── uv.lock                  exact tested versions
├── packages/                Python libraries, shared by all projects
│   ├── pieeg-io/            the stream and its recordings
│   │   └── src/pieeg_io/    stream.py, record.py, recording.py, simulate.py,
│   │                        check_setup.py, self_test.py, get_example_data.py
│   ├── biosignal/           signal types and filters that work live and on recordings
│   ├── eeg/                 live_view.py, spectrum.py
│   └── ecg/                 the ECG pipeline and its settings
├── apps/
│   ├── hub/                 runs the pipelines on the live stream, serves the dashboard
│   └── web/                 the dashboard in the browser (React)
│       └── src/
│           ├── Home.tsx     the start page, one card per dashboard
│           ├── projects/    index.ts lists the dashboards, one folder per dashboard (ecg/)
│           ├── components/  the live trace and the small waveforms on the cards
│           └── lib/         the connection to the hub
├── configs/                 pipeline settings, one YAML per pipeline
├── missions/                mission_1_notch.py
├── tests/                   pytest suite, runs against the simulator
├── .github/workflows/       runs the tests on every push
├── page/                    the kit's page on the Pi (port 8080), its drawings and the script that renders them
├── deploy/                  how the page and the SSH welcome are installed on the Pi
└── docs/
    ├── equipment.md         every part, specs, why
    ├── how-it-works.md      signal chain, pins, data formats, sources
    ├── first-test.md        detailed first session
    ├── recording-someone-else.md
    ├── setup-raspberry-pi.md
    ├── safety.md
    ├── validation.md        what was checked on this kit's hardware
    ├── lab-notebook.md      sessions and mission results, with the recordings behind them
    ├── missions.md
    ├── troubleshooting.md
    ├── figures/             make_figures.py: draws every figure from its sources
    ├── images/              figures, SVG + PNG
    └── photos/              photos of this kit
```

---

## References and citation

- PiEEG-8 documentation: [docs.pieeg.com](https://docs.pieeg.com/hardware/devices/pieeg-8/)
- PiEEG Python SDK: [github.com/pieeg-club/PiEEG-8](https://github.com/pieeg-club/PiEEG-8) · PiEEG Server: [github.com/pieeg-club/PiEEG-server](https://github.com/pieeg-club/PiEEG-server)
- ADS1299 datasheet: [Texas Instruments](https://www.ti.com/lit/ds/symlink/ads1299.pdf)

If you use the PiEEG hardware in research, cite:

```
I. Rakhmatulin, M. Zhanikeev, A. Parfenov. Raspberry PI Shield – for measure EEG (PIEEG). 2021 5th International
Conference on Electrical, Electronics, Communication, Computer Technologies and Optimization
Techniques (ICEECCOT), pp. 410–413. DOI: 10.1109/ICEECCOT52851.2021.9707969
```

This repository: Valentina Vidović, see [CITATION.cff](CITATION.cff). Code is MIT licensed. Images marked "PiEEG" belong to PiEEG and are shown from their repositories with credit. The bust of Athena in the hero is an AI generated illustration, recolored for this repo; the EEG trace next to it is real data from PiEEG's published example recordings. Every figure is drawn by [`docs/figures/make_figures.py`](docs/figures/README.md) from documented sources: the Raspberry Pi's official mechanical drawing, MNE-Python's standard 10-20 montage, PiEEG's documentation and PiEEG Server. This is an unofficial starter kit, not affiliated with PiEEG.

