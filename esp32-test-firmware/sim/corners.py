"""Worst-case stability of the compensated CC loop: corners + Monte Carlo over the things that move on a real bench.

Varied: lead inductance (0.2-5 uH), DUT voltage (10-20 V), DUT resistance (0.05-0.6 ohm), set current (0.1-3 A),
MOSFET Ciss/Crss (+-30 %), op-amp GBW (5-15 MHz), Cf and Rin (+-10 % / +-1 %), shunt (+-1 %).
Pass rule: phase margin >= 45 deg and gain margin >= 10 dB at every point.
Usage: pixi run python sim/corners.py [--mc 200]
"""
import argparse
import itertools
import json
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
NOM = dict(lead=1e-6, vocv=14.9, rdut=0.21, iset=1.5, ciss=2.4e-9, crss=250e-12, gbw=10e6, cf=220e-12, rin=10e3, rs=0.1)


def net(p):
    c1 = 1e-3 / (2 * np.pi * p["gbw"])
    v_sp = p["iset"] * p["rs"]
    return f"""* corner
.subckt OPA inp inn out
G1 0 n1 inp inn 1m
R1 n1 0 100meg
C1 n1 0 {c1}
B1 out 0 V = 5.25 + 5.25*tanh((V(n1) - 5.25)/5.25)
.ends
.model NFET NMOS (LEVEL=1 VTO=3.0 KP=20 LAMBDA=0.01)
Vocv p0 0 {p['vocv']}
R0 p0 p1 {p['rdut']}
L1 p1 d {p['lead']}
M1 d g sh sh NFET W=1 L=1
Cgs g sh {p['ciss'] - p['crss']}
Cgd g d {p['crss']}
Cds d sh 600p
Rs sh 0 {p['rs']}
Vsp sp 0 {v_sp}
X1 sp inn out_oa OPA
Vinj gx out_oa DC 0 AC 1
Rin sh inn {p['rin']}
Cf out_oa inn {p['cf']}
Rg gx g 100
Csn d 0 10n
Rsn d snb 1
Csnb snb 0 1u
.nodeset v(g)=3.6 v(sh)={p["iset"] * p["rs"]} v(out_oa)=3.6
.ac dec 40 10 100meg
.end
"""


def margins(p):
    with tempfile.TemporaryDirectory() as td:
        cir, dat = Path(td) / "c.cir", Path(td) / "o.txt"
        cir.write_text(net(p).replace(".end\n", f".control\nrun\nwrdata {dat} v(gx) v(out_oa)\n.endc\n.end\n"))
        subprocess.run(["ngspice", "-b", str(cir)], capture_output=True, text=True)
        a = np.loadtxt(dat)
    f = a[:, 0]
    t = -(a[:, 4] + 1j * a[:, 5]) / (a[:, 1] + 1j * a[:, 2])
    mag, ph = 20 * np.log10(np.abs(t)), np.degrees(np.unwrap(np.angle(t)))
    ph = ph - 360 * np.round(ph[0] / 360)
    k = np.where(np.diff(np.sign(mag)) < 0)[0]
    if not len(k):
        return dict(fc=np.nan, pm=np.nan, gm=np.nan)
    k = k[0]
    fc = 10 ** np.interp(0, [mag[k + 1], mag[k]], [np.log10(f[k + 1]), np.log10(f[k])])
    pm = 180 + np.interp(np.log10(fc), np.log10(f), ph)
    j = np.where(np.diff(np.sign(ph + 180)) < 0)[0]
    gm = -np.interp(10 ** np.interp(-180, [ph[j[0] + 1], ph[j[0]]], [np.log10(f[j[0] + 1]), np.log10(f[j[0]])]), f, mag) if len(j) else np.inf
    return dict(fc=float(fc), pm=float(pm), gm=float(gm))


def corners():
    keys = dict(lead=[0.2e-6, 5e-6], vocv=[10, 20], rdut=[0.05, 0.6], iset=[0.1, 3.0], ciss=[1.7e-9, 3.1e-9], gbw=[5e6, 15e6])
    pts = []
    for combo in itertools.product(*keys.values()):
        p = dict(NOM)
        p.update(zip(keys, combo))
        p["crss"] = NOM["crss"] * p["ciss"] / NOM["ciss"]
        pts.append(p)
    return pts


def monte_carlo(n, seed=7):
    r = np.random.default_rng(seed)
    pts = []
    for _ in range(n):
        p = dict(NOM)
        p["lead"] = 10 ** r.uniform(np.log10(0.2e-6), np.log10(5e-6))
        p["vocv"] = r.uniform(10, 20)
        p["rdut"] = r.uniform(0.05, 0.6)
        p["iset"] = r.uniform(0.1, 3.0)
        p["ciss"] = NOM["ciss"] * r.uniform(0.7, 1.3)
        p["crss"] = NOM["crss"] * r.uniform(0.7, 1.3)
        p["gbw"] = r.uniform(5e6, 15e6)
        p["cf"] = NOM["cf"] * r.uniform(0.9, 1.1)
        p["rin"] = NOM["rin"] * r.uniform(0.99, 1.01)
        p["rs"] = NOM["rs"] * r.uniform(0.99, 1.01)
        pts.append(p)
    return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mc", type=int, default=200)
    a = ap.parse_args()
    with ProcessPoolExecutor() as ex:
        cr = list(ex.map(margins, corners()))
        mc = list(ex.map(margins, monte_carlo(a.mc)))
    cpts, mpts = corners(), monte_carlo(a.mc)
    def summ(res, pts):
        pm = np.array([x["pm"] for x in res]); gm = np.array([x["gm"] for x in res]); fc = np.array([x["fc"] for x in res])
        w = int(np.nanargmin(pm))
        return {"n": len(res), "pm_min": round(float(np.nanmin(pm)), 1), "pm_p5": round(float(np.nanpercentile(pm, 5)), 1),
                "gm_min_db": round(float(np.nanmin(gm)), 1), "fc_khz_range": [round(float(np.nanmin(fc)) / 1e3, 1), round(float(np.nanmax(fc)) / 1e3, 1)],
                "fail": int(np.sum((pm < 45) | (gm < 10) | np.isnan(pm))),
                "worst_point": {k: float(v) for k, v in pts[w].items()}}
    out = {"nominal": margins(NOM), "corners": summ(cr, cpts), "monte_carlo": summ(mc, mpts)}
    (ROOT / "reports/corners.json").write_text(json.dumps(out, indent=2))
    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    ax[0].hist([x["pm"] for x in mc], bins=30)
    ax[0].axvline(45, color="r", ls="--")
    ax[0].set_xlabel("phase margin (deg)")
    ax[0].set_title(f"Monte Carlo n={a.mc}")
    ax[1].scatter([p["lead"] * 1e6 for p in mpts], [x["pm"] for x in mc], s=8)
    ax[1].set_xscale("log")
    ax[1].set_xlabel("lead inductance (µH)")
    ax[1].set_ylabel("phase margin (deg)")
    fig.tight_layout()
    fig.savefig(ROOT / "figures/02_corners_mc.png", dpi=130)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
