# Programmable Electronic Load and Power Analyzer for Battery Testing

Part 2 of this repo. Part 1 ([`../laptop-pack-analysis`](../laptop-pack-analysis)) found a weak cell with only the laptop's own sensors;
this part designs the bench instrument that test needed: a constant-current / constant-power DC electronic load (up to about 20 V, 3 A, 50 W)
that runs HPPC pulse tests, plus its controller firmware.

## What is real and what is design (honest)
Hardware used: a Freenove ESP32-S3-WROOM board (FNK0085) with camera, USB-C cable, 1 GB microSD. No MOSFETs, op-amps, shunts or meters.
- **Design + simulation (ngspice, KiCad):** the analog load stage, aux buck, input EMI filter, protection. Not built or ordered.
- **Real hardware:** ESP32-S3 controller firmware (C, ESP-IDF): control loop running against an on-chip plant model fitted from Part 1 data,
  HPPC sequencer, CAN (TWAI) self-test, SPI microSD logging, I2C (camera SCCB) bus check, USB data link; ESP32-S3 power budget measured with the laptop's EC current reading.

## Results so far
### 1. Constant-current loop (`sim/cc_loop.py`, figure 01, `reports/cc_loop.json`)
Op-amp (10 MHz GBW model) → Rg → N-MOSFET (Vth 3 V, Ciss 2.4 nF, Crss 250 pF) → 0.1 Ω low-side shunt; DAC setpoint through a 10:1 divider (0–3.3 V → 0–3.3 A).
DUT = the Part 1 pack as a 2-RC model (OCV 14.9 V, R0 0.17 Ω, R1 0.04 Ω) plus 1 µH of lead inductance. Loop gain by Middlebrook voltage injection.

| Design | Crossover | Phase margin | 0.5 → 2.5 A step |
|---|---|---|---|
| Op-amp straight to the gate (Rg 10 Ω, no feedback network) | 2.3 MHz | **−79°** | oscillates (~1.4 MHz resonance of the lead inductance with the MOSFET capacitance) |
| Rin 10 kΩ + Cf 220 pF integrator, Rg 100 Ω, RC snubber (10 nF + 1 Ω/1 µF) at the drain | **32.6 kHz** | **88°** | rise 7.8 µs, settles to 2 % in 15.4 µs, no overshoot, final 2.4996 A |

Cf sweep (2.2 nF → 22 pF): crossover 3.3 → 279 kHz; below 100 pF the large-signal step overshoots 3–23 % even though small-signal margin stays above 60°, so 220 pF was chosen.
HPPC pulses are 10 s long, so a 15 µs settle is far more than enough; the margin is spent on robustness (corners and Monte Carlo come next).

### 2. Worst-case stability (`sim/corners.py`, figure 02, `reports/corners.json`)
Varied together: lead inductance 0.2–5 µH, DUT 10–20 V and 0.05–0.6 Ω, set current 0.1–3 A, MOSFET Ciss/Crss ±30 %, op-amp GBW 5–15 MHz, Cf ±10 %, Rin and shunt ±1 %.
Pass rule: phase margin ≥ 45° and gain margin ≥ 10 dB.

| Run | Points | Min phase margin | Min gain margin | Crossover range | Fails |
|---|---|---|---|---|---|
| All 2⁶ corners | 64 | **82.8°** (5 µH, 20 V, 0.6 Ω, 3 A, 5 MHz op-amp) | 36.3 dB | 12.4–43.0 kHz | 0 |
| Monte Carlo | 300 | **84.4°** | 40.7 dB | 12.4–42.8 kHz | 0 |

Simulation note: with a hard output clamp the op-amp model let ngspice settle on a false DC point (MOSFET "off", no DUT current) whenever the DUT was at or below the clamp voltage, which showed up as 8 NaN "fails" at 10 V.
A smooth (tanh) output limit plus a `.nodeset` near the real bias point fixed it; all 8 points then solved normally (e.g. 10 V, 3 A: gate 3.83 V, 3.00 A).

