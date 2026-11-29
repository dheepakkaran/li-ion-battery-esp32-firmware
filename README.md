# Li-ion Battery Failure Analysis and ESP32 Embedded Test Firmware

A replacement 4S Li-ion pack kept shutting my laptop down without warning (12 of 16 sessions).
This repo finds the root cause from the data the laptop already has, then designs the bench
instrument and the ESP32-S3 firmware that a proper battery test needs.

![cells followed down a discharge](laptop-pack-analysis/figures/07_cells.png)

## Results

| | |
|---|---|
| Root cause | **Cell 3 of 4 is weak**: 95 mV below the others at 44 %, **380 mV** below at 12 %; it trips the pack protection while the pack average still reads 3.47 V per cell |
| How it was found | 1 Hz sysfs logger, voltage-guarded load-pulse tests at six charge levels, a 2-RC battery model, and per-cell voltages decoded from embedded-controller RAM |
| Fix | UPower drop-in that warns at 25 % and suspends at 12 % ([`config/90-weak-cell.conf`](laptop-pack-analysis/config/90-weak-cell.conf)); the real fix is a new pack |
| ESP32-S3 firmware | 1 kHz constant-power control loop, **22 µs** per tick (8× faster after replacing the hardware RNG with xorshift32), HPPC sequencer, CAN (TWAI) and I2C self-checks, microSD logging |
| Firmware vs battery model | HPPC resistance estimates within **0.67 %** (100 ms) and **2.2 %** (10 s) of the model truth; reproduces the cell-3 cutoff |
| Load stage (ngspice) | Constant-current loop: 88° phase margin; **0 fails** across 64 corners + 300 Monte Carlo runs (min 82.8°) |

## Layout

| Folder | What |
|---|---|
| [`laptop-pack-analysis/`](laptop-pack-analysis) | Part 1, Python: forensics from existing logs, logger, load pulses, 2-RC fit, RAPL power tree, per-cell voltages, root cause and fix |
| [`esp32-test-firmware/`](esp32-test-firmware) | Part 2: ESP32-S3 firmware in C (ESP-IDF), plus ngspice simulation of the electronic-load analog stage |

## Honest limits

- The electronic-load analog stage is a design and simulation only (ngspice); it is not built.
- The firmware runs on a real ESP32-S3, but against a Li-ion pack model running on the chip,
  fitted to the laptop readings from Part 1. Cell 3's lower capacity in that model is an
  assumption chosen to match Part 1.
- Next milestone: the KiCad board.
