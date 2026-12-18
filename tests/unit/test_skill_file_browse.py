"""Phase 5 — the deterministic file_browse skill (find/list -> stop -> open one).

Locks the security-critical behaviour:
  (1) precondition: a browse cue + a resolvable folder/location, NOT
      read_document/calc/make_table/paste/routine (mutual exclusion);
  (2) COMPLETE listing — every item appears, never a "還有幾個" summary;
  (3) blacklist PER NODE — a blocked child is not listed (name not disclosed); a
      recursive search never descends into a blocked dir;
  (4) STOP before reading — phase 1 only lists; content is read only when the user
      names one item (phase 2);
  (5) registration as an enabled tier-2 tool-type skill.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import router
from app.agent.skills import file_browse as fb
from app.agent.skills import registry as skill_registry
from app.db import database
from app.files import browse


@pytest.fixture(autouse=True)
def _registry():
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


# ── (1) precondition / mutual exclusion ─────────────────────────────────────
@pytest.mark.parametrize("msg", [
    "列出我桌面的檔案", "桌面有哪些檔案", "看一下 D:\\work 裡有什麼",
    "找我下載資料夾裡的 excel", "列出 C:\\Users\\example\\Desktop",
])
def test_eligible_for_browse_requests(msg):
    assert fb._eligible(msg, {}) is True


@pytest.mark.parametrize("msg", [
    "幫我讀 C:\\a\\報表.xlsx",      # an explicit single file -> read_document
    "幫我算這幾個的平均 35 42",      # calc
    "幫我寫一篇貼文",                # no location
    "列出我的待辦",                  # browse cue but no real folder/location
])
def test_not_eligible(msg):
    assert fb._eligible(msg, {}) is False


def test_browse_request_owns_it_not_other_skills():
    from app.agent.skills import calculate as calc
    from app.agent.skills import read_document as rd
    msg = "列出我桌面的檔案"
    assert fb._eligible(msg, {}) is True
    assert rd._eligible(msg, {}) is False
    assert calc._eligible(msg, {}) is False
    assert router._task_skill_eligible("file_browse", msg, None, None)


# ── (1b) home / user-folder resolution (Case 2 fix) ─────────────────────────
@pytest.mark.parametrize("msg", [
    "列出我的使用者資料夾", "我的使用者資料夾有什麼", "列出我的資料夾",
    "列出家目錄", "個人資料夾有哪些", "列出 user folder", "看看我的 home 有什麼",
])
def test_home_phrasings_resolve_to_home(msg):
    assert browse.resolve_location(msg) == str(Path.home())


@pytest.mark.parametrize("msg", [
    "列出我的使用者資料夾", "我的家目錄有什麼", "列出個人資料夾",
])
def test_home_request_is_eligible_for_browse(msg):
    assert fb._eligible(msg, {}) is True
    assert router._task_skill_eligible("file_browse", msg, None, None)


def test_specific_location_word_wins_over_home():
    # 「我的文件」must stay Documents (more specific), never collapse to home.
    assert browse.resolve_location("列出我的文件") == str(Path.home() / "Documents")
    assert browse.resolve_location("我的下載資料夾有什麼") == str(Path.home() / "Downloads")


def test_bare_folder_word_is_not_a_home_cue():
    # ambiguous「資料夾」with no location must stay unresolved (declines, asks).
    assert browse.resolve_location("列出資料夾內容") is None
    assert browse.resolve_location("homepage 有什麼") is None  # word-boundary: not home


# ── (1c) home listing hides hidden/sensitive subfolder names (Case 2 safety) ─
def test_home_listing_hides_dot_and_appdata_names_complete(tmp_path):
    # ordinary, fully listed
    for n in ("報表.xlsx", "履歷.docx", "Projects", "讀我.txt"):
        (tmp_path / n).mkdir() if "." not in n else (tmp_path / n).write_text("x", encoding="utf-8")
    # dot-prefixed config dirs + AppData (blacklisted) -> never disclosed
    for n in (".vscode", ".config", ".cache", "AppData"):
        (tmp_path / n).mkdir()
    (tmp_path / ".ssh").mkdir()
    res = browse.list_folder(str(tmp_path))
    names = {it["name"] for it in res["items"]}
    assert res["ok"]
    # COMPLETE for ordinary entries — nothing summarised away
    assert names == {"報表.xlsx", "履歷.docx", "Projects", "讀我.txt"}
    # sensitive subfolder NAMES are not even disclosed
    for leaked in (".vscode", ".config", ".cache", "AppData", ".ssh"):
        assert leaked not in names
    assert res["hidden_blocked"] == 5
    assert res["mode"] == "list"


def test_search_skips_hidden_config_dirs(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "note_ok.txt").write_text("x", encoding="utf-8")
    (tmp_path / ".vscode").mkdir()
    (tmp_path / ".vscode" / "note_secret.txt").write_text("x", encoding="utf-8")
    res = browse.search_folder(str(tmp_path), "note")
    names = {h["name"] for h in res["items"]}
    assert "note_ok.txt" in names
    assert "note_secret.txt" not in names  # never descended into .vscode


# ── (2)+(3) complete listing + per-node blacklist (no name disclosure) ───────
def test_list_is_complete_and_hides_blacklisted(tmp_path):
    for i in range(15):
        (tmp_path / f"file{i:02d}.txt").write_text("x", encoding="utf-8")
    (tmp_path / "AppData").mkdir()               # blocked segment -> hidden
    (tmp_path / "secret.env").write_text("k=v", encoding="utf-8")  # credential -> hidden
    res = browse.list_folder(str(tmp_path))
    names = {it["name"] for it in res["items"]}
    assert res["ok"] and len(names) == 15        # all 15 ordinary files, nothing dropped
    assert all(f"file{i:02d}.txt" in names for i in range(15))   # COMPLETE
    assert "AppData" not in names and "secret.env" not in names  # blacklisted hidden
    assert res["hidden_blocked"] == 2


def test_render_lists_every_item():
    items = [{"name": f"item_{i}.txt", "path": f"p{i}", "is_dir": False} for i in range(40)]
    text = fb._render({"items": items, "path": "X", "count": 40}, None)
    for i in range(40):
        assert f"item_{i}.txt" in text          # nothing summarised away
    assert "要看哪一個" in text                  # stops and asks


def test_search_prunes_blocked_dirs(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "report_ok.txt").write_text("x", encoding="utf-8")
    (tmp_path / "AppData").mkdir()
    (tmp_path / "AppData" / "report_secret.txt").write_text("x", encoding="utf-8")
    res = browse.search_folder(str(tmp_path), "report")
    names = {h["name"] for h in res["items"]}
    assert "report_ok.txt" in names
    assert "report_secret.txt" not in names      # never descended into AppData


# ── (4) phase 1 stops before reading; phase 2 opens one ─────────────────────
def test_run_lists_and_stops_without_reading(tmp_path):
    database.init_db()
    (tmp_path / "報表.xlsx").write_text("x", encoding="utf-8")
    (tmp_path / "note.txt").write_text("hello world", encoding="utf-8")
    env = fb.run(f"列出 {tmp_path}", "c1")
    assert env["meta"]["reason"] == "file_browse"        # listed, NOT read
    assert "report" not in env["friendly_message"].lower() or "hello world" not in env["friendly_message"]
    # candidates were stored for a follow-up pick
    ts = database.get_task_state("c1")
    assert len(ts["browse_candidates"]) == 2


def test_resolve_selection_by_index_and_name():
    cands = [{"name": "a.txt", "path": "p1", "is_dir": False},
             {"name": "報表.xlsx", "path": "p2", "is_dir": False}]
    assert fb.resolve_selection("第2個", cands)["name"] == "報表.xlsx"
    assert fb.resolve_selection("2", cands)["name"] == "報表.xlsx"
    assert fb.resolve_selection("報表.xlsx", cands)["name"] == "報表.xlsx"
    assert fb.resolve_selection("看第9個", cands) is None


def test_phase2_opens_the_chosen_file(tmp_path):
    database.init_db()
    csv = tmp_path / "名單.csv"
    csv.write_text("名稱,數量\n蘋果,12\n", encoding="utf-8")
    cand = {"name": "名單.csv", "path": str(csv), "is_dir": False}
    env = fb.open_selection(cand, "c1", "看第1個")
    assert env["meta"]["reason"] == "read_document"
    assert "蘋果" in env["friendly_message"]


def test_blocked_root_is_refused():
    env = fb.run(r"列出 C:\Windows\System32", "c1")
    assert env["meta"]["reason"] == "file_browse_failed"   # blacklisted root, not listed


# ── (5) registration ────────────────────────────────────────────────────────
def test_registered_as_enabled_tier2_tool():
    spec = skill_registry.get("file_browse")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2 and spec.steps.is_valid()
    assert spec in skill_registry.tier_specs(2)
    assert spec not in skill_registry.tier_specs(1)


def test_a_named_file_type_filters_even_without_a_search_verb():
    """「桌面有哪些 pdf 檔」 came back as all 66 desktop items, folders included.

    _extract_query only looked for a file type after seeing a search verb
    (找/搜尋/搜/有沒有). 「有哪些」 is a browse cue, so the type word was dropped and a
    filtered question got an unfiltered dump. Saying "pdf" is the filter.
    """
    assert fb._extract_query("幫我看一下桌面有哪些 pdf 檔") == "pdf"
    assert fb._extract_query("桌面上的 excel 呢") == "xls"
    assert fb._extract_query("下載資料夾有哪些簡報") == "ppt"


def test_a_plain_browse_still_lists_everything():
    """Without a type word and without a search verb, listing is still the answer."""
    assert fb._extract_query("桌面有哪些檔案") is None
    assert fb._extract_query("看看下載資料夾") is None


def test_a_free_text_keyword_still_needs_a_search_verb():
    """Guessing a keyword out of a plain browse would filter away what was asked for."""
    assert fb._extract_query("找桌面的 報表") == "報表"
    assert fb._extract_query("看一下桌面的 報表") is None
