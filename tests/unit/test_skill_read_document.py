"""Phase 4 — the general `read_document` skill (read a named file via the qualified
file_read_document tool).

Characterization tests that lock the behaviour:
  (1) path extraction — drive-letter / UNC paths with a supported extension only;
  (2) precondition — a pure read of a named document, NOT a paste/routine/calc
      request and NOT an analysis/summary ask (those need the model -> general loop);
  (3) execution presents extracted content honestly (denied/not-found stays honest);
  (4) mutual exclusivity with every other skill;
  (5) registration as an enabled tier-2 tool-type skill.

Execution goes through the real executor + tool (no mock); a tmp dir is authorized
as an output workspace so the read gate passes.
"""

from __future__ import annotations

import pytest

from app.agent import router
from app.agent.skills import read_document as rd
from app.agent.skills import registry as skill_registry
from app.db import database


@pytest.fixture(autouse=True)
def _registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


# ── (1) path extraction ─────────────────────────────────────────────────────
@pytest.mark.parametrize("msg,expected", [
    ("幫我讀 C:\\Users\\me\\報表.xlsx", "C:\\Users\\me\\報表.xlsx"),
    ("打開 D:/客戶/合約.pdf 看看", "D:/客戶/合約.pdf"),
    ("讀一下 \\\\nas\\share\\名單.csv", "\\\\nas\\share\\名單.csv"),
    ("幫我寫貼文", None),                 # no path
    ("看看 https://x.com/a.pdf", None),   # a URL is not a local path
    ("讀 報表.xlsx", None),               # bare filename (not resolvable) is not matched
])
def test_extract_doc_path(msg, expected):
    assert rd._extract_doc_path(msg) == expected


# ── (2) precondition ────────────────────────────────────────────────────────
@pytest.mark.parametrize("msg", [
    "幫我讀 C:\\Users\\me\\Desktop\\報表.xlsx",
    "打開 D:\\客戶\\合約.pdf 看看內容",
    "讀一下 C:\\temp\\名單.csv",
])
def test_eligible_for_pure_read(msg):
    assert rd._eligible(msg, {}) is True


@pytest.mark.parametrize("msg", [
    "幫我摘要 C:\\report.pdf",            # analysis verb -> general loop
    "幫我分析 C:\\data.xlsx 的趨勢",       # analysis verb
    "C:\\report.pdf",                     # path but no read verb
    "幫我寫一篇貼文",                      # no path
    "幫我算這幾個的平均 35 42",            # calc owns it
])
def test_not_eligible(msg):
    assert rd._eligible(msg, {}) is False


# ── (3) execution presents real content / honest failure ────────────────────
def test_run_reads_real_csv_content(tmp_path):
    database.add_workspace("ws", str(tmp_path), "output")
    csv_path = tmp_path / "名單.csv"
    csv_path.write_text("名稱,數量\n蘋果,12\n香蕉,8\n", encoding="utf-8")
    env = rd.run(f"幫我讀 {csv_path}", "c1")
    assert env is not None and env["meta"]["reason"] == "read_document"
    assert env["meta"]["document"]["kind"] == "csv"
    assert "蘋果" in env["friendly_message"] and "香蕉" in env["friendly_message"]


def test_run_blocked_path_is_honest():
    # a system/sensitive (blacklisted) path is denied; the skill surfaces it honestly
    # (the safety gate blocks it -> error_type blocked_by_safety, reason in detail).
    env = rd.run(r"讀 C:\Users\example\AppData\Roaming\app\data.csv", "c1")
    assert env is not None and env["meta"]["reason"] == "read_document_failed"
    # The gate's detail is now a sentence naming the place; the code rides with it.
    assert env["meta"]["error_type"] == "blocked_by_safety"
    assert "AppData" in env["meta"]["error_detail"]
    assert "系統或敏感" in env["friendly_message"]   # honest message, not a raw code


# ── (4) mutual exclusivity ──────────────────────────────────────────────────
def test_read_request_owns_read_document_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import social_image_asset as image
    from app.agent.skills import style_learning_from_paste as paste
    from app.agent.skills import style_learning_from_profile as profile
    from app.agent.skills import router as skill_router

    msg = "幫我讀 C:\\Users\\me\\Desktop\\報表.xlsx"
    assert rd._eligible(msg, {}) is True
    assert calc._eligible(msg, {}) is False
    assert paste._eligible(msg, {}) is False
    assert profile._eligible(msg, {}) is False
    assert image._eligible(msg, {}) is False
    assert not skill_router.select(
        msg, {"conversation_id": "c1"}, candidates=skill_registry.tier_specs(1)).is_skill
    assert router._task_skill_eligible("read_document", msg, None, None)


# ── (5) registration ────────────────────────────────────────────────────────
def test_registered_as_enabled_tier2_tool():
    spec = skill_registry.get("read_document")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2
    assert spec.steps.is_valid()
    assert spec in skill_registry.tier_specs(2)
    assert spec not in skill_registry.tier_specs(1)
