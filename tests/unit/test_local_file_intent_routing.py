from pathlib import Path

import pytest

from app.agent import direct_local_tasks, local_file_intent, understanding
from app.tools.results import ToolResult


@pytest.mark.parametrize(
    ("message", "query", "action", "fuzzy"),
    [
        ("幫我找電腦裡的成交報表", "成交報表", "find", False),
        ("找我電腦裡姓名相似的檔案並打開", "姓名", "find_then_open", True),
        ("電腦裡應該有某某檔案，類似名稱也可以", "某某", "find", True),
        ("幫我找下載資料夾裡的合約", "合約", "find", False),
        ("找我電腦裡面的貼紙檔案", "貼紙", "find", False),
        ("幫我找電腦裡面的姓名貼，類似的也可以，幫我打開", "姓名貼", "find_then_open", True),
    ],
)
def test_local_file_parser_is_component_based(message, query, action, fuzzy):
    parsed = local_file_intent.parse(message)
    assert parsed.matched is True
    assert parsed.scope == "local_files"
    assert parsed.query == query
    assert parsed.action == action
    assert parsed.fuzzy_match is fuzzy


def test_web_search_phrase_is_not_local_file_scope():
    message = "幫我找網路上的房地產新聞"
    assert local_file_intent.parse(message).matched is False
    assert understanding.understand(message)["intent"] == "research"


@pytest.mark.parametrize(
    "message",
    [
        "幫我找電腦裡的成交報表",
        "找我電腦裡姓名相似的檔案並打開",
        "電腦裡應該有某某檔案，類似名稱也可以",
        "幫我找下載資料夾裡的合約",
    ],
)
def test_local_file_route_never_calls_web_or_browser(message, monkeypatch, tmp_path):
    target = tmp_path / "成交報表.xlsx"
    target.write_text("fixture", encoding="utf-8")
    calls = []

    def fake_search(parsed):
        return ([{"name": target.name, "path": str(target), "is_dir": False,
                  "score": 1.0, "root": str(tmp_path)}], [tmp_path])

    def fake_dispatch(name, args):
        calls.append((name, args))
        assert not name.startswith("web_")
        assert not name.startswith("browser_")
        return ToolResult(success=True, summary="已開啟", executed=True, verified=True)

    monkeypatch.setattr(local_file_intent, "search", fake_search)
    monkeypatch.setattr(direct_local_tasks.registry, "dispatch", fake_dispatch)
    monkeypatch.setattr(
        direct_local_tasks,
        "_navigate",
        lambda *args, **kwargs: pytest.fail("local lookup reached web navigation"),
    )

    result = direct_local_tasks.maybe_handle(message, "local-file-test")

    assert result is not None
    assert result["meta"]["reason"] == "local_file_search_opened"
    assert result["meta"]["local_file_intent"]["scope"] == "local_files"
    assert calls == [("desktop_open_path", {"path": str(target)})]


def test_local_file_not_found_reports_bounded_roots_and_never_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(local_file_intent, "search", lambda parsed: ([], [tmp_path]))
    monkeypatch.setattr(
        direct_local_tasks,
        "_navigate",
        lambda *args, **kwargs: pytest.fail("local miss reached web navigation"),
    )

    result = direct_local_tasks.maybe_handle("幫我找電腦裡的成交報表", "not-found")

    assert result["meta"]["reason"] == "local_file_search_not_found"
    assert "沒有改查網路" in result["friendly_message"]


def test_local_file_understanding_survives_deterministic_miss():
    result = understanding.understand("幫我找電腦裡的成交報表")
    assert result["intent"] == "local_file_search"
    assert "不呼叫網路搜尋或瀏覽器" in result["success_conditions"]


def test_allowed_roots_reject_drive_root_authorization(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(
        "app.db.database.list_workspaces",
        lambda: [{"path": Path(tmp_path.anchor), "permission_level": "read_only"}],
    )
    for rel in ("Desktop", "Downloads", "Documents", "Pictures", "Videos"):
        (tmp_path / rel).mkdir()

    roots = local_file_intent.allowed_search_roots(
        local_file_intent.parse("幫我找電腦裡的成交報表")
    )

    assert Path(tmp_path.anchor) not in roots
    assert set(roots) == {tmp_path / rel for rel in
                          ("Desktop", "Downloads", "Documents", "Pictures", "Videos")}


def test_allowed_roots_ignore_leaked_pytest_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    leaked = tmp_path / "runtime" / "_pytest_tmp" / "pytest-of-user" / "fixture"
    leaked.mkdir(parents=True)
    for rel in ("Desktop", "Downloads", "Documents", "Pictures", "Videos"):
        (tmp_path / rel).mkdir()
    monkeypatch.setattr(
        "app.db.database.list_workspaces",
        lambda: [{"path": str(leaked), "permission_level": "output"}],
    )

    roots = local_file_intent.allowed_search_roots(
        local_file_intent.parse("幫我找電腦裡面的貼紙檔案")
    )

    assert leaked not in roots



# ── 找線上工具不是找檔案 ─────────────────────────────────────────
# 「我有一支影片想轉成 GIF,電腦裡沒有剪輯軟體。幫我找一個免費的線上工具,告訴我用它
# 要怎麼做。」 was answered with 「沒有找到名稱符合『我有一支 想轉成 GIF…』的檔案。我只
# 搜尋了:影片、桌面、下載…,沒有改查網路。」 -- by the L1 local route, so the model never
# saw it. 線上 was not web scope, and 電腦裡 / 影片 / 檔案 / 找 were all incidental.

@pytest.mark.parametrize("message", [
    "我有一支影片想轉成 GIF，電腦裡沒有剪輯軟體。幫我找一個免費的線上工具，告訴我用它要怎麼做。先不要上傳任何檔案。",
    "幫我找一個好用的線上剪輯工具",
    "找網站可以把影片轉成 GIF",
    "幫我找免費的去背工具，我桌面有一張照片",
    "有沒有方法可以把影片檔變小？幫我找教學",
    "幫我找一個可以做簡報的軟體",
])
def test_finding_a_tool_or_a_way_is_not_a_local_file_search(message):
    assert local_file_intent.parse(message).matched is False, message


@pytest.mark.parametrize(("message", "query"), [
    ("幫我找電腦裡的影片", ""),
    ("幫我找下載資料夾裡的合約", "合約"),
    ("找我電腦裡面的貼紙檔案", "貼紙"),
    ("幫我找桌面上的屋況照片", "屋況"),
])
def test_finding_a_file_is_still_a_local_file_search(message, query):
    """Standing down for tools must not cost a single real file lookup."""
    parsed = local_file_intent.parse(message)
    assert parsed.matched is True, message
    if query:
        assert query in parsed.query, (message, parsed.query)
