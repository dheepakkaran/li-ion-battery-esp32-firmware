"""Platform power tree from RAPL (scripts/rapl_sample.py) joined with the 1 Hz logger.

rest = psys - package - dram  (display, GPU, SSD, Wi-Fi, regulator losses), valid only if psys is real.
Checks psys first: a real platform sensor must rise with package power.
Usage: uv run python src/rapl_analysis.py data/logs/rapl_<stamp>.csv
"""
import glob
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def main(path):
    r = pd.read_csv(path).sort_values("ts")
    logs = pd.concat([pd.read_csv(f) for f in glob.glob(str(ROOT / "data/logs/logv2_*.csv"))]).sort_values("ts")
    m = pd.merge_asof(r, logs, on="ts", direction="nearest", tolerance=1.5)
    m["gt_other_w"] = m["package-0_w"] - m.core_w - m.uncore_w
    m["rest_w"] = m.psys_w - m["package-0_w"] - m.dram_w
    slope, icpt = np.polyfit(m["package-0_w"], m.psys_w, 1)
    cols = ["psys_w", "package-0_w", "core_w", "uncore_w", "gt_other_w", "dram_w", "rest_w"]
    out = {
        "file": Path(path).name, "rows": len(m),
        "status": m.status.value_counts().to_dict(),
        "mean_w": m[cols].mean().round(2).to_dict(),
        "p95_w": m[cols].quantile(0.95).round(2).to_dict(),
        "max_w": m[cols].max().round(2).to_dict(),
        "psys_vs_package_slope": round(slope, 3), "psys_intercept_w": round(icpt, 2),
        "psys_real": bool(slope > 0.5),
    }
    if not m.status.eq("Charging").any() and m.power_w.gt(0).any():
        out["gauge_power_mean_w"] = round(m.power_w.mean(), 2)
        out["gauge_minus_pkg_dram_w"] = round((m.power_w - m["package-0_w"] - m.dram_w).mean(), 2)
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / f"reports/rapl_{Path(path).stem}.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