### 3. Firmware on the real ESP32-S3 (`firmware/eload_ctrl`, ESP-IDF v5.4.1, `reports/firmware_run_v0.2.json`)
Board: ESP32-S3 rev v0.2, 2 cores, 8 MB flash, 8 MB PSRAM (N8R8). Self-tests 3/3 pass.

| Test | Result |
|---|---|
| CAN (TWAI) internal loopback, one GPIO as TX + RX, no transceiver | **200/200 frames** at 500 kbit/s, 242.9 µs per 8-byte frame round trip, 0 TX/RX/bus errors |
| Camera over SCCB (I2C), 20 MHz XCLK from LEDC | bus scan finds 0x3C, chip ID 0x3660 = **OV3660** |
| microSD, SDMMC 1-bit at 20 MHz | 960 MB card; 1 MiB write **1,480 KB/s**, read 1,009 KB/s, 0 verify errors; HPPC log written to `/sd/HPPC.CSV` |
| 1 kHz constant-power loop (hardware timer → task notify, core 1), 20 W set | period 1000 µs, **no jitter visible at the 1 µs timer resolution** over 9,799 ticks; execution **22 µs** per tick; power RMS error 5.0 mW |
| HPPC on the 4S pack model (10 ms steps, 421× real time) | 9 pulses from 100 % in 24 s wall time; firmware R estimates within **0.67 %** (100 ms) and **2.2 %** (10 s) of the model truth |

**Optimisation found by measuring:** v0.1 took **176 µs** per tick. The cost was `esp_random()` (8 calls per tick for simulated sensor noise; the hardware RNG throttles reads when the radio is off).
A seeded xorshift32 cut it to **22 µs** (8×) and the HPPC run from 108× to 421× real time.

HPPC pulses (firmware estimate / model truth, mΩ; 2.0 A pulse):

| Nominal SOC | Rest V | R 100 ms | R 10 s | Cell 3 vs best cell (rest) |
|---|---|---|---|---|
| 100 % | 17.52 V | 210.3 / 209.6 | 312.3 / 305.7 | 4.316 V vs 4.336 V |
| 90 % | 16.95 V | 209.3 / 209.6 | 309.5 / 305.7 | 4.162 V vs 4.199 V |
| 79 % | 16.37 V | 210.7 / 209.6 | 309.6 / 305.7 | 4.003 V vs 4.060 V |
| 68 % | 15.79 V | 209.5 / 209.6 | 309.1 / 305.7 | 3.844 V vs 3.918 V |
| 58 % | 15.33 V | 211.0 / 209.6 | 305.6 / 305.7 | 3.738 V vs 3.803 V |
| 48 % | 15.00 V | 208.6 / 209.6 | 306.3 / 305.7 | 3.656 V vs 3.719 V |
| 37 % | 14.75 V | 214.3 / 213.6 | 312.0 / 311.1 | 3.606 V vs 3.652 V |
| 27 % | 14.64 V | 236.6 / 235.7 | 341.2 / 340.6 | 3.569 V vs 3.623 V |
| 17 % | 14.34 V | 261.7 / 262.0 | 379.4 / 375.4 | 3.391 V vs 3.577 V |

The run stopped during the 17 % → 7 % step when **cell 3 hit the 3.0 V protection cutoff while cells 1, 2 and 4 still held 12.3 %**, the Part 1 failure.
Honest limit: cell 3's −12 % capacity is an assumption chosen to match Part 1, so this shows the instrument and firmware reproduce the behaviour, not an independent measurement of the capacity.
Pack voltage alone shows the problem only as a resistance rise at the end (210 → 262 mΩ), which is why per-cell taps (or the gauge's cell readings, as in Part 1) are needed.

## Run
```
pixi run python sim/cc_loop.py    # CC loop stability + step -> figures/01, reports/cc_loop.json
pixi run python sim/corners.py    # corners + Monte Carlo     -> figures/02, reports/corners.json
cd firmware/eload_ctrl && idf.py set-target esp32s3 && idf.py build flash monitor   # ESP-IDF v5.4.1
```

## Next
MOSFET SOA + heatsink model, aux buck with CISPR 25 conducted-EMI filter, KiCad schematic + PCB.
