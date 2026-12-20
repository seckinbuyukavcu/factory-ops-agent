import json
import sqlite3
from pathlib import Path

import pytest

from factory_agent import db
from factory_agent.tools import TOOL_DEFINITIONS, ToolBox


@pytest.mark.parametrize("sql", [
    "SELECT * FROM lines",
    "select count(*) from downtime_events;",
    "WITH t AS (SELECT 1 AS x) SELECT x FROM t",
    "SELECT replace(reason, ' ', '_') FROM downtime_events",
])
def test_allowed_queries(sql):
    assert db.validate_query(sql)


@pytest.mark.parametrize("sql", [
    "DELETE FROM lines",
    "UPDATE lines SET name = 'x'",
    "SELECT 1; DROP TABLE lines",
    "PRAGMA table_info(lines)",
    "ATTACH DATABASE 'x.db' AS x",
    "",
])
def test_rejected_queries(sql):
    with pytest.raises(db.QueryRejected):
        db.validate_query(sql)


def test_connection_is_read_only_even_without_validation(con):
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM lines")


def test_results_are_capped(con):
    result = db.run_select(con, "SELECT * FROM downtime_events", max_rows=10)
    assert result["row_count"] == 10 and result["truncated"] is True


def test_tool_definitions_match_handlers(con):
    box = ToolBox(con)
    for tool in TOOL_DEFINITIONS:
        assert hasattr(box, f"_tool_{tool['name']}"), tool["name"]
        assert tool["input_schema"]["type"] == "object"


def test_bad_sql_returns_error_to_model(con):
    text, is_error = ToolBox(con).execute("run_sql", {"query": "DROP TABLE lines"})
    assert is_error and "QueryRejected" in text


def test_unknown_tool(con):
    text, is_error = ToolBox(con).execute("launch_rocket", {})
    assert is_error


def test_calculate_oee_tool_returns_json(con):
    text, is_error = ToolBox(con).execute(
        "calculate_oee", {"start_date": "2026-12-09", "end_date": "2026-12-15"}
    )
    assert not is_error
    assert len(json.loads(text)) == 4


def test_save_report(con, tmp_path):
    box = ToolBox(con, reports_dir=tmp_path)
    text, is_error = box.execute("save_report", {"title": "Weekly OEE / L3", "markdown": "All good."})
    saved = json.loads(text)["saved_to"]
    assert not is_error
    assert Path(saved).read_text(encoding="utf-8").startswith("# Weekly OEE / L3")
