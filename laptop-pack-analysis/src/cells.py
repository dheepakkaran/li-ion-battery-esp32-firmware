"""Per-cell voltages from EC RAM dumps (scripts/ec_dump.py) -> figure 07 + reports/cells.json.

Cell words: little-endian at 0xE3/0xE5/0xE7/0xE9 (sum = voltage_now), signed current at 0xD0 (mA).
Usage: uv run python src/cells.py data/raw/ec_dump_<stamp>.csv
"""
import glob
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CELLS = {"cell 1": 0xE3, "cell 2": 0xE5, "cell 3": 0xE7, "cell 4": 0xE9}


def load(path):
    d = pd.read_csv(path)
    b = d[[f"b{i:02x}" for i in range(256)]].values.astype(int)
    le = lambda o: b[:, o] + 256 * b[:, o + 1]
    out = d[["ts", "pack_mv", "status"]].copy()
    for k, o in CELLS.items():
        out[k] = le(o)
    i = le(0xD0)
    out["current_ma"] = np.where(i > 32767, i - 65536, i)
    logs = pd.concat([pd.read_csv(f) for f in glob.glob(str(ROOT / "data/logs/logv2_*.csv"))]).sort_values("ts")
    return pd.merge_asof(out.sort_values("ts"), logs[["ts", "pct", "power_w"]], on="ts", direction="nearest")


def main(path):
    m = load(path)
    cols = list(CELLS)
    m["gap_mv"] = m[cols].drop(columns="cell 3").max(axis=1) - m["cell 3"]
    m["sum_err_mv"] = m[cols].sum(axis=1) - m.pack_mv
    by = m.groupby("pct")[cols + ["gap_mv", "current_ma", "power_w"]].median().sort_index(ascending=False)
    rep = {"file": Path(path).name, "rows": len(m), "sum_vs_pack_mean_err_mv": round(m.sum_err_mv.mean(), 1),
           "by_pct": by.round(0).astype(int).reset_index().to_dict("records"),
           "min_cell3_mv": int(m["cell 3"].min()),
           "others_at_min_cell3_mv": m.loc[m["cell 3"].idxmin(), ["cell 1", "cell 2", "cell 4"]].astype(int).tolist()}
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / f"reports/cells_{Path(path).stem}.json").write_text(json.dumps(rep, indent=2))
    fig, ax = plt.subplots(2, 1, figsize=(9, 6.5), sharex=True)
    t = (m.ts - m.ts.iloc[0]) / 60
    for k in cols:
        ax[0].plot(t, m[k], lw=1.4 if k == "cell 3" else 1, color="tab:red" if k == "cell 3" else None, label=k)
    ax[0].set_ylabel("cell voltage (mV)")
    ax[0].legend(ncol=4, fontsize=8)
    ax[0].set_title("Per-cell voltages from the EC during a light-load discharge (~15 W)")
    ax[1].plot(t, m.gap_mv, color="tab:red")
    ax[1].set_ylabel("best cell − cell 3 (mV)")
    ax[1].set_xlabel("minutes")
    p2 = ax[1].twinx()
    p2.plot(t, m.pct, color="gray", ls="--")
    p2.set_ylabel("shown charge (%)", color="gray")
    fig.tight_layout()
    fig.savefig(ROOT / "figures/07_cells.png", dpi=130)
    print(json.dumps({k: v for k, v in rep.items() if k != "by_pct"}, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
