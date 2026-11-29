# Laptop Battery Failure Investigation and Power Characterization

A third-party replacement battery in a 2019 Lenovo IdeaPad C340-14IWL keeps killing the laptop without warning.
This part finds out why, using only the logs and sensors the laptop already has (no bench instruments).

**Result:** cell 3 of the 4-cell series pack is weak. It sits 380 mV below the other cells at 12 % and trips the pack protection while the pack average still looks healthy.

## The device
| Item | Value (sysfs/upower, 2026-11-25) |
|---|---|
| Laptop | Lenovo IdeaPad C340-14IWL (81N4), BIOS 08/28/2019, i7-8565U + MX230 |
| Battery | third-party replacement, Li-ion 4S |
| Capacity | design 50 Wh, full 41.24 Wh = **82.5 %** after **77 cycles** (about 7 months) |
| Charge limit | conservation mode supported, OFF |

## Step 1 results: forensics from logs the laptop already keeps (`src/forensics.py`)
Data: 7 days of upower history (about 30 s samples, 2026-11-18 → 11-25, 7,077 merged rows) + systemd journal boot list since the OS install (2026-10-26).

| Finding | Number |
|---|---|
| Sessions that ended with no shutdown in the journal | **12 of 16** boots |
| The 3 deaths inside the upower window | shown **5–6 %**, load **5.4–7.6 W**, pack **13.87–14.01 V = 3.47–3.50 V per cell** (average of 4) |
| Sudden gauge jump | 10 % → 6 % in 163 s (2026-11-24, just before a death) |
| Gauge energy check (power integrated ÷ (Δ% × 41.24 Wh)) | runs ending ≤ 20 %: 0.88–1.00; runs ending > 40 %: 0.99–1.14 → the bottom of the scale holds less energy than the gauge thinks |
| Charging stages (4 full runs) | CC about **25.5 W** → CV starts at **85–86 %**, **4.38 V/cell**; CV taper 41–45 min; peak charge voltage 4.40 V/cell (4.4 V-class cells) |
| Highest logged draw | 30.7 W |

![timeline](figures/01_timeline.png)
![voltage vs percent](figures/02_voltage_vs_percent.png)
![last 30 min](figures/03_last_30_min.png)
![charging](figures/04_charging_power.png)
![resistance](figures/05_resistance_vs_soc.png)
![pulses](figures/06_pulses.png)
![cells](figures/07_cells.png)

**Reading:** the pack dies at an average 3.47 V per cell under a light load, well above the usual 3.0 V cell cutoff.
Two explanations fit so far: (1) one weak cell reaches its protection cutoff while the 4-cell average still looks healthy;
(2) the gauge's capacity table is wrong at the low end (the energy check and the 10 → 6 % jump point this way). Steps 2–4 separate them.

**Limits (honest):** upower's power and voltage come from the pack's own gauge, so the "measured" energy is not an
independent shunt measurement; 30 s sampling misses short sags; per-cell voltages are not visible; the 9 earlier deaths are older than the upower history.

## Steps 2–4 so far (`src/logger.py`, `src/pulse.py`, `src/pulse_analysis.py`, `src/ecm.py`)
- **Gauge power is a moving average.** At a CPU load step the pack voltage moves within 3 s, but `power_now` creeps up for a minute.
  A first-order filter fits it with **τ = 63.8 s** (RMSE 0.11 W). True load power is reconstructed from that fit (27.8 W, not the 21.2 W the gauge showed at the end of the 60 s load).
  Without this correction the resistance comes out at 3,031 mΩ (wrong). Gauge refresh is about every 2–3 s.
- **First pulse, 63 % (3.89 V/cell rest):** current step 1.02 A → pack resistance 171 mΩ fast (3–7 s), 238 mΩ at the load-off step, 356 mΩ after 60 s (polarisation).
  CPU package 50 → 83 °C in 60 s, clock 2.3 GHz falling to 2.0 GHz near the end.
