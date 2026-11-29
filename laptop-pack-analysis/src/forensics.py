"""Forensics of abrupt shutdowns from logs the laptop already keeps.

Inputs (data/raw/, copied read-only from the system on 2026-11-25):
  upower history-{charge,rate,voltage}-*.dat  (unix_ts \t value \t state), about 30 s samples
  boots.csv  (journal: first/last entry per boot, clean-shutdown marker count)
Outputs: figures/*.png, reports/forensics.json, printed summary.
"""
import os
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW, FIG, REP = ROOT / "data/raw", ROOT / "figures", ROOT / "reports"
TAG = os.environ.get("BATTERY_TAG", "<model>-<capacity>-<serial>")  # upower history file suffix
ENERGY_FULL_WH = 41.24   # sysfs energy_full on 2026-11-25
DESIGN_WH = 50.0
CELLS = 4
TZ = "America/New_York"


def load(kind):
    df = pd.read_csv(RAW / f"history-{kind}-{TAG}.dat", sep="\t", names=["ts", kind, "state"])
    df["t"] = pd.to_datetime(df.ts, unit="s", utc=True).dt.tz_convert(TZ)
    return df.drop_duplicates("ts").sort_values("ts")


def boots():
    b = pd.read_csv(RAW / "boots.csv")
    b["first"] = b["first"].astype(str).str.replace("--Noentries--", "", regex=False).astype(float)
    b["abrupt"] = b["clean"] == 0
    b = b[b.idx != 0]  # current boot is still running
    return b


def merged():
    c, r, v = load("charge"), load("rate"), load("voltage")
    df = pd.merge_asof(v[["ts", "t", "voltage", "state"]], r[["ts", "rate"]], on="ts", direction="nearest", tolerance=60)
    df = pd.merge_asof(df, c[["ts", "charge"]], on="ts", direction="backward", tolerance=900)
    df = df[df.voltage > 5]  # 0 V rows = battery not reporting (boot/resume)
    return df, c


def drops(c, max_gap_s=240, min_step=3):
    """Displayed-% falls of >= min_step points between consecutive discharge samples < max_gap_s apart."""
    d = c[c.state == "discharging"].copy()
    d["dts"], d["dpct"] = d.ts.diff(), d.charge.diff()
    j = d[(d.dts < max_gap_s) & (d.dpct <= -min_step)]
    return [{"time": str(x.t), "from": float(x.charge - x.dpct), "to": float(x.charge), "seconds": int(x.dts)} for x in j.itertuples()]


def discharge_energy_check(df):
    """Integrate measured power over continuous discharge runs and compare with the gauge's
    implied energy (delta % x energy_full). Ratio < 1 means the gauge counts more energy than was drawn."""
    d = df[df.state == "discharging"].dropna(subset=["rate", "charge"]).copy()
    d["run"] = (d.ts.diff() > 300).cumsum()
    out = []
    for _, g in d.groupby("run"):
        if len(g) < 20:
            continue
        dpct = g.charge.iloc[0] - g.charge.iloc[-1]
        if dpct < 10:
            continue
        e_meas = np.trapezoid(g.rate, g.ts) / 3600
        e_gauge = dpct / 100 * ENERGY_FULL_WH
        out.append({"start": str(g.t.iloc[0]), "pct_from": float(g.charge.iloc[0]), "pct_to": float(g.charge.iloc[-1]),
                    "hours": round((g.ts.iloc[-1] - g.ts.iloc[0]) / 3600, 2), "mean_w": round(g.rate.mean(), 2),
                    "energy_measured_wh": round(e_meas, 2), "energy_gauge_wh": round(e_gauge, 2),
                    "ratio": round(e_meas / e_gauge, 3)})
    return out


def charge_stages(df):
    """Per charging run: CC plateau power, the shown % where CV taper starts (power < 95 % of the run peak
    after the peak), and pack V there. Runs must cover the taper (reach >= 95 %)."""
    d = df[df.state == "charging"].dropna(subset=["rate", "charge"]).copy()
    d = d[d.rate > 1]
    d["run"] = (d.ts.diff() > 300).cumsum()
    out = []
    for _, g in d.groupby("run"):
        if len(g) < 30 or g.charge.max() < 95:
            continue
        g = g.reset_index(drop=True)
        ip = int(g.rate.idxmax()); peak = g.rate[ip]
        after = g[(g.index > ip) & (g.rate < 0.95 * peak)]
        if after.empty:
            continue
        k = after.index[0]
        cc = g[(g.charge >= 10) & (g.index < ip)]
        out.append({"start": str(g.t.iloc[0]), "pct_from": float(g.charge.iloc[0]), "peak_w": round(float(peak), 2),
                    "cc_mean_w": round(float(cc.rate.mean()), 2) if len(cc) else None,
                    "cv_start_pct": float(g.charge[k]), "cv_start_v_per_cell": round(float(g.voltage[k]) / CELLS, 3),
                    "minutes_cc": round((g.ts[k] - g.ts.iloc[0]) / 60, 1),
                    "minutes_cv_to_end": round((g.ts.iloc[-1] - g.ts[k]) / 60, 1)})
    return out


