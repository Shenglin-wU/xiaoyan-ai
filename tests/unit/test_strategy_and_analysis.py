"""Strategy planner + data analysis unit tests (offline)."""

from app.agent import data_analysis as da
from app.agent import strategy_planner as sp


# --- strategy planner ---
def test_research_intent_gets_official_first_with_fallbacks():
    plan = sp.plan({"intent": "research_and_analyze",
                    "requested_outputs": ["均價"], "entities": {"data_type": "實價登錄"}})
    assert plan["primary_strategy"] == sp.OFFICIAL_STRUCTURED
    assert sp.WEB_READ in plan["fallback_strategies"]
    assert sp.SECONDARY_SOURCE in plan["fallback_strategies"]
    assert plan["max_strategy_switches"] == 3


def test_next_strategy_respects_switch_budget():
    plan = sp.plan({"intent": "research", "requested_outputs": ["x"]})
    assert sp.next_strategy(plan, 0) == sp.WEB_READ
    assert sp.next_strategy(plan, 1) == sp.BROWSER_FORM
    # budget is 3 → after 3 switches, no more
    assert sp.next_strategy(plan, 3) is None
    assert sp.exhausted(plan, 3)


def test_non_research_uses_channel_ladder():
    plan = sp.plan({"intent": "file_op"})
    assert plan["primary_strategy"] == sp.LOCAL_DATA


# --- data analysis ---
def test_parse_number_messy_inputs():
    assert da.parse_number("1,234.5") == 1234.5
    assert da.parse_number("３５") == 35.0          # full-width
    assert da.parse_number("35.2萬") == 352000.0
    assert da.parse_number("1.2億") == 120000000.0
    assert da.parse_number("$1,200 元") == 1200.0
    assert da.parse_number("約 3,500 元/坪") == 3500.0
    assert da.parse_number("無") is None
    assert da.parse_number(None) is None


def test_analyze_computes_stats_and_handles_empty():
    a = da.analyze(["100", "200", "300", "無", None])
    assert a["count"] == 3
    assert a["mean"] == 200.0 and a["median"] == 200.0
    assert a["min"] == 100.0 and a["max"] == 300.0
    empty = da.analyze(["", "x", None])
    assert empty["count"] == 0 and empty["mean"] is None


def test_grouped_analyze_separates_types():
    records = [
        {"type": "每坪單價", "v": "35.2萬"},
        {"type": "每坪單價", "v": "36萬"},
        {"type": "總價", "v": "1200萬"},
    ]
    grouped = da.grouped_analyze(records, group_key=lambda r: r["type"],
                                 value_key=lambda r: r["v"])
    assert grouped["每坪單價"]["count"] == 2
    assert grouped["總價"]["count"] == 1
    # the two types are NOT averaged together
    assert grouped["每坪單價"]["mean"] != grouped["總價"]["mean"]


def test_default_average_report_for_jun_jia():
    rep = da.default_average_report(["35.2萬", "36萬", "34.8萬"])
    assert rep["has_data"] and rep["sample_count"] == 3
    assert rep["primary_metric"] == "mean"
    assert rep["mean"] and rep["median"]
