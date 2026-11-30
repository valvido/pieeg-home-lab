# Safety

The PiEEG-8 connects your skin directly to the electronics and has **no isolation circuitry**. It's safe as long as nothing in the chain touches mains power. These rules follow the official [PiEEG-8 safety page](https://docs.pieeg.com/hardware/devices/pieeg-8/safety/).

## Rules

1. **Battery only.** The Raspberry Pi and the PiEEG-8 run from the powerbank while electrodes are on a person.
2. **Don't charge the powerbank during a session.** A powerbank that's plugged into the wall while powering the Pi is a mains connection. Charge it before, never during.
3. **No cable to anything on the mains.** No wall charger, no HDMI to a TV or monitor, no USB to a plugged in computer, and **no Ethernet cable** (the Pi 3 has a network port, leave it empty).
4. **Laptop on battery, WiFi only.** Unplug the laptop's charger before the electrodes go on. The laptop never gets a cable to the Pi.
5. **Not a medical device.** Learning and research only. No diagnosis, monitoring or treatment of anything. PiEEG: the board "has not been certified by any regulator for use with the human body".
6. **Pacemakers and ICDs.** Used under rules 1 to 4, the board sends far less than a microampere through the body, at least a hundred times less than the smallest current known to disturb a pacemaker. ECG and EEG are fine with a pacemaker or an ICD (a defibrillator) under these rules. Read [Pacemakers and ICDs](#pacemakers-and-icds) once: it explains why, and lists the four things that must never happen with an implant. For other implanted electronics (neurostimulators, insulin pumps, cochlear implants) this hasn't been worked out: ask that implant's clinic first.
7. **Skin.** Clean, intact skin only. Stop if a sticker itches or burns.
8. **Bare board.** The PiEEG-8 has no case. Hold it by the edges, touch something metal first to discharge static, keep drinks away. Check the cables before each session.

## Connection order

Power goes on last and comes off first, so nobody handles the pins of a powered board.

| Start | Finish |
|---|---|
| 1. Pi unplugged, PiEEG-8 seated on the Pi | 1. Unplug the powerbank |
| 2. Stickers on the skin, cables on the board's pins, clips on the stickers | 2. Clips off, stickers off |
| 3. Powerbank into **PWR IN**, last | 3. Recharge the powerbank, with nothing connected to it |

> [!IMPORTANT]
> **Stop the session if** a sticker itches, burns or tingles, the participant feels anything unusual or wants to stop, anything in the setup ends up connected to mains power, the board or powerbank gets hot or smells, or a cable is damaged. Stopping means: unplug the powerbank first, then remove the clips.

## Safe and unsafe setups

| Setup | With electrodes on |
|---|---|
| Pi + PiEEG-8 on a charged powerbank, laptop on battery over WiFi | ✅ Safe |
| Powerbank plugged into the wall while powering the Pi | ❌ Never |
| Pi on its wall power supply | ❌ Never |
| HDMI to a TV or monitor on a wall socket | ❌ Never |
| Ethernet or USB cable to a mains powered device | ❌ Never |
| Laptop charging while connected over WiFi | ❌ Unplug the charger first |

## Why

A wall power supply, a charging laptop or a charging powerbank can, if it develops a fault, put mains voltage on its low voltage side. With electrodes on the skin that path would go through you. A battery that isn't charging can't do that. As a bonus, battery operation also removes most of the 50 Hz hum.

## What the Bias electrode does

Facts from the register values PiEEG Server writes to the ADS1299 ([hardware.py](https://github.com/pieeg-club/PiEEG-server/blob/9bf350310bb492e1373edfe5b0714857f1fe04e9/pieeg_server/hardware.py), the version this kit installs), read with the [ADS1299 datasheet](https://www.ti.com/lit/ds/symlink/ads1299.pdf):

| Register | Value | Meaning |
|---|---|---|
| CONFIG3 | `0xFF` | Bias amplifier powered, its reference generated inside the chip at (AVDD + AVSS) / 2, the middle of the analog supply |
| BIAS_SENSP, BIAS_SENSN | `0x00` | No channel is fed into the bias amplifier, so it holds that fixed voltage instead of following the measured signals |
| LOFF_SENSP, LOFF_SENSN | `0x00` | Lead off detection off: no test current is sent through any electrode |
| CONFIG4 | `0x00` | Lead off comparators off |

So the Bias electrode connects the body to a fixed voltage driven by an amplifier, a common design in EEG amplifiers. Current only flows from it if the body has a second path to a different voltage, and with everything on battery there is none. PiEEG's [specification](https://docs.pieeg.com/hardware/devices/pieeg-8/specification/) and safety pages give no leakage current figure; what this means for a pacemaker is worked out below.

## Pacemakers and ICDs

### What disturbs one

A pacemaker or ICD listens for the heart's own signal through its lead. The realistic way to disturb it from outside is 50 Hz mains current flowing through the chest, which it can mistake for heartbeats. Measured in patients:

| How the device listens | Current through the body that disturbed it |
|---|---|
| Unipolar (between the lead tip and the device's case) | 27 to 250 µA, below what you can feel |
| Bipolar (between two contacts close together on the lead, usual today) | Only above about 170 µA |

Disturbed, a pacemaker does one of two things. It either stops pacing because it thinks the heart beats on its own (inhibition), or it notices the noise and paces at a fixed rate (noise reversion, the built-in protection). Inhibition is the dangerous one for someone who depends on the pacemaker, for example after a complete AV block. An ICD listens about ten times more sensitively than a pacemaker, so it can also mistake mains current for an arrhythmia and shock: this has happened with leaking pool pumps and showers.

### What this board does

- It runs on 5 V from a battery and floats: nothing in the system is connected to earth or the mains.
- The inputs draw picoamperes. The Bias electrode holds the body at a fixed DC voltage, and with no second path no current flows through it beyond nanoamperes. A pacemaker's sensing ignores DC.
- It can't make 50 Hz: there is nothing but the battery.
- Lead off detection is off (the registers above), so no test current goes through the electrodes.

That is well under 1 µA, at least a hundred times below the lowest threshold above, and a thousand times below the bipolar one. Under rules 1 to 4 the board can't realistically disturb a pacemaker.

### Never, with a pacemaker or an ICD

1. **Anything on the mains while the stickers are on.** Rules 1 to 4 already forbid it for everyone. It matters more here: a wall charger may leak up to 250 µA even when it works correctly, and with stickers on the chest that current crosses the heart the moment you touch something earthed (a radiator, a metal sink, a laptop on its charger). That is exactly the range in the table.
2. **Lead off detection switched on.** The ADS1299 can send a test current of up to 24 µA through the electrodes, at 7.8 or 31.2 Hz, in the band a pacemaker listens to. This kit's PiEEG Server leaves it off (LOFF_SENSP, LOFF_SENSN and CONFIG4 at `0x00`). Don't change those registers or install a server version that sets them.
3. **Magnets near the device.** A magnetic powerbank (MagSafe style), magnetic clips or a speaker closer than 15 cm puts a pacemaker into magnet mode (pacing at a fixed rate) and pauses an ICD's shock therapy. Keep them away from the chest.
4. **The Pi on the chest.** Its WiFi is weaker than a phone's; keep it at least 15 cm from the device, as with a phone. On a shelf or a table it is far enough.

### Worth knowing from your device clinic

Whether you depend on the pacemaker, whether it listens bipolar (likely with a modern lead) and whether noise reversion is on. None of it changes the four points above, but it tells you how much margin you have.

PiEEG's own safety page asks for a physician's approval before use with an implant. This section is this kit's analysis of the hardware and of published measurements, not a certification of the board.

Sources: [ADS1299 datasheet](https://www.ti.com/lit/ds/symlink/ads1299.pdf) · [Astridge et al. 1993, dual chamber pacemakers and 50 Hz](https://onlinelibrary.wiley.com/doi/10.1111/j.1540-8159.1993.tb00990.x) · [Kaye et al. 1988, 50 Hz and implanted pacemakers](https://onlinelibrary.wiley.com/doi/abs/10.1111/j.1540-8159.1988.tb03944.x) · [50 Hz AC and inhibition of unipolar pacemakers](https://pubmed.ncbi.nlm.nih.gov/2099525/) · [unipolar against bipolar at 50 Hz](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC5590432/) · [ICD shocks at a swimming pool](https://academic.oup.com/europace/article/16/8/1124/548204) · [ICD shock in a shower](https://doi.org/10.1023%2fA%3a1009834100540)

Official pages: [PiEEG-8 safety](https://docs.pieeg.com/hardware/devices/pieeg-8/safety/) · [liability notice](https://pieeg.com/liability/)
