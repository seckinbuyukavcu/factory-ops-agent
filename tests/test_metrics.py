import pytest

from factory_agent import metrics


def test_oee_textbook_example():
    # 480 min shift, 30 min planned break, 45 min unplanned stops,
    # 1.0 s ideal cycle time, 19,271 parts, 18,848 good.
    r = metrics.oee_components(480, 30, 45, 1.0, 19_271, 18_848)
    assert r["availability"] == pytest.approx(405 / 450, abs=1e-4)
    assert r["performance"] == pytest.approx(19_271 / (405 * 60), abs=1e-4)
    assert r["quality"] == pytest.approx(18_848 / 19_271, abs=1e-4)
    assert r["oee"] == pytest.approx(r["availability"] * r["performance"] * r["quality"], abs=1e-3)


def test_oee_no_production_is_zero_not_crash():
    assert metrics.oee_components(480, 0, 480, 1.0, 0, 0)["oee"] == 0.0


def test_performance_capped_at_100_percent():
    assert metrics.oee_components(60, 0, 0, 1.0, 10_000, 10_000)["performance"] == 1.0


def test_mtbf_mttr():
    r = metrics.mtbf_mttr(operating_minutes=6000, failures=4, repair_minutes=120)
    assert r == {"failures": 4, "mtbf_hours": 25.0, "mttr_minutes": 30.0}


def test_mtbf_with_no_failures():
    assert metrics.mtbf_mttr(6000, 0, 0)["mtbf_hours"] is None


def test_line_oee_on_generated_data(con):
    rows = metrics.line_oee(con, "2026-11-16", "2026-12-15")
    assert {r["line_id"] for r in rows} == {"L1", "L2", "L3", "L4"}
    assert rows == sorted(rows, key=lambda r: r["oee"])  # worst first
    assert all(0 < r["oee"] < 1 for r in rows)


def test_planted_story_press_degrades(con):
    before = metrics.machine_reliability(con, "2026-11-16", "2026-12-05", machine_id="L3-M2")[0]
    after = metrics.machine_reliability(con, "2026-12-06", "2026-12-15", machine_id="L3-M2")[0]
    assert after["mtbf_hours"] < before["mtbf_hours"]
    assert after["mttr_minutes"] > before["mttr_minutes"]


def test_reversed_dates_rejected(con):
    with pytest.raises(ValueError):
        metrics.line_oee(con, "2026-12-15", "2026-11-16")
