"""Load-pulse test on battery power: rest -> full CPU load -> rest, at chosen states of charge.

The voltage step at load on/off divided by the current step gives the pack's resistance at that
state of charge (current I = P / V from the gauge). A weak cell shows up as resistance rising
sharply at low charge. The 1 Hz logger (src/logger.py) must be running; this script only applies
the load and writes event times to data/logs/events.csv.

Usage: python src/pulse.py --at 60 50 30 15 [--rest 90 --load 60 --after 150]
Safety: skips while on AC, never starts below --floor (default 13 %), stops the load early if the
shown charge falls below the floor or the pack voltage sags below --vmin (default 14.2 V; deaths were at 13.87-14.01 V).
"""
import argparse
import csv
import multiprocessing as mp
import os
import time
from pathlib import Path

BAT = "/sys/class/power_supply/BAT1"
EVENTS = Path(__file__).resolve().parents[1] / "data/logs/events.csv"


def rd(p):
    with open(f"{BAT}/{p}") as f:
        return f.read().strip()


def pct():
    return int(rd("capacity"))


def on_battery():
    return rd("status") == "Discharging"


def burn(stop_at):
    x = 0
    while time.time() < stop_at:
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF


def event(kind, target, note=""):
    EVENTS.parent.mkdir(parents=True, exist_ok=True)
    new = not EVENTS.exists()
    with open(EVENTS, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "kind", "target_pct", "pct", "note"])
        w.writerow([round(time.time(), 2), kind, target, pct(), note])


def run_pulse(target, rest, load, after, floor, vmin):
    event("rest_start", target)
    time.sleep(rest)
    stop_at = time.time() + load
    procs = [mp.Process(target=burn, args=(stop_at,)) for _ in range(os.cpu_count() or 4)]
    event("load_on", target)
    for p in procs:
        p.start()
    while any(p.is_alive() for p in procs):
        v = int(rd("voltage_now")) / 1e6
        why = "below floor" if pct() < floor else (f"pack {v:.3f} V < {vmin} V" if v < vmin else "")
        if why:
            for p in procs:
                p.terminate()
            event("load_abort", target, why)
            break
        time.sleep(0.5)
    event("load_off", target)
    time.sleep(after)
    event("rest_end", target)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--at", type=int, nargs="+", required=True)
    ap.add_argument("--rest", type=float, default=90)
    ap.add_argument("--load", type=float, default=60)
    ap.add_argument("--after", type=float, default=150)
    ap.add_argument("--floor", type=int, default=13)
    ap.add_argument("--vmin", type=float, default=14.2, help="stop the load if the pack sags below this (deaths seen at 13.87-14.01 V)")
    a = ap.parse_args()
    todo = sorted({t for t in a.at if t >= a.floor}, reverse=True)
    while todo:
        if not on_battery():
            time.sleep(30)
            continue
        p = pct()
        while len(todo) > 1 and p <= todo[1]:   # already below the next target too: skip the higher one
            todo.pop(0)
        if p <= todo[0]:
            run_pulse(todo.pop(0), a.rest, a.load, a.after, a.floor, a.vmin)
        else:
            time.sleep(20)


if __name__ == "__main__":
    main()
