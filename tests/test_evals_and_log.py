from factory_agent.runlog import RunLog
from run_evals import CASES, grade


def test_grade_needs_every_group():
    expect = (("l3",), ("l3-m2", "press"))
    assert grade("Line L3 is worst because the hydraulic PRESS keeps failing.", expect) == (True, [])
    passed, missing = grade("Line L3 is worst.", expect)
    assert not passed and missing == [("l3-m2", "press")]


def test_cases_are_well_formed():
    ids = [c.id for c in CASES]
    assert len(ids) == len(set(ids))
    for case in CASES:
        assert case.question.strip()
        assert case.expect and all(group for group in case.expect)


def test_run_log_writes_markdown(tmp_path):
    log = RunLog(tmp_path / "runs" / "run.md", "claude-haiku-5-5")
    log.on_event("tool_call", {"name": "calculate_oee", "input": {"start_date": "2026-12-09"}})
    log.on_event("tool_result", {"name": "run_sql", "is_error": True, "preview": "QueryRejected: no"})
    log.write("Which line is worst?", "L3.", "claude-haiku-5-5 | 2 API calls")

    text = (tmp_path / "runs" / "run.md").read_text(encoding="utf-8")
    assert "## Question" in text and "Which line is worst?" in text
    assert "`calculate_oee`" in text and "QueryRejected" in text
    assert "### Answer" in text and "L3." in text
