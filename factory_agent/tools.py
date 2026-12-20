"""Tools the agent can call, and the code that runs them.

Each tool has a JSON-schema definition (sent to Claude) and a Python handler
(run locally). Claude decides which tool to call; this module only executes
the call and returns the result as JSON text.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from . import db, metrics

DATE = {"type": "string", "description": "Date in YYYY-MM-DD format (inclusive)."}

TOOL_DEFINITIONS = [
    {
        "name": "get_schema",
        "description": (
            "Describe the factory database: tables, columns, production lines, machines, "
            "shift definitions and the date range the data covers. Call this first if you "
            "are unsure which dates or IDs exist."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "run_sql",
        "description": (
            "Run one read-only SQLite SELECT query against the factory database and get the "
            "rows back (max 200 rows). Use it for counts, breakdowns and trends, e.g. downtime "
            "by reason or scrap by shift. Prefer aggregated queries over raw rows. "
            "For OEE, MTBF or MTTR use the dedicated tools instead of computing them in SQL."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "A single SELECT or WITH ... SELECT statement."}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "calculate_oee",
        "description": (
            "Calculate OEE (availability x performance x quality) per production line for a "
            "date range, worst line first. Returns the components and the minutes/counts "
            "behind them, so you can explain which factor drives a low OEE."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "start_date": DATE,
                "end_date": DATE,
                "line_id": {"type": "string", "description": "Optional line filter, e.g. L3."},
            },
            "required": ["start_date", "end_date"],
            "additionalProperties": False,
        },
    },
    {
        "name": "machine_reliability",
        "description": (
            "Calculate MTBF (hours) and MTTR (minutes) per machine for a date range, with "
            "failure count and the most frequent failure reason. Least reliable machine first. "
            "Compare two date ranges to detect a machine that is getting worse."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "start_date": DATE,
                "end_date": DATE,
                "line_id": {"type": "string", "description": "Optional line filter, e.g. L3."},
                "machine_id": {"type": "string", "description": "Optional machine filter, e.g. L3-M2."},
            },
            "required": ["start_date", "end_date"],
            "additionalProperties": False,
        },
    },
    {
        "name": "save_report",
        "description": (
            "Save a finished Markdown report to the reports/ folder. Only call this when the "
            "user asks for a report or a written summary to keep."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short report title."},
                "markdown": {"type": "string", "description": "Full report body in Markdown."},
            },
            "required": ["title", "markdown"],
            "additionalProperties": False,
        },
    },
]


class ToolBox:
    """Executes tool calls against one database connection."""

    def __init__(self, con: sqlite3.Connection, reports_dir: Path | str = "reports"):
        self.con = con
        self.reports_dir = Path(reports_dir)

    def execute(self, name: str, tool_input: dict) -> tuple[str, bool]:
        """Run a tool. Returns (result_text, is_error)."""
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return f"Unknown tool: {name}", True
        try:
            result = handler(**(tool_input or {}))
            return json.dumps(result, ensure_ascii=False, default=str), False
        except (db.QueryRejected, ValueError, TypeError, sqlite3.Error) as exc:
            # Errors go back to Claude so it can correct the call and retry.
            return f"{type(exc).__name__}: {exc}", True

    # ----- handlers -----

    def _tool_get_schema(self) -> dict:
        return db.schema_description(self.con)

    def _tool_run_sql(self, query: str) -> dict:
        return db.run_select(self.con, query)

    def _tool_calculate_oee(self, start_date: str, end_date: str, line_id: str | None = None) -> list[dict]:
        return metrics.line_oee(self.con, start_date, end_date, line_id)

    def _tool_machine_reliability(
        self, start_date: str, end_date: str, line_id: str | None = None, machine_id: str | None = None
    ) -> list[dict]:
        return metrics.machine_reliability(self.con, start_date, end_date, line_id, machine_id)

    def _tool_save_report(self, title: str, markdown: str) -> dict:
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "report"
        path = self.reports_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}.md"
        path.write_text(f"# {title}\n\n{markdown}\n", encoding="utf-8")
        return {"saved_to": str(path)}