- **2-RC model, 63 %:** fit RMSE 27.8 mV; held-out 150 s recovery predicted with **73.6 mV RMSE vs 260.9 mV** for "voltage stays put".
  The 2–3 s gauge refresh cannot split R0 from the fast RC (τ1 sits on its 1 s bound), so only R0 + R1 = 213 mΩ is reported as one number.
- **MX230 is never powered off:** `/proc/driver/nvidia/gpus/*/power` says "Runtime D3 status: Disabled by default" (Pascal has no runtime D3), so on-demand mode leaves it idle but powered.
- **All pulses so far** (`reports/pulses.json`, `reports/ecm.json`, figures 05–06):

| Shown % | Rest V/cell | True load | ΔI | R fast (3–7 s) | R at load off | R after 60 s | CPU clock under load | Package temp end | 2-RC held-out RMSE (naive) |
|---|---|---|---|---|---|---|---|---|---|
| 63 | 3.89 | 27.8 W | 1.02 A | 171 mΩ | 238 mΩ | 356 mΩ | 2.3 → 2.0 GHz | 83 °C | 73.6 mV (260.9) |
| 50 | 3.78 | 27.2 W | 1.01 A | 219 | 279 | 380 | ~2.3 GHz | 82 °C | 56.6 (276.1) |
| 35 | 3.68 | 28.7 W | 1.23 A | 225 | 225 | 319 | ~2.3 GHz | 90 °C | 62.3 (285.7) |
| 19 | 3.66 | 12.2 W | 0.24 A | **318** | **334** | **562** | **~0.98 GHz cap** | 47 °C | 80.7 (53.9, model loses) |

  Resistance rises at 19 % (fast +41 %, 60 s +76 % vs 35 %), the first sign of the low-end weakness, **but** the current step was only 0.24 A,
  so the 19 % numbers have a low signal-to-noise ratio (about ±15 %) and the 2-RC fit there is worse than the naive baseline. The 15 % pulse and a full-current repeat are needed.
- **Low battery = CPU capped at about 1 GHz.** At 19 % the same full-CPU load ran at about 980 MHz instead of 2.3 GHz, drawing 12 W instead of 28 W.
  GNOME's `power-saver-profile-on-low-battery` is `true`, and the journal logs "Running on LOW Battery" at 07:11:59, 13 s before the pulse, so the cap is most likely GNOME's automatic power-saver profile (software), not a hardware brownout limit. Not proven: the logger did not record the profile then; `logv2` now logs the EPP setting.
  This matches the user complaint that heavy work at low charge "gets stuck": the machine runs at well under half speed there.
- **Full-current pulses at 20 % and 15 % (GNOME auto power-saver turned off for the test, back on after):** the safety stop
  (`--vmin 14.2 V`, deaths were at 13.87–14.01 V) fired both times. At 20 % the pack fell 14.60 → **14.16 V in 10 s**; at 15 % 14.58 → **14.20 V in 4 s**.
  With the true load taken as about 28 W (the earlier pulses, same 2.3 GHz clock; the 64 s gauge lag makes a 4–10 s step unmeasurable), the 3–4 s resistance is about 250–310 mΩ,
  in line with the 19 % pulse (318 mΩ). Extrapolating with the 60 s resistance seen at 19 % (562 mΩ), a full load would reach the death voltage in well under a minute.
- **Root-cause picture so far:** every death, light or heavy load, happens when the pack reaches about **13.9 V (3.47 V per cell average)**.
  At light load that is shown 5–6 %; under a 28 W load it is already reached at 15–20 % because of the sag. A healthy 4S pack still has charge left at that average,
  so either one weak cell hits its cutoff early or the cheap pack's protection threshold is set high. Per-cell voltages (SMBus, step 6) separate the two.
- **Power-saver confirmation:** after the setting was switched back on at 08:56, the logged EPP changed from `balance_power` to `power` at 15 %, the same mechanism that capped the CPU at about 1 GHz in the 19 % pulse.
- **Full charge at 1 Hz (2026-11-26, 13 % → 100 %, 188 min, `logv2`):** CC 27.0 W (peak 27.7 W) → CV from **86 %, 4.38 V/cell**, CV taper 43 min, peak 4.40 V/cell.
  Matches the 4 runs in step 1, so the charger side looks normal; the fault is at the low end of discharge.
  Open point: integrated `power_now` gives 42.45 Wh in, while `energy_now` rose only 34.05 Wh (7.17 → 41.22). The roughly 20 % gap is not explained yet (gauge averaging vs real loss) and is not counted as a result.
  CPU package peaked at 98 °C during the charge (laptop in use); battery-area sensors stayed at 46–52 °C.
