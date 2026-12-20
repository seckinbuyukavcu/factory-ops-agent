"""Generate a synthetic factory database (SQLite) for the Factory Ops Agent.

All data is fictional. The generator is seeded, so every run produces the same
database. Two "stories" are planted in the data for the agent to discover:

1. Line L3's press (L3-M2) degrades over the last 10 days: failures become more
   frequent and repairs take longer, which pulls down L3's availability and OEE.
2. Line L1 has a scrap problem on the night shift (C): parts out of tolerance.

Usage:
    python data/generate_data.py                 # writes data/factory.db
    python data/generate_data.py --out other.db --days 30 --end-date 2026-12-15
"""
from __future__ import annotations

import argparse
import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE lines (
    line_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    product TEXT NOT NULL,
    ideal_cycle_time_s REAL NOT NULL      -- seconds per part at ideal speed
);

CREATE TABLE machines (
    machine_id TEXT PRIMARY KEY,
    line_id TEXT NOT NULL REFERENCES lines(line_id),
    name TEXT NOT NULL
);

CREATE TABLE production_log (
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL,                   -- YYYY-MM-DD
    shift TEXT NOT NULL,                  -- A 06-14, B 14-22, C 22-06
    line_id TEXT NOT NULL REFERENCES lines(line_id),
    planned_minutes INTEGER NOT NULL,     -- scheduled shift time
    total_count INTEGER NOT NULL,         -- parts produced
    good_count INTEGER NOT NULL           -- parts that passed quality
);

CREATE TABLE downtime_events (
    id INTEGER PRIMARY KEY,
    machine_id TEXT NOT NULL REFERENCES machines(machine_id),
    line_id TEXT NOT NULL REFERENCES lines(line_id),
    date TEXT NOT NULL,
    shift TEXT NOT NULL,
    start_ts TEXT NOT NULL,               -- ISO timestamp
    duration_min REAL NOT NULL,
    category TEXT NOT NULL,               -- failure | changeover | material_shortage | planned_maintenance
    reason TEXT NOT NULL,
    planned INTEGER NOT NULL              -- 1 = planned stop (excluded from availability loss)
);

CREATE TABLE scrap_events (
    id INTEGER PRIMARY KEY,
    line_id TEXT NOT NULL REFERENCES lines(line_id),
    date TEXT NOT NULL,
    shift TEXT NOT NULL,
    part_no TEXT NOT NULL,
    qty INTEGER NOT NULL,
    reason TEXT NOT NULL
);

