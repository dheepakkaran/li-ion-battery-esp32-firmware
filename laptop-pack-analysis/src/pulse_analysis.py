"""Pack resistance per state of charge from the load pulses (src/pulse.py + src/logger.py logs).

For each pulse: baseline = last 20 s before load_on; 'fast' = samples 3-7 s after load_on; current = gauge-filter-corrected (gauge_fit);
'slow' = last 15 s of the load. I = P / V. R = dV / dI (ohm). The gauge refreshes about every 2-3 s,
so 'fast' is not the true instantaneous R0: it includes part of the RC polarisation.
Recovery: voltage rebound in the first 12 s after load_off vs 150 s later (RC relaxation).
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
LOGS, FIG, REP = ROOT / "data/logs", ROOT / "figures", ROOT / "reports"
CELLS = 4


def load_logs():
    fs = sorted(LOGS.glob("log*_*.csv"))
    df = pd.concat([pd.read_csv(f) for f in fs]).sort_values("ts").drop_duplicates("ts")
    df["i_a"] = df.power_w / df.voltage_v
    return df


def win(df, a, b):
    return df[(df.ts >= a) & (df.ts < b)]


def gauge_fit(seg, on, off):
    """The gauge's power_now is a first-order moving average (seen: voltage steps in < 3 s, power
    creeps for a minute). Model true power as a step (base -> base+dP during the load) and fit
    base, dP and the filter time constant tau to the reported values. Returns (base, dP, tau, rmse)."""
    from scipy.optimize import least_squares
    s = seg[(seg.power_w.diff() != 0)]
    t, p = s.ts.values, s.power_w.values

    def model(x):
        base, dp, tau = x
        y, out = p[0], []
        for k in range(len(t)):
            if k:
                dt = t[k] - t[k - 1]
                target = base + (dp if on <= t[k - 1] < off else 0)
                y = target + (y - target) * np.exp(-dt / tau)
            out.append(y)
        return np.array(out)

    r = least_squares(lambda x: model(x) - p, [p[0], 10, 60], bounds=([0, 0, 5], [60, 60, 600]))
    return r.x[0], r.x[1], r.x[2], float(np.sqrt(np.mean(r.fun ** 2)))


def analyse():
    ev = pd.read_csv(LOGS / "events.csv")
    df = load_logs()
    out = []
    for tgt, g in ev.groupby("target_pct", sort=False):
        e = dict(zip(g.kind, g.ts))
        if "load_on" not in e or "load_off" not in e:
            continue
        on, off = e["load_on"], e["load_off"]
        base = win(df, on - 20, on)
        fast = win(df, on + 3, on + 7)
        slow = win(df, off - 15, off)
        rec_fast = win(df, off + 3, off + 12)
        rec_end = win(df, off + 135, off + 150)
        if min(map(len, [base, fast, slow])) == 0:
            continue
        base_p, dp, tau, g_rmse = gauge_fit(win(df, on - 60, off + 150), on, off)
        v0 = base.voltage_v.mean()
        di = (base_p + dp) / slow.voltage_v.mean() - base_p / v0        # true current step, A
        vch = win(df, off + 3, off + 7)
        v_after = vch.voltage_v.mean() if len(vch) else np.nan         # 3-7 s after load off
        r = lambda x: (v0 - x.voltage_v.mean()) / di
        row = {
            "target_pct": int(tgt), "pct": int(g.pct.iloc[0]),
            "v_rest": round(base.voltage_v.mean(), 3), "v_rest_cell": round(base.voltage_v.mean() / CELLS, 3),
            "p_rest_w": round(base.power_w.mean(), 2), "p_gauge_load_end_w": round(slow.power_w.mean(), 2),
            "gauge_tau_s": round(tau, 1), "gauge_fit_rmse_w": round(g_rmse, 2),
            "p_true_load_w": round(base_p + dp, 2), "di_true_a": round(di, 3),
            "r_off_step_mohm": round(1000 * (v_after - slow.voltage_v.mean()) / di, 1),
            "dv_fast_v": round(base.voltage_v.mean() - fast.voltage_v.mean(), 3),
            "dv_slow_v": round(base.voltage_v.mean() - slow.voltage_v.mean(), 3),
            "r_fast_mohm": round(1000 * r(fast), 1), "r_slow_mohm": round(1000 * r(slow), 1),
            "t_pkg_rest_c": round(base.t_coretemp_temp1.mean(), 1), "t_pkg_load_end_c": round(slow.t_coretemp_temp1.mean(), 1),
        }
        if len(rec_fast) and len(rec_end):
            row["rebound_late_v"] = round(rec_end.voltage_v.mean() - rec_fast.voltage_v.mean(), 3)
        out.append(row)
    return out, df, ev


def plot(res, df, ev):
    FIG.mkdir(exist_ok=True)
    if not res:
        return
    r = pd.DataFrame(res).sort_values("pct")
    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.plot(r.pct, r.r_fast_mohm, "o-", label="fast (3-7 s after load on)")
    ax.plot(r.pct, r.r_slow_mohm, "s-", label="slow (end of 60 s load)")
    ax.plot(r.pct, r.r_off_step_mohm, "^-", label="instant step at load off")
    ax.set_xlabel("shown %"); ax.set_ylabel("pack resistance mΩ"); ax.invert_xaxis(); ax.legend()
    ax.set_title("Pack resistance vs state of charge (CPU load pulses)")
    fig.tight_layout(); fig.savefig(FIG / "05_resistance_vs_soc.png", dpi=130); plt.close(fig)

    fig, axs = plt.subplots(1, len(res), figsize=(3.6 * len(res), 3.6), squeeze=False)
    for a, (tgt, g) in zip(axs[0], ev.groupby("target_pct", sort=False)):
        e = dict(zip(g.kind, g.ts))
        if "load_on" not in e:
            continue
        w = win(df, e["load_on"] - 60, e["load_on"] + 220)
        a.plot(w.ts - e["load_on"], w.voltage_v, color="tab:green")
        a2 = a.twinx(); a2.plot(w.ts - e["load_on"], w.power_w, color="tab:orange", alpha=0.6)
        a.set_title(f"{int(g.pct.iloc[0])} %"); a.set_xlabel("s from load on")
        a.set_ylabel("V", color="tab:green"); a2.set_ylabel("W", color="tab:orange")
    fig.tight_layout(); fig.savefig(FIG / "06_pulses.png", dpi=130); plt.close(fig)


def main():
    res, df, ev = analyse()
    REP.mkdir(exist_ok=True)
    (REP / "pulses.json").write_text(json.dumps(res, indent=1))
    plot(res, df, ev)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