- **Step 5, RAPL run 1 (on AC, 15 min, normal use, `src/rapl_analysis.py`):** CPU package mean **7.2 W** (p95 12.5 W, max 27.1 W) =
  cores 3.9 W + uncore 0.9 W + graphics/other 2.4 W; DRAM 1.35 W.
  **psys is not a real sensor here:** it sat at 11.75–11.85 W the whole time while the package swung 5 → 27 W (slope 0.01), and its RAPL domain is disabled,
  so the firmware never calibrated it. The "rest of the platform" cannot come from psys; it will come from gauge power minus (package + DRAM) on battery instead.
  **Power limits (read-only, `intel-rapl-mmio`):** PL1 **15 W** (28 s window), PL2 **44 W**, peak 71 W. The MSR copy shows PL1 = 200 W, but the MMIO limit is the one in force.
  So the 28 W pulses ran above PL1 and the clock drop near the end of each 60 s pulse (2.3 → 2.0 GHz) fits the 28 s PL1 window.
- **Step 5, RAPL run 3 (on battery, 78 → 70 %, 15 min, normal use, EPP `balance_power`, ~880 MHz):** battery gauge draw **16.1 W** =
  CPU package **4.95 W** (cores 1.84 + uncore 0.72 + graphics/other 2.40) + DRAM **1.35 W** + **everything else 9.8 W (61 %)**
  (display at full brightness, MX230 idle but powered, SSD, Wi-Fi, PCH, and all regulator losses; package + DRAM passed through the 63.8 s gauge filter first, std 0.21 W).
  A fit of gauge power vs (package + DRAM) gives slope 1.48 and intercept 6.7 W (r = 0.97): about 6.7 W is spent before the CPU does anything,
  and each extra CPU watt costs about 1.5 W at the battery. The slope mixes regulator loss with loads that rise together with CPU work, so it is not reported as a regulator efficiency.
  Run 2 (18:31) ran fully on AC by mistake and is kept only as a second AC idle sample.
- **Gauge energy check on battery:** `energy_now` fell 3.91 Wh while integrated `power_now` gave 4.04 Wh (3 % apart), so the 20 % gap seen during charging is specific to charging.
- **Step 6, per-cell voltages from the EC (read-only `ec_sys write_support=0`, 2026-11-26 20:38, shown 44 %):**
  no SBS SMBus host (ACPI0001) is exposed, so the gauge is read through the embedded controller's RAM. A search of all 16-bit words found
  four little-endian words at **0xE3/0xE5/0xE7/0xE9** in the 3.5–3.8 V range whose sum matches `voltage_now` (mean error 3 mV), pack voltage at 0xC6,
  and signed current at 0xD0 (−1.02 A at rest × 14.85 V = 15.2 W, matching the gauge); the DSDT names a `BCV4` field (cell voltage 4).
  | Cell (EC offset) | Rest (mV) | Under ~1 A extra load (mV) | Sag | ≈ R |
  |---|---|---|---|---|
  | 1 (0xE3) | 3724 | 3655 | 72 | 74 mΩ |
  | 2 (0xE5) | 3751 | 3698 | 55 | 57 mΩ |
  | **3 (0xE7)** | **3656** | **3572** | **81** | **84 mΩ** |
  | 4 (0xE9) | 3745 | 3688 | 58 | 60 mΩ |
  **Cell 3 is about 70–95 mV below the other three at rest and sags the most under load.** The four cell resistances add up to about 275 mΩ, in line with the pack values from the pulses (171–318 mΩ fast).
  The EC current word is not averaged (−1.03 → −2.04 A within 2–4 s), so it also confirms the size of the load step the gauge-filter fit had to reconstruct.
  The load step stopped after 5 s at the 14.6 V guard, so R is from a single step (about ±10 %).
  At 44 % a 90 mV gap is already large; Li-ion voltage falls steeply below about 15 %, so cell 3 should reach its cutoff well before the others. That is the weak-cell explanation, still to be confirmed by following the cells down a discharge.
