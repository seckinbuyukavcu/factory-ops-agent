"""Read-only access to the factory database.

The agent is allowed to run SQL, so this module is the safety boundary:
- the SQLite file is opened in read-only mode (mode=ro) with query_only on,
- only a single SELECT / WITH statement is accepted,
- results are capped so a careless query cannot flood the model's context.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "factory.db"
MAX_ROWS = 200

_ALLOWED_START = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex)\b",
    re.IGNORECASE,
)


class QueryRejected(ValueError):
    """Raised when a query is not a single read-only SELECT."""


def connect(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Database not found at {path}. Run: python data/generate_data.py"
        )
    # as_uri() gives file:///C:/... on Windows and percent-encodes spaces and non-ASCII characters.
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    con.execute("PRAGMA query_only = ON")
    con.row_factory = sqlite3.Row
    return con


def validate_query(sql: str) -> str:
    """Return the cleaned query, or raise QueryRejected."""
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise QueryRejected("Empty query.")
    if ";" in cleaned:
        raise QueryRejected("Only one statement is allowed.")
    if not _ALLOWED_START.match(cleaned):
        raise QueryRejected("Only SELECT (or WITH ... SELECT) queries are allowed.")
    if _FORBIDDEN.search(cleaned):
        raise QueryRejected("The query contains a keyword that is not allowed in read-only mode.")
    return cleaned


def run_select(con: sqlite3.Connection, sql: str, max_rows: int = MAX_ROWS) -> dict:
    """Run a validated SELECT and return columns, rows and a truncated flag."""
    query = validate_query(sql)
    cur = con.execute(query)
    columns = [c[0] for c in cur.description or []]
    rows = cur.fetchmany(max_rows + 1)
    truncated = len(rows) > max_rows
    return {
        "columns": columns,
        "rows": [list(r) for r in rows[:max_rows]],
        "row_count": min(len(rows), max_rows),
        "truncated": truncated,
    }


def schema_description(con: sqlite3.Connection) -> dict:
    """Tables, columns and the date range covered by the data."""
    tables = {}
    for (name,) in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ):
        cols = [
            {"name": r["name"], "type": r["type"]}
            for r in con.execute(f"PRAGMA table_info({name})")
        ]
        tables[name] = cols
    first, last = con.execute("SELECT MIN(date), MAX(date) FROM production_log").fetchone()
    lines = [dict(r) for r in con.execute("SELECT line_id, name, product, ideal_cycle_time_s FROM lines")]
    machines = [dict(r) for r in con.execute("SELECT machine_id, line_id, name FROM machines")]
    return {
        "tables": tables,
        "data_range": {"first_date": first, "last_date": last},
        "lines": lines,
        "machines": machines,
        "notes": {
            "shifts": "A 06:00-14:00, B 14:00-22:00, C 22:00-06:00; 480 planned minutes each",
            "downtime_events.planned": "1 = planned stop (preventive maintenance), 0 = unplanned loss",
            "downtime_events.category": "failure | changeover | material_shortage | planned_maintenance",
        },
    }
