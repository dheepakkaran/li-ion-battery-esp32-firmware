"""2-RC equivalent-circuit model of the pack, fitted per load pulse, checked on held-out data.

Model: V = OCV - I*R0 - V1 - V2,  dVk/dt = -Vk/tau_k + I/Ck  (Ck = tau_k / Rk), driven by the
true current: the gauge's 64 s moving average is undone with pulse_analysis.gauge_fit (step model).
Fit window: 20 s before load_on -> load_off. Held-out check: predict the 150 s recovery after
load_off (never seen by the fit) and report RMSE in mV. OCV is held constant over the ~4 min
window (the gauge moves < 1 % in that time).
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import least_squares

from pulse_analysis import LOGS, REP, gauge_fit, load_logs, win


def simulate(p, t, i):
    ocv, r0, r1, tau1, r2, tau2 = p
    v1 = v2 = 0.0
    out = np.empty_like(t)
    for k in range(len(t)):
        if k:
            dt = t[k] - t[k - 1]
            a1, a2 = np.exp(-dt / tau1), np.exp(-dt / tau2)
            v1 = v1 * a1 + r1 * (1 - a1) * i[k - 1]
            v2 = v2 * a2 + r2 * (1 - a2) * i[k - 1]
        out[k] = ocv - r0 * i[k] - v1 - v2
    return out


def fit_one(df, on, off):
    pre = win(df, on - 120, on - 20)            # warm-up so the RC states start near steady state
    fitw = win(df, on - 20, off)
    test = win(df, off, off + 150)
    full = pd.concat([pre, fitw, test])
    # gauge holds a value for 2-3 s: keep only rows where the reading changed
    full = full[(full.voltage_v.diff() != 0) | (full.power_w.diff() != 0)]
    base_p, dp, _, _ = gauge_fit(win(df, on - 60, off + 150), on, off)
    p_true = base_p + dp * ((full.ts.values >= on) & (full.ts.values < off))   # gauge filter undone
    t, v = full.ts.values - on, full.voltage_v.values
    i = p_true / v
    m_fit = (t >= -20) & (t < off - on)
    m_test = t >= off - on
    x0 = [v[m_fit][0] + 0.1, 0.1, 0.05, 10, 0.05, 80]
    lb, ub = [v.min(), 0, 0, 1, 0, 20], [v.max() + 2, 1, 1, 20, 1, 600]
    res = least_squares(lambda p: (simulate(p, t, i) - v)[m_fit], x0, bounds=(lb, ub))
    pred = simulate(res.x, t, i)
    rm = lambda m: float(np.sqrt(np.mean((pred[m] - v[m]) ** 2)) * 1000)
    naive = float(np.sqrt(np.mean((v[m_test] - v[m_fit][-1]) ** 2)) * 1000)  # "voltage stays where it was" baseline
    ocv, r0, r1, tau1, r2, tau2 = res.x
    return {"ocv_v": round(ocv, 3), "r0_mohm": round(r0 * 1000, 1), "r1_mohm": round(r1 * 1000, 1), "tau1_s": round(tau1, 1),
            "r2_mohm": round(r2 * 1000, 1), "tau2_s": round(tau2, 1), "rmse_fit_mv": round(rm(m_fit), 1),
            "rmse_heldout_mv": round(rm(m_test), 1), "rmse_heldout_naive_mv": round(naive, 1), "points": int(len(t))}


def main():
    ev = pd.read_csv(LOGS / "events.csv")
    df = load_logs()
    out = []
    for tgt, g in ev.groupby("target_pct", sort=False):
        e = dict(zip(g.kind, g.ts))
        if "rest_end" not in e:
            continue
        r = fit_one(df, e["load_on"], e["load_off"])
        r["pct"] = int(g.pct.iloc[0])
        out.append(r)
    (REP / "ecm.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