- **Step 6, cells followed down a discharge (22:05–22:20, light load ~15 W, `src/cells.py`, figure 07):**
  | Shown % | Cell 1 | Cell 2 | **Cell 3** | Cell 4 | Gap (best − cell 3) |
  |---|---|---|---|---|---|
  | 44 (20:38) | 3724 | 3751 | **3656** | 3745 | 95 mV |
  | 23 | 3570 | 3610 | **3451** | 3591 | 159 mV |
  | 18 | 3589 | 3617 | **3431** | 3628 | 197 mV |
  | 15 | 3554 | 3600 | **3336** | 3607 | 271 mV |
  | 12 | 3523 | 3576 | **3199** | 3579 | **380 mV** |
  Cells 1, 2 and 4 stay flat around 3.52–3.61 V while **cell 3 falls at about 40 mV per % near the end**. Sum of cells vs `voltage_now`: 3 mV mean error over 875 samples.
  Right after the run stopped (12 %), the shown charge fell **13 → 5 % in under 2 minutes** and the pack reached 13.74 V; the charger went in at 5 % (no crash).
  This is the same pattern as the crashes in the logs (sudden 10 → 6 % jump, death at about 13.9 V).
- **Root cause (confirmed):** **cell 3 is weak.** It holds less charge than the other three, so near the bottom it collapses while the others still have about 3.55 V.
  The pack average (13.9 V / 4 = 3.47 V) looks healthy, but cell 3 is near the usual 3.0 V-class cutoff, so the protection trips and the laptop dies at a "shown" 5–6 %,
  or at 15–20 % under heavy load (cell 3's higher resistance adds the sag). The gauge's late, sudden jump is it noticing the weak cell. Unequal cells in a series pack cannot be balanced by software on this laptop.
- **Logger bug found and fixed:** after the laptop suspended for 5.45 h, the logger replayed 23,624 missed samples at full speed (dense rows in `log_2026-11-26.csv`). Fixed in `logv2` (skips missed samples after suspend).

## Step 7: root cause and fix
**Root cause:** one weak cell (cell 3 of 4 in series) in the third-party pack. It holds less charge and has the highest resistance, so near the bottom it reaches
its protection cutoff while the other three still sit at about 3.55 V. The pack average looks healthy (3.47 V per cell), the gauge only notices late
(13 → 5 % in under 2 minutes), and the laptop dies with no warning: at a shown 5–6 % under light load, at 15–20 % under heavy load.
Ruled out: heat (battery-area sensors 46–52 °C), the charger (CC/CV normal), Linux itself (same pattern before the gauge data, and the per-cell data is from the pack).

**Fixes ($0):**
1. `config/90-weak-cell.conf`, a UPower drop-in: warning at 25 %, critical at 18 %, suspend at 12 % (stock: 20 / 5 / 2 %; suspend keeps open work, measured sleep drain 0.35–0.40 W ≈ 6 h of margin from 12 %). The stock 2 % action never fired before the cutoff.
   Install: `sudo install -m 644 config/90-weak-cell.conf /etc/UPower/UPower.conf.d/ && sudo systemctl restart upower` (remove the file to undo).
2. Avoid heavy load below about 25 % (the 15 % and 20 % full-CPU pulses hit the 14.2 V guard within 4–10 s).
3. The real fix is a new pack; software cannot balance a weak cell in series. Battery conservation mode (charge limit) is optional and does not fix the low end.

## Run
```
uv sync
uv run python src/forensics.py   # reads data/raw/, writes figures/ and reports/forensics.json
```
Raw logs are not included in this repo (they hold device identifiers). `data/raw/` held read-only copies of `/var/lib/upower/history-*`, `/sys/class/power_supply/BAT1/uevent`, DMI ids, a journal boot list and `sadf -d` CPU history.
