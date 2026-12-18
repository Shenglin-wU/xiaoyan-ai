"""Phase 4 — the general `make_table` skill (pasted rows -> CSV/Excel artifact).

Characterization tests that lock the behaviour:
  (1) the tabular-block parser — delimiter detection, instruction-line dropping;
  (2) precondition — a table cue AND a parseable block, NOT paste/routine/calc;
  (3) execution builds a real artifact and presents it (honest failure path);
  (4) mutual exclusivity with every other skill;
  (5) registration as an enabled tier-2 tool-type skill.

Execution goes through the real executor + make_table tool + artifact store (no
mock).
"""

from __future__ import annotations

import pytest

from app.agent import router
from app.agent.skills import make_table as mt
from app.agent.skills import registry as skill_registry
from app.artifacts import model, store


@pytest.fixture(autouse=True)
def _registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


# ── (1) tabular-block parser ────────────────────────────────────────────────
def test_parse_comma_block_drops_instruction_line():
    rows = mt._parse_tabular_block("幫我做成excel：\n名稱,數量\n蘋果,12\n香蕉,8")
    assert rows == [["名稱", "數量"], ["蘋果", "12"], ["香蕉", "8"]]


def test_parse_tab_block():
    assert mt._parse_tabular_block("這些整理成表格\nA\t1\nB\t2") == [["A", "1"], ["B", "2"]]


@pytest.mark.parametrize("msg", ["只有一行 1,2", "完全沒有分隔的一段文字", ""])
def test_parse_returns_none_without_a_table(msg):
    assert mt._parse_tabular_block(msg) is None


# ── (2) precondition ────────────────────────────────────────────────────────
@pytest.mark.parametrize("msg", [
    "幫我做成excel：\n名稱,數量\n蘋果,12\n香蕉,8",
    "這些整理成表格\nA\t1\nB\t2",
    "做成csv\n蘋果,12\n香蕉,8",
])
def test_eligible_for_paste_plus_cue(msg):
    assert mt._eligible(msg, {}) is True


@pytest.mark.parametrize("msg", [
    "名稱,數量\n蘋果,12\n香蕉,8",        # rows but no "make a table" cue
    "幫我做一張表",                      # cue but no pasted rows
    "幫我算這幾個的平均 35 42",           # calc owns it
    "幫我寫一篇貼文",
])
def test_not_eligible(msg):
    assert mt._eligible(msg, {}) is False


def test_wants_excel_detection():
    assert mt._wants_excel("做成excel") is True
    assert mt._wants_excel("做成CSV") is False


# ── (3) execution builds a real artifact ────────────────────────────────────
def test_run_builds_csv_artifact():
    env = mt.run("做成csv\n名稱,數量\n蘋果,12\n香蕉,8", "c1")
    assert env is not None and env["meta"]["reason"] == "make_table"
    assert env["meta"]["table"]["format"] == "csv" and env["meta"]["table"]["row_count"] == 3
    aid = env["context_update"]["artifacts"][0]
    art = store.get(aid)
    assert art is not None and art.type == model.CSV
    assert "蘋果" in env["friendly_message"]


def test_run_builds_xlsx_when_excel_requested():
    env = mt.run("做成excel\nA,1\nB,2", "c1")
    aid = env["context_update"]["artifacts"][0]
    assert store.get(aid).type == model.XLSX


# ── (4) mutual exclusivity ──────────────────────────────────────────────────
def test_table_request_owns_make_table_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import read_document as rd
    from app.agent.skills import style_learning_from_paste as paste
    from app.agent.skills import router as skill_router

    msg = "幫我做成excel：\n名稱,數量\n蘋果,12\n香蕉,8"
    assert mt._eligible(msg, {}) is True
    assert calc._eligible(msg, {}) is False
    assert rd._eligible(msg, {}) is False
    assert paste._eligible(msg, {}) is False
    assert not skill_router.select(
        msg, {"conversation_id": "c1"}, candidates=skill_registry.tier_specs(1)).is_skill
    assert router._task_skill_eligible("make_table", msg, None, None)


# ── (5) registration ────────────────────────────────────────────────────────
def test_registered_as_enabled_tier2_tool():
    spec = skill_registry.get("make_table")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2
    assert spec.steps.is_valid()
    assert spec in skill_registry.tier_specs(2)
    assert spec not in skill_registry.tier_specs(1)
