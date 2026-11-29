"""Constant-current electronic-load loop in ngspice: step response + loop gain, without vs with compensation.

Topology (classic linear e-load): DAC setpoint -> divider -> op-amp (+). Op-amp drives an N-MOSFET gate through Rg;
the MOSFET sinks current from the device under test (DUT) through a low-side shunt; the shunt voltage returns to (-).
DUT = the Project 1 laptop pack as a 2-RC model (OCV 14.9 V at ~44 %, R0 + R1 fast = 0.17 + 0.04 ohm) plus 1 uH of lead inductance.
Loop gain T(f) is measured by Middlebrook voltage injection between the op-amp output and Rg.

Usage: pixi run python sim/cc_loop.py
"""
import json
import subprocess
import tempfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]

OPAMP = """
* single-pole op-amp: A0 = 100 dB, GBW = 10 MHz, rail-limited output 0..10.5 V (12 V supply)
.subckt OPA inp inn out
G1 0 n1 inp inn 1m
R1 n1 0 100meg
* GBW = gm/(2*pi*C1) = 1m/(2*pi*15.92p) = 10 MHz
C1 n1 0 15.92p
B1 out 0 V = 5.25 + 5.25*tanh((V(n1) - 5.25)/5.25)
.ends
"""

# Linear-mode MOSFET: Vth 3 V, KP 20 A/V^2, plus explicit capacitances (Ciss ~2.4 nF, Crss 250 pF)
MOS = """
.model NFET NMOS (LEVEL=1 VTO=3.0 KP=20 LAMBDA=0.01)
"""


def netlist(comp, analysis, iset_hi=2.5, iset_lo=0.5, cf="220p"):
    rs = 0.1               # shunt, ohm (3 A -> 0.3 V, 0.9 W)
    div = 0.1               # DAC divider: 0..3.3 V DAC -> 0..0.33 V -> 0..3.3 A
    v_lo, v_hi = iset_lo * rs / div, iset_hi * rs / div
    if comp:
        # Rg 100 ohm; feedback via Rin 10 k from shunt and Cf 220 pF (picked by sweep, see reports/cc_loop.json) from output to (-) (integrator + direct path);
        # plus a 10 nF snubber across the drain-source path near the MOSFET for the lead inductance
        fb = f"""Rin sh inn 10k
Cf out_oa inn {cf}
Rg gx g 100
Csn d 0 10n
Rsn d snb 1
Csnb snb 0 1u
"""
    else:
        fb = """Rin sh inn 1
Rg gx g 10
"""
    if analysis == "tran":
        src = f"Vdac dac 0 PULSE({v_lo} {v_hi} 1m 1u 1u 2m 4m)"
        inj = "Vinj out_oa gx 0"
        an = ".tran 20n 5m 0 20n\n.save v(d) v(g) v(sh) i(Vmeas) v(dac)"
    else:
        src = f"Vdac dac 0 {(v_lo + v_hi) / 2}"
        inj = "Vinj gx out_oa DC 0 AC 1"
        an = ".ac dec 50 10 100meg\n.save v(gx) v(out_oa)"
    return f"""* CC e-load loop comp={comp}
{OPAMP}
{MOS}
* DUT: 2-RC pack model (Project 1) + 1 uH leads
Vocv p0 0 14.9
R0 p0 p1 0.17
R1 p1 p2 0.04
C1 p1 p2 25
L1 p2 pl 1u
Vmeas pl d 0
* MOSFET + capacitances
M1 d g sh sh NFET W=1 L=1
Cgs g sh 2.15n
Cgd g d 250p
Cds d sh 600p
Rs sh 0 0.1
* setpoint: DAC -> divider (10:1)
{src}
Rd1 dac sp 9k
Rd2 sp 0 1k
X1 sp inn out_oa OPA
{inj}
{fb}
{an}
.options reltol=1e-4
.end
"""


def run(net, outvars):
    with tempfile.TemporaryDirectory() as td:
        cir = Path(td) / "c.cir"
        dat = Path(td) / "o.txt"
        body = net.replace(".end\n", f".control\nrun\nwrdata {dat} {' '.join(outvars)}\n.endc\n.end\n")
        cir.write_text(body)
        r = subprocess.run(["ngspice", "-b", str(cir)], capture_output=True, text=True)
        if not dat.exists():
            raise RuntimeError(r.stdout[-2000:] + r.stderr[-2000:])
        return np.loadtxt(dat)


