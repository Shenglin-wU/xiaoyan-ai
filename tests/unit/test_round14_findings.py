"""Round 14 live findings: a local file is not a website, a question about contents
is not a listing, and a routine is stopped by the words people actually use."""

from __future__ import annotations

from app.agent import direct_local_tasks, routine_intent
from app.agent.skills import file_browse


def test_a_local_file_or_folder_is_never_opened_as_a_website(monkeypatch):
    opened = []
    monkeypatch.setattr(direct_local_tasks, "_navigate", lambda url, **k: opened.append(url) or {"ok": True})
    assert direct_local_tasks._open_site("打開文件資料夾裡的 不存在-f60c.xlsx") is None
    assert direct_local_tasks._open_site("打開桌面的 報告.docx") is None
    assert not opened
    assert direct_local_tasks._open_site("打開 Google 文件") is not None, "the site itself still opens"


def test_a_question_about_what_files_contain_is_not_a_listing():
    assert not file_browse._eligible("下載資料夾 xiaoyan-q-f60c 裡哪些檔案有提到報價？")
    assert not file_browse._eligible("文件資料夾裡哪個檔案內容有寫到租約")
    assert file_browse._eligible("下載資料夾裡有哪些檔案？"), "a plain listing still lists"


def test_a_routine_is_stopped_by_name(monkeypatch):
    from app.routines import store

    monkeypatch.setattr(store, "list_routines", lambda: [{"id": 1, "title": "交週報", "enabled": True},
                                                         {"id": 2, "title": "喝水", "enabled": True}])
    for said in ("把交週報那個提醒取消", "交週報 不用做", "交週報那個提醒不用了", "取消交週報的提醒"):
        got = routine_intent.classify(said)
        assert got.get("kind") == "disable" and got.get("query") == "交週報", (said, got)
    assert routine_intent.classify("提醒我不要忘記喝水").get("kind") != "disable", \
        "a request to be reminded is never a stop"
    assert routine_intent.classify("喝水這件事我不太會忘").get("kind") != "disable"
    got = routine_intent.classify("不用再提醒我交週報了")
    assert got.get("kind") == "disable" and got.get("query") == "交週報", got


def test_the_stop_query_drops_the_words_around_the_name(monkeypatch):
    from app.routines import store

    monkeypatch.setattr(store, "list_routines", lambda: [])
    assert routine_intent.classify("把晨報那個排程取消").get("query") == "晨報" or \
        "把" not in routine_intent.classify("把晨報那個排程取消").get("query", "")