def crash_context(df, b):
    rows = []
    for x in b[b.abrupt].itertuples():
        w = df[(df.ts <= x.last) & (df.ts > x.last - 1800)]
        if w.empty:
            rows.append({"end": str(pd.to_datetime(x.last, unit="s", utc=True).tz_convert(TZ)), "in_upower_window": False})
            continue
        last = w.iloc[-1]
        rows.append({"end": str(pd.to_datetime(x.last, unit="s", utc=True).tz_convert(TZ)), "in_upower_window": True,
                     "state": last.state, "shown_pct": float(last.charge), "pack_v": round(float(last.voltage), 3),
                     "v_per_cell": round(float(last.voltage) / CELLS, 3), "power_w": round(float(last.rate), 2),
                     "max_power_last_30min_w": round(float(w.rate.max()), 2)})
    return rows


def plots(df, c, b, crashes):
    FIG.mkdir(exist_ok=True)
    ends = [pd.to_datetime(x, unit="s", utc=True).tz_convert(TZ) for x in b[b.abrupt]["last"]]
    t0 = df.t.min()
    ends = [e for e in ends if e >= t0]

    fig, ax = plt.subplots(3, 1, figsize=(12, 8), sharex=True)
    ax[0].plot(c.t, c.charge, lw=0.8); ax[0].set_ylabel("shown %")
    ax[1].plot(df.t, df.voltage, lw=0.6, color="tab:green"); ax[1].set_ylabel("pack V")
    ax[2].plot(df.t, df.rate, lw=0.5, color="tab:orange"); ax[2].set_ylabel("power W")
    for a in ax:
        for e in ends:
            a.axvline(e, color="red", lw=1, ls="--")
    ax[0].set_title("Battery log, 7 days (red dashed = session ended with no shutdown in the journal)")
    fig.tight_layout(); fig.savefig(FIG / "01_timeline.png", dpi=130); plt.close(fig)

    d = df[df.state == "discharging"].dropna(subset=["charge"])
    fig, ax = plt.subplots(figsize=(7, 5))
    sc = ax.scatter(d.charge, d.voltage / CELLS, c=d.rate, s=4, cmap="viridis")
    fig.colorbar(sc, label="power W")
    for x in crashes:
        if x.get("in_upower_window"):
            ax.scatter(x["shown_pct"], x["v_per_cell"], marker="x", s=120, color="red", zorder=5)
    ax.axhline(3.0, color="gray", ls=":", label="typical Li-ion cell cutoff 3.0 V")
    ax.set_xlabel("shown %"); ax.set_ylabel("average V per cell (pack V / 4)")
    ax.set_title("Discharge: voltage vs shown %, red x = sudden death"); ax.legend()
    fig.tight_layout(); fig.savefig(FIG / "02_voltage_vs_percent.png", dpi=130); plt.close(fig)

    ins = [x for x in crashes if x.get("in_upower_window")]
    if ins:
        fig, ax = plt.subplots(1, len(ins), figsize=(4.5 * len(ins), 4), squeeze=False)
        for a, x in zip(ax[0], ins):
            e = pd.Timestamp(x["end"]).timestamp()
            w = df[(df.ts <= e) & (df.ts > e - 1800)]
            m = (w.ts - e) / 60
            a.plot(m, w.charge, color="tab:blue"); a.set_ylabel("shown %", color="tab:blue")
            a2 = a.twinx(); a2.plot(m, w.voltage, color="tab:green"); a2.set_ylabel("pack V", color="tab:green")
            a.set_xlabel("minutes before death"); a.set_title(x["end"][:16])
        fig.tight_layout(); fig.savefig(FIG / "03_last_30_min.png", dpi=130); plt.close(fig)

    ch = df[df.state == "charging"].dropna(subset=["charge"])
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.scatter(ch.charge, ch.rate, s=4, c=ch.voltage, cmap="plasma")
    ax.set_xlabel("shown %"); ax.set_ylabel("power into battery W"); ax.set_title("Charging: power vs shown % (colour = pack V)")
    fig.tight_layout(); fig.savefig(FIG / "04_charging_power.png", dpi=130); plt.close(fig)


def main():
    df, c = merged()
    b = boots()
    crashes = crash_context(df, b)
    res = {
        "window": [str(df.t.min()), str(df.t.max())], "samples": int(len(df)),
        "battery": {"design_wh": DESIGN_WH, "full_wh": ENERGY_FULL_WH, "health_pct": round(100 * ENERGY_FULL_WH / DESIGN_WH, 1)},
        "boots_total": int(len(b)), "boots_abrupt": int(b.abrupt.sum()),
        "crashes": crashes, "sudden_drops": drops(c), "discharge_energy_check": discharge_energy_check(df),
        "charge_stages": charge_stages(df),
        "max_power_w": round(float(df.rate.max()), 2),
        "charging_max_v_per_cell": round(float(df[df.state == "charging"].voltage.max()) / CELLS, 3),
    }
    REP.mkdir(exist_ok=True)
    (REP / "forensics.json").write_text(json.dumps(res, indent=1))
    plots(df, c, b, crashes)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
