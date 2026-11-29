"""1 Hz logger of battery, temperatures and load from sysfs/procfs (no root).

Writes data/logs/log_YYYY-MM-DD.csv (one file per local day, appended). The pack gauge itself
refreshes power/voltage about every 2-3 s, so 1 Hz sampling sees every gauge update.
Usage: python src/logger.py [--seconds N] [--period 1.0] [--out data/logs] [--tag name]
"""
import argparse
import csv
import glob
import os
import time
from pathlib import Path

BAT = "/sys/class/power_supply/BAT1"
AC = "/sys/class/power_supply/ACAD/online"
GPU = "/sys/bus/pci/devices/0000:01:00.0/power/runtime_status"
BACKLIGHT = "/sys/class/backlight/intel_backlight/brightness"


def rd(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def hwmon_temps():
    out = {}
    for h in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        name = rd(f"{h}/name")
        for t in sorted(glob.glob(f"{h}/temp*_input")):
            n = os.path.basename(t).split("_")[0]
            if name == "coretemp" and n != "temp1":   # temp1 = package; cores kept out to keep the file small
                continue
            out[f"t_{name}_{n}"] = int(rd(t, "0")) / 1000
    for z in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        typ = rd(f"{z}/type")
        if typ.startswith("SEN") or typ == "B0D4":
            out[f"t_{typ}"] = int(rd(f"{z}/temp", "0")) / 1000
    return out


def cpu_times():
    f = rd("/proc/stat").splitlines()[0].split()[1:]
    v = list(map(int, f))
    idle = v[3] + v[4]
    return idle, sum(v)


def cpu_freq_mhz():
    fs = [int(rd(p, "0")) for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq")]
    return round(sum(fs) / len(fs) / 1000) if fs else 0


def sample(prev):
    idle, tot = cpu_times()
    util = 0.0 if prev is None else 100 * (1 - (idle - prev[0]) / max(tot - prev[1], 1))
    row = {
        "ts": round(time.time(), 2),
        "status": rd(f"{BAT}/status"), "ac": rd(AC),
        "pct": rd(f"{BAT}/capacity"),
        "energy_wh": int(rd(f"{BAT}/energy_now", "0")) / 1e6,
        "power_w": int(rd(f"{BAT}/power_now", "0")) / 1e6,
        "voltage_v": int(rd(f"{BAT}/voltage_now", "0")) / 1e6,
        "cpu_util": round(util, 1), "cpu_mhz": cpu_freq_mhz(),
        "gpu": rd(GPU), "backlight": rd(BACKLIGHT),
        "epp": rd("/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference"),
    }
    row.update(hwmon_temps())
    return row, (idle, tot)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=0, help="0 = run forever")
    ap.add_argument("--period", type=float, default=1.0)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "data/logs"))
    ap.add_argument("--tag", default="log")
    a = ap.parse_args()
    Path(a.out).mkdir(parents=True, exist_ok=True)
    _, prev = sample(None)
    t_end = time.time() + a.seconds if a.seconds else float("inf")
    nxt = time.time() + a.period
    while time.time() < t_end:
        time.sleep(max(0.0, nxt - time.time()))
        nxt += a.period
        if time.time() - nxt > a.period:   # woke from suspend: do not replay the missed samples
            nxt = time.time() + a.period
        row, prev = sample(prev)
        path = Path(a.out) / f"{a.tag}_{time.strftime('%Y-%m-%d')}.csv"
        new = not path.exists()
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(row))
            if new:
                w.writeheader()
            w.writerow(row)


if __name__ == "__main__":
    main()