def loop_gain(comp, cf="220p"):
    a = run(netlist(comp, "ac", cf=cf), ["v(gx)", "v(out_oa)"])
    # wrdata for complex: f re im per vector -> columns: f, re(gx), im(gx), f, re(out), im(out)
    f = a[:, 0]
    gx = a[:, 1] + 1j * a[:, 2]
    oa = a[:, 4] + 1j * a[:, 5]
    t = -oa / gx
    mag = 20 * np.log10(np.abs(t))
    ph = np.degrees(np.unwrap(np.angle(t)))
    i = np.where(np.diff(np.sign(mag)) < 0)[0]
    if len(i):
        k = i[0]
        fc = f[k] * (f[k + 1] / f[k]) ** (mag[k] / (mag[k] - mag[k + 1]))
        pm = 180 + np.interp(np.log10(fc), np.log10(f[k:k + 2]), ph[k:k + 2])
    else:
        fc, pm = float("nan"), float("nan")
    return f, mag, ph, fc, pm


def step(comp, cf="220p"):
    a = run(netlist(comp, "tran", cf=cf), ["i(Vmeas)", "v(g)", "v(d)"])
    t, i = a[:, 0], a[:, 1]
    return t, i, a[:, 3], a[:, 5]


def metrics(t, i, t0=1e-3, lo=0.5, hi=2.5):
    m = (t >= t0) & (t < t0 + 1.9e-3)
    tt, ii = t[m] - t0, i[m]
    span = hi - lo
    over = (ii.max() - hi) / span * 100
    r10 = tt[np.argmax(ii >= lo + 0.1 * span)]
    r90 = tt[np.argmax(ii >= lo + 0.9 * span)]
    band = np.abs(ii - hi) > 0.02 * span
    settle = tt[np.where(band)[0][-1]] if band.any() else 0.0
    tail = ii[tt > 1.5e-3]
    ripple = tail.max() - tail.min()
    return {"overshoot_pct": round(float(over), 1), "rise_10_90_us": round(float(r90 - r10) * 1e6, 2),
            "settle_2pct_us": round(float(settle) * 1e6, 1), "final_a": round(float(tail.mean()), 4),
            "ripple_pp_ma": round(float(ripple) * 1e3, 2)}


def main():
    out = {}
    fig, ax = plt.subplots(3, 1, figsize=(9, 9))
    for comp, name in [(False, "uncompensated"), (True, "compensated")]:
        f, mag, ph, fc, pm = loop_gain(comp)
        t, i, vg, vd = step(comp)
        out[name] = {"crossover_khz": round(fc / 1e3, 1), "phase_margin_deg": round(float(pm), 1), **metrics(t, i)}
        ax[0].semilogx(f, mag, label=f"{name}: fc {fc/1e3:.0f} kHz, PM {pm:.0f}°")
        ax[1].semilogx(f, ph - 360 * np.round((ph[0]) / 360))
        m = (t > 0.9e-3) & (t < 1.3e-3)
        ax[2].plot((t[m] - 1e-3) * 1e6, i[m], label=name)
    ax[0].axhline(0, color="k", lw=0.5)
    ax[0].set_ylabel("loop gain |T| (dB)")
    ax[0].legend(fontsize=8)
    ax[0].set_title("CC e-load loop, DUT = Project 1 pack model + 1 µH leads")
    ax[1].set_ylabel("phase (deg)")
    ax[1].set_xlabel("Hz")
    ax[2].set_xlabel("µs after setpoint step 0.5 → 2.5 A")
    ax[2].set_ylabel("DUT current (A)")
    ax[2].legend(fontsize=8)
    fig.tight_layout()
    (ROOT / "figures").mkdir(exist_ok=True)
    fig.savefig(ROOT / "figures/01_cc_loop.png", dpi=130)
    (ROOT / "reports").mkdir(exist_ok=True)
    sweep = {}
    for cf in ["2.2n", "1n", "470p", "220p", "100p", "47p", "22p"]:
        f, mag, ph, fc, pm = loop_gain(True, cf)
        t, i, _, _ = step(True, cf)
        sweep[cf] = {"crossover_khz": round(fc / 1e3, 1), "phase_margin_deg": round(float(pm), 1), **metrics(t, i)}
    out["cf_sweep"] = sweep
    (ROOT / "reports/cc_loop.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
