"""Manufacturing KPIs: OEE, MTBF and MTTR.

The formulas live here, in plain Python, instead of being left to the model.
Language models are good at deciding *what* to calculate and bad at doing
long arithmetic reliably, so the agent calls these functions as tools.

Definitions used:
    planned production time = planned minutes - planned stops
    run time                = planned production time - unplanned stops
    availability            = run time / planned production time
    performance             = (ideal cycle time x total count) / run time
    quality                 = good count / total count
    OEE                     = availability x performance x quality

    MTBF = operating time / number of failures
    MTTR = total repair time / number of failures
"""
from __future__ import annotations

import sqlite3
from datetime import date


# ---------- pure formulas (unit-tested) ----------

def oee_components(
    planned_minutes: float,
    planned_stop_minutes: float,
    unplanned_stop_minutes: float,
    ideal_cycle_time_s: float,
    total_count: int,
    good_count: int,
) -> dict:
    planned_production = planned_minutes - planned_stop_minutes
    run_time = planned_production - unplanned_stop_minutes
    if planned_production <= 0 or run_time <= 0 or total_count <= 0:
        return {"availability": 0.0, "performance": 0.0, "quality": 0.0, "oee": 0.0}
    availability = run_time / planned_production
    performance = min(1.0, (ideal_cycle_time_s * total_count) / (run_time * 60))
    quality = good_count / total_count
    return {
        "availability": round(availability, 4),
        "performance": round(performance, 4),
        "quality": round(quality, 4),
        "oee": round(availability * performance * quality, 4),
    }


def mtbf_mttr(operating_minutes: float, failures: int, repair_minutes: float) -> dict:
    if failures == 0:
        return {"failures": 0, "mtbf_hours": None, "mttr_minutes": None}
    return {
        "failures": failures,
        "mtbf_hours": round(operating_minutes / failures / 60, 2),
        "mttr_minutes": round(repair_minutes / failures, 1),
    }


# ---------- database-backed calculations ----------

def _check_dates(start_date: str, end_date: str) -> None:
    s, e = date.fromisoformat(start_date), date.fromisoformat(end_date)
    if s > e:
        raise ValueError("start_date must be on or before end_date")


def line_oee(con: sqlite3.Connection, start_date: str, end_date: str, line_id: str | None = None) -> list[dict]:
    """OEE per line for an inclusive date range, worst line first."""
    _check_dates(start_date, end_date)
    params: list = [start_date, end_date]
    line_filter = ""
    if line_id:
        line_filter = "AND l.line_id = ?"
        params.append(line_id)

    rows = con.execute(
        f"""
        SELECT l.line_id, l.name, l.ideal_cycle_time_s,
               SUM(p.planned_minutes) AS planned_minutes,
               SUM(p.total_count)     AS total_count,
               SUM(p.good_count)      AS good_count
        FROM lines l
        JOIN production_log p ON p.line_id = l.line_id
        WHERE p.date BETWEEN ? AND ? {line_filter}
        GROUP BY l.line_id
        """,
        params,
    ).fetchall()

    results = []
    for r in rows:
        planned_stop, unplanned_stop = con.execute(
            """
            SELECT COALESCE(SUM(CASE WHEN planned = 1 THEN duration_min END), 0),
                   COALESCE(SUM(CASE WHEN planned = 0 THEN duration_min END), 0)
            FROM downtime_events
            WHERE line_id = ? AND date BETWEEN ? AND ?
            """,
            (r["line_id"], start_date, end_date),
        ).fetchone()
        comp = oee_components(
            r["planned_minutes"], planned_stop, unplanned_stop,
            r["ideal_cycle_time_s"], r["total_count"], r["good_count"],
        )
        results.append({
            "line_id": r["line_id"],
            "line_name": r["name"],
            **comp,
            "planned_minutes": r["planned_minutes"],
            "planned_stop_minutes": round(planned_stop, 1),
            "unplanned_stop_minutes": round(unplanned_stop, 1),
            "total_count": r["total_count"],
            "good_count": r["good_count"],
        })
    return sorted(results, key=lambda x: x["oee"])


def machine_reliability(
    con: sqlite3.Connection, start_date: str, end_date: str,
    line_id: str | None = None, machine_id: str | None = None,
) -> list[dict]:
    """MTBF / MTTR per machine, least reliable (most failures) first."""
    _check_dates(start_date, end_date)
    where, params = ["1=1"], []
    if line_id:
        where.append("m.line_id = ?")
        params.append(line_id)
    if machine_id:
        where.append("m.machine_id = ?")
        params.append(machine_id)

    machines = con.execute(
        f"SELECT machine_id, line_id, name FROM machines m WHERE {' AND '.join(where)}", params
    ).fetchall()

    results = []
    for m in machines:
        planned_minutes = con.execute(
            "SELECT COALESCE(SUM(planned_minutes), 0) FROM production_log WHERE line_id = ? AND date BETWEEN ? AND ?",
            (m["line_id"], start_date, end_date),
        ).fetchone()[0]
        planned_stop = con.execute(
            "SELECT COALESCE(SUM(duration_min), 0) FROM downtime_events WHERE line_id = ? AND planned = 1 AND date BETWEEN ? AND ?",
            (m["line_id"], start_date, end_date),
        ).fetchone()[0]
        failures, repair = con.execute(
            "SELECT COUNT(*), COALESCE(SUM(duration_min), 0) FROM downtime_events "
            "WHERE machine_id = ? AND category = 'failure' AND date BETWEEN ? AND ?",
            (m["machine_id"], start_date, end_date),
        ).fetchone()
        top_reason = con.execute(
            "SELECT reason, COUNT(*) AS n FROM downtime_events "
            "WHERE machine_id = ? AND category = 'failure' AND date BETWEEN ? AND ? "
            "GROUP BY reason ORDER BY n DESC LIMIT 1",
            (m["machine_id"], start_date, end_date),
        ).fetchone()
        operating = planned_minutes - planned_stop - repair
        results.append({
            "machine_id": m["machine_id"],
            "line_id": m["line_id"],
            "machine_name": m["name"],
            **mtbf_mttr(operating, failures, repair),
            "total_repair_minutes": round(repair, 1),
            "top_failure_reason": top_reason["reason"] if top_reason else None,
        })
    return sorted(results, key=lambda x: (-x["failures"], -(x["total_repair_minutes"])))