CREATE INDEX idx_prod_date ON production_log(date, line_id);
CREATE INDEX idx_down_date ON downtime_events(date, line_id, machine_id);
CREATE INDEX idx_scrap_date ON scrap_events(date, line_id);
"""

LINES = [
    # line_id, name, product, ideal cycle time (s), part number
    ("L1", "Line 1 - Turbo Housing Machining", "Turbo housing", 45.0, "TH-4410"),
    ("L2", "Line 2 - Actuator Assembly", "Electric actuator", 30.0, "EA-2207"),
    ("L3", "Line 3 - Valve Body Pressing", "EGR valve body", 20.0, "VB-1185"),
    ("L4", "Line 4 - Final Test & Pack", "Tested valve module", 25.0, "VM-3302"),
]

MACHINES = {
    "L1": [("L1-M1", "CNC Lathe"), ("L1-M2", "CNC Mill"), ("L1-M3", "Wash Station")],
    "L2": [("L2-M1", "Screwdriving Robot"), ("L2-M2", "Leak Tester"), ("L2-M3", "Labeler")],
    "L3": [("L3-M1", "Feeder"), ("L3-M2", "Hydraulic Press"), ("L3-M3", "Deburring Cell")],
    "L4": [("L4-M1", "End-of-Line Tester"), ("L4-M2", "Vision Inspection"), ("L4-M3", "Packing Robot")],
}

SHIFTS = {"A": 6, "B": 14, "C": 22}  # start hour
SHIFT_MINUTES = 480

FAILURE_REASONS = {
    "CNC Lathe": ["Tool breakage", "Spindle overheating", "Coolant pump fault"],
    "CNC Mill": ["Tool breakage", "Axis servo alarm", "Chip conveyor jam"],
    "Wash Station": ["Nozzle clog", "Heater fault"],
    "Screwdriving Robot": ["Screw feeder jam", "Torque sensor error"],
    "Leak Tester": ["Seal wear", "Pressure sensor drift"],
    "Labeler": ["Label jam", "Printer head fault"],
    "Feeder": ["Part jam", "Vibration bowl fault"],
    "Hydraulic Press": ["Hydraulic pressure drop", "Bearing noise / vibration", "Oil leak"],
    "Deburring Cell": ["Brush wear", "Gripper fault"],
    "End-of-Line Tester": ["Fixture misalignment", "Test station comms error"],
    "Vision Inspection": ["Camera calibration", "Lighting fault"],
    "Packing Robot": ["Gripper fault", "Box magazine empty sensor"],
}

SCRAP_REASONS = ["Dimension out of tolerance", "Surface defect", "Porosity", "Assembly error", "Damaged in handling"]


def _fail_rate(machine_id: str, day_idx: int, days: int) -> float:
    """Expected unplanned failures per shift for one machine."""
    base = 0.18
    if machine_id == "L3-M2" and day_idx >= days - 10:
        # Degradation story: failure rate climbs over the last 10 days.
        progress = (day_idx - (days - 10) + 1) / 10
        return base + 0.9 * progress
    return base


def _repair_minutes(rng: random.Random, machine_id: str, day_idx: int, days: int) -> float:
    mean = 22.0
    if machine_id == "L3-M2" and day_idx >= days - 10:
        mean = 45.0
    return round(max(5.0, rng.expovariate(1 / mean)), 1)


def _poisson(rng: random.Random, lam: float) -> int:
    # Knuth's algorithm; fine for small lambda.
    import math

    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def generate(out: Path, days: int = 30, end_date: date = date(2026, 12, 15), seed: int = 42) -> Path:
    rng = random.Random(seed)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    con = sqlite3.connect(out)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO lines VALUES (?,?,?,?)", [l[:4] for l in LINES])
    con.executemany(
        "INSERT INTO machines VALUES (?,?,?)",
        [(mid, lid, name) for lid, ms in MACHINES.items() for mid, name in ms],
    )

    start_date = end_date - timedelta(days=days - 1)
    for day_idx in range(days):
        d = start_date + timedelta(days=day_idx)
        ds = d.isoformat()
        for shift, start_hour in SHIFTS.items():
            shift_start = datetime(d.year, d.month, d.day, start_hour)
            for line_id, _name, _product, ict, part_no in LINES:
                planned_stop = 0.0
                unplanned_stop = 0.0
                events = []

                # Planned maintenance: each line once a week, on shift A.
                if shift == "A" and d.weekday() == {"L1": 0, "L2": 1, "L3": 2, "L4": 3}[line_id]:
                    mid = MACHINES[line_id][0][0]
                    events.append((mid, 0.0, 60.0, "planned_maintenance", "Weekly preventive maintenance", 1))
                    planned_stop += 60.0

                # Changeovers.
                if rng.random() < 0.35:
                    dur = round(rng.uniform(15, 35), 1)
                    events.append((MACHINES[line_id][0][0], rng.uniform(60, 300), dur, "changeover", "Product changeover", 0))
                    unplanned_stop += dur

                # Material shortages.
                if rng.random() < 0.08:
                    dur = round(rng.uniform(10, 40), 1)
                    events.append((MACHINES[line_id][0][0], rng.uniform(30, 400), dur, "material_shortage", "Waiting for components", 0))
                    unplanned_stop += dur

                # Machine failures.
                for mid, mname in MACHINES[line_id]:
                    for _ in range(_poisson(rng, _fail_rate(mid, day_idx, days))):
                        dur = _repair_minutes(rng, mid, day_idx, days)
                        reasons = FAILURE_REASONS[mname]
                        if mid == "L3-M2" and day_idx >= days - 10:
                            reason = rng.choice(["Bearing noise / vibration", "Bearing noise / vibration", "Hydraulic pressure drop"])
                        else:
                            reason = rng.choice(reasons)
                        events.append((mid, rng.uniform(0, 450), dur, "failure", reason, 0))
                        unplanned_stop += dur

                # Keep the shift physically possible: if unplanned stops would
                # exceed the shift, shrink them proportionally so events and
                # production counts stay consistent.
                cap = SHIFT_MINUTES - planned_stop - 30
                if unplanned_stop > cap:
                    factor = cap / unplanned_stop
                    events = [
                        (m, o, round(du * factor, 1) if not p else du, c, r, p)
                        for m, o, du, c, r, p in events
                    ]
                    unplanned_stop = sum(du for _, _, du, _, _, p in events if not p)

                for mid, offset, dur, cat, reason, planned in events:
                    ts = (shift_start + timedelta(minutes=offset)).isoformat(timespec="minutes")
                    con.execute(
                        "INSERT INTO downtime_events (machine_id, line_id, date, shift, start_ts, duration_min, category, reason, planned)"
                        " VALUES (?,?,?,?,?,?,?,?,?)",
                        (mid, line_id, ds, shift, ts, dur, cat, reason, planned),
                    )

                run_minutes = SHIFT_MINUTES - planned_stop - unplanned_stop
                speed = rng.uniform(0.86, 0.97)
                total = int(run_minutes * 60 / ict * speed)

                scrap_rate = rng.uniform(0.005, 0.02)
                if line_id == "L1" and shift == "C":
                    scrap_rate = rng.uniform(0.04, 0.08)  # night-shift scrap story
                scrap = int(round(total * scrap_rate))
                good = total - scrap

                con.execute(
                    "INSERT INTO production_log (date, shift, line_id, planned_minutes, total_count, good_count) VALUES (?,?,?,?,?,?)",
                    (ds, shift, line_id, SHIFT_MINUTES, total, good),
                )

                # Split the scrap into reasoned events that sum to the defect count.
                remaining = scrap
                while remaining > 0:
                    qty = min(remaining, rng.randint(1, max(1, scrap // 2 or 1)))
                    if line_id == "L1" and shift == "C" and rng.random() < 0.75:
                        reason = "Dimension out of tolerance"
                    else:
                        reason = rng.choice(SCRAP_REASONS)
                    con.execute(
                        "INSERT INTO scrap_events (line_id, date, shift, part_no, qty, reason) VALUES (?,?,?,?,?,?)",
                        (line_id, ds, shift, part_no, qty, reason),
                    )
                    remaining -= qty

    con.commit()
    con.close()
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "factory.db")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--end-date", type=date.fromisoformat, default=date(2026, 12, 15))
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    path = generate(args.out, args.days, args.end_date, args.seed)
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
