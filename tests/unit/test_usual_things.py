"""What the owner keeps asking 小言 to open and play is counted, and used (2026-11-11).

Told to the owner the night before: 「不會自己觀察你常用的程式、資料夾、時間」. Only what
小言 itself was asked to do is counted - never what the owner does by themselves. In the
owner's own history 「播放音樂」 with no kind came on eight days and 工作音樂 was named on
six: the kind usually named is what 「放音樂」 now plays, and says so.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.agent import direct_local_tasks as dlt
from app.agent import progress, usage_habits
from app.tools import learned, registry
from app.tools.results import ToolResult

TODAY = date.today()


def _day(n: int) -> date:
    return TODAY - timedelta(days=n)


def _ok(**data) -> ToolResult:
    return ToolResult(success=True, executed=True, verified=True, summary="已開啟", data=data)


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A folder that counts as the owner's (the test data root itself is 小言's own)."""
    from app.agent import safety

    monkeypatch.setattr(safety, "is_read_blocked", lambda p: "secret" in str(p))
    monkeypatch.setattr(safety, "is_forbidden_path", lambda p: False)
    monkeypatch.setattr(safety, "_own_folders", lambda: [])
    return tmp_path


def test_xiaoyans_own_folders_are_not_the_owners_things(tmp_path):
    """With the real rules: the test folder sits inside 小言's own data folder."""
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    usage_habits.note_tool("desktop_open_path", {"path": str(tmp_path / "a.txt")}, _ok())
    assert usage_habits._load().get("opened", {}) == {}


# ── counting ─────────────────────────────────────────────────────────────

def test_usual_is_counted_in_days_not_in_calls():
    for _ in range(9):
        usage_habits.note(usage_habits.APP, "line", label="LINE", today=_day(0))
    assert usage_habits.usual(usage_habits.APP) == [], "nine times in one day is one day"
    usage_habits.note(usage_habits.APP, "line", label="LINE", today=_day(1))
    usage_habits.note(usage_habits.APP, "line", label="LINE", today=_day(4))
    assert [e["label"] for e in usage_habits.usual(usage_habits.APP)] == ["LINE"]


def test_a_day_long_ago_no_longer_counts():
    for n in (usage_habits.KEEP_DAYS + 5, usage_habits.KEEP_DAYS + 3, 1):
        usage_habits.note(usage_habits.APP, "excel", label="Excel", today=_day(n))
    assert usage_habits.usual(usage_habits.APP) == []


def test_what_a_tool_opened_is_counted(home):
    report = home / "報價單.xlsx"
    report.write_text("x", encoding="utf-8")
    secret = home / "secret" / "a.txt"
    secret.parent.mkdir()
    secret.write_text("x", encoding="utf-8")
    usage_habits.note_tool("desktop_open_app", {"app_name": "記事本"}, _ok())
    usage_habits.note_tool("desktop_open_path", {"path": str(report)}, _ok())
    usage_habits.note_tool("desktop_open_path", {"path": str(home)}, _ok())
    usage_habits.note_tool("desktop_open_path", {"path": str(secret)}, _ok())
    usage_habits.note_tool("desktop_open_path", {"path": str(home / "不存在.docx")}, _ok())
    usage_habits.note_tool("browser_navigate", {"url": "https://www.youtube.com/results?search_query=x"},
                           _ok(actual_url="https://www.youtube.com/watch?v=abc&t=3"))
    usage_habits.note_tool("browser_open_new_tab", {"url": "http://127.0.0.1:8800/"}, _ok())
    usage_habits.note_tool("file_read", {"path": str(report)}, _ok())
    data = usage_habits._load()
    assert list(data["app"]) == ["記事本"]
    assert {e["label"] for e in data["opened"].values()} == {"報價單.xlsx", home.name}
    assert list(data["site"]) == ["youtube.com"], "the site only - never the page, never this computer"


def test_every_tool_call_that_worked_passes_the_counter(monkeypatch):
    seen = []
    monkeypatch.setattr(usage_habits, "note_tool", lambda name, args, result: seen.append(name))
    assert registry.dispatch("learned_review", {"action": "list"}).success
    assert registry.dispatch("learned_review", {"action": "forget", "kind": "nothing"}).success is False
    assert seen == ["learned_review"]


def test_counting_never_costs_the_call(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(usage_habits, "note_tool", boom)
    assert registry.dispatch("learned_review", {"action": "list"}).success


# ── a name that fits several files ───────────────────────────────────────

def _two_quotes(home: Path) -> list[dict]:
    out = []
    for name in ("報價單_王先生.xlsx", "報價單_陳小姐.xlsx", "舊報價單備份.xlsx"):
        (home / name).write_text("x", encoding="utf-8")
        out.append({"name": name, "path": str(home / name), "is_dir": False, "root": str(home)})
    return out


def _opened(path: str, days: tuple[int, ...]) -> None:
    for n in days:
        usage_habits.note(usage_habits.OPENED, os.path.normcase(path), label=Path(path).name,
                          path=path, today=_day(n))


def test_the_one_kept_being_opened_is_the_one_meant(home):
    found = _two_quotes(home)
    assert usage_habits.prefer(found) == (found, None), "nothing opened before: still a question"
    _opened(found[1]["path"], (3,))
    ordered, meant = usage_habits.prefer(found)
    assert ordered[0]["name"] == "報價單_陳小姐.xlsx" and meant is None, "once: first in the list, not sure"
    _opened(found[1]["path"], (1,))
    assert usage_habits.prefer(found)[1]["name"] == "報價單_陳小姐.xlsx"
    _opened(found[0]["path"], (2,))
    assert usage_habits.prefer(found)[1] is None, "two of them have been opened: ask"


def test_open_by_name_opens_the_usual_one_and_says_so(home, monkeypatch):
    found = _two_quotes(home)
    opened = []
    monkeypatch.setattr(dlt, "_search_common_local_items", lambda q, **k: list(found))
    monkeypatch.setattr(dlt.registry, "dispatch",
                        lambda name, args: opened.append(args["path"]) or _ok())
    monkeypatch.setattr(dlt, "_list_named_item_candidates",
                        lambda loc, cands, conv, q: {"status": progress.NEEDS_USER_ATTENTION,
                                                     "listed": [c["name"] for c in cands]})
    asked = dlt._open_any_local_item("幫我打開報價單", "c-usual")
    assert asked["status"] == progress.NEEDS_USER_ATTENTION and opened == []

    _opened(found[1]["path"], (5, 2))
    env = dlt._open_any_local_item("幫我打開報價單", "c-usual")
    assert opened == [found[1]["path"]]
    assert env["meta"]["the_usual"] is True
    assert "叫「報價單」的有 3 個，我開的是你平常開的這個" in env["friendly_message"]


def test_a_file_opened_by_this_name_on_two_days_needs_no_walk_of_the_disk(home, monkeypatch):
    elsewhere = home / "工作" / "合約範本.docx"
    elsewhere.parent.mkdir()
    elsewhere.write_text("x", encoding="utf-8")
    walked = []
    monkeypatch.setattr(dlt, "_search_common_local_items", lambda q, **k: walked.append(q) or [])
    _opened(str(elsewhere), (1,))
    assert [h["name"] for h in dlt._opened_before_or_on_disk("合約範本")] == ["合約範本.docx"]
    assert walked == ["合約範本"], "opened once: the disk is still looked at"
    _opened(str(elsewhere), (4,))
    assert [h["path"] for h in dlt._opened_before_or_on_disk("合約範本")] == [str(elsewhere)]
    assert walked == ["合約範本"], "opened on two days: found without the walk"
    elsewhere.unlink()
    assert dlt._opened_before_or_on_disk("合約範本") == [], "gone from the disk: not offered"


def test_my_usual_folder_is_not_a_file_name(monkeypatch):
    monkeypatch.setattr(dlt, "_search_common_local_items",
                        lambda q, **k: pytest.fail("「我常用的那個」 was searched for on disk"))
    assert dlt._open_any_local_item("打開我常用的那個資料夾", "c") is None


# ── the kind of music usually named ──────────────────────────────────────

def test_the_kind_named_on_most_days_is_the_usual_one():
    assert usage_habits.usual_music() == ""
    for n, said in ((9, "工作音樂"), (6, "適合工作的音樂，小言要長"), (5, "爵士音樂")):
        usage_habits.note_music(said, today=_day(n))
    assert usage_habits.usual_music() == "", "two days is not a habit"
    usage_habits.note_music("工作的音樂")
    assert usage_habits.usual_music() == "工作的音樂"
    assert len(usage_habits._load()["music"]) == 2, "three ways of saying 工作音樂 are one kind"
    usage_habits.note_music("爵士音樂", today=_day(2))
    assert usage_habits.usual_music() == "", "three days against two: nothing stands out"


@pytest.mark.parametrize("said", ["音樂", "這寫的音樂", "別的音樂", "重新選擇音樂", "欸換歌",
                                  "歌，換一首歌", "隨機的歌"])
def test_what_is_not_a_kind_is_never_counted_as_one(said):
    usage_habits.note_music(said)
    assert usage_habits._load().get("music", {}) == {}


def _usual_work_music() -> None:
    for n in (6, 3, 1):
        usage_habits.note(usage_habits.MUSIC, "工作音樂", label="工作音樂", today=_day(n))


@pytest.fixture()
def player(monkeypatch):
    from app.agent import executor
    from app.agent.skills import youtube_play as yt
    from app.browser import youtube_search

    searched = []
    monkeypatch.setattr(youtube_search, "fetch_results", lambda q, **k: searched.append(q) or [
        {"video_id": "v1", "title": f"{q} 精選 1"}, {"video_id": "v2", "title": f"{q} 精選 2"}])
    monkeypatch.setattr(youtube_search, "pick_best", lambda cands, **k: "v1")
    monkeypatch.setattr(yt, "_pick_one_of_the_good", lambda cands, best, **k: best)
    monkeypatch.setattr(executor, "run_tool", lambda *a, **k: _ok())
    return yt, searched


def test_play_music_with_no_kind_plays_the_usual_kind_and_says_so(player):
    yt, searched = player
    yt.run("幫我播放音樂", "c-music")
    assert searched == ["音樂"], "nothing usual yet: as before"
    _usual_work_music()
    env = yt.run("幫我播放音樂", "c-music")
    assert searched[-1] == "工作音樂"
    assert "你沒說要哪一種，我照你平常聽的" in env["friendly_message"]
    assert usage_habits._load()["music"]["工作音樂"]["count"] == 3, "the usual does not confirm itself"


@pytest.mark.parametrize("said,searched_for", [
    ("幫我隨機播放一首音樂", "音樂"),
    ("幫我打開YouTube隨機播放一首音樂", "音樂"),
    ("幫我播放別的音樂", "別的音樂"),
    ("幫我播放爵士音樂", "爵士音樂"),
])
def test_a_surprise_or_a_named_kind_is_not_replaced(player, said, searched_for):
    yt, searched = player
    _usual_work_music()
    env = yt.run(said, "c-music")
    assert searched == [searched_for]
    assert "平常聽的" not in env["friendly_message"]


@pytest.mark.parametrize("said", ["播放音樂吧", "好，播一首音樂", "幫我打開YouTube播放音樂", "我想聽歌", "你幫我挑音樂"])
def test_every_plain_way_of_asking_for_music_gets_the_usual(player, said):
    yt, searched = player
    _usual_work_music()
    yt.run(said, "c-music")
    assert searched == ["工作音樂"]


def test_a_kind_the_owner_names_is_counted_and_another_one_is_not(player):
    yt, _ = player
    yt.run("幫我播放爵士音樂", "c-music")
    yt.run("幫我播放別的音樂", "c-music")
    kept = usage_habits._load().get("music", {})
    assert list(kept) == ["爵士"] and kept["爵士"]["label"] == "爵士音樂"


# ── told to the model, shown to the owner, taken back ────────────────────

def _some_usual_things(home: Path) -> None:
    folder = home / "剪影片"
    folder.mkdir()
    for n in (7, 4, 1):
        usage_habits.note(usage_habits.APP, "line", label="LINE", today=_day(n))
        usage_habits.note(usage_habits.SITE, "youtube.com", label="youtube.com", today=_day(n))
        usage_habits.note(usage_habits.OPENED, os.path.normcase(str(folder)), label="剪影片",
                          path=str(folder), is_dir=True, today=_day(n))
    _usual_work_music()


def test_the_model_is_told_only_when_the_usual_is_asked_for(home):
    _some_usual_things(home)
    assert usage_habits.loop_note("幫我打開下載資料夾") == ""
    note = usage_habits.loop_note("打開我常用的那個資料夾")
    assert "程式：LINE" in note and "剪影片（" in note and "youtube.com" in note and "音樂：工作音樂" in note
    assert "對不上就問" in note


def test_what_is_usual_is_listed_and_can_be_forgotten(home):
    _some_usual_things(home)
    text = learned.describe(learned.gather())
    assert "只算你交代我做的，你自己用電腦我不會看" in text
    assert "・程式：LINE（3 天）" in text and "・資料夾：剪影片（3 天）" in text
    assert "・音樂：工作音樂（3 天）；你只說「放音樂」時我會放這一種" in text

    one = registry.dispatch("learned_review", {"action": "forget", "kind": "usual", "match": "youtube"})
    assert one.success and "youtube.com" not in learned.describe(learned.gather())
    # A whole list goes only when that is what was said (review, 2026-11-11).
    assert registry.dispatch("learned_review", {"action": "forget", "kind": "usual"}).error_type == "which_one"
    rest = registry.dispatch("learned_review", {"action": "forget", "kind": "usual", "everything": True})
    assert rest.success and usage_habits.listing() == []
    assert usage_habits.usual_music() == ""


# ---- what the independent review found (2026-11-11) ------------------------------------

@pytest.mark.parametrize("said", ["播放輕音樂", "來點輕音樂", "播放純音樂", "播放背景音樂",
                                  "播放剛剛的音樂", "播放上次的音樂"])
def test_a_kind_that_was_named_or_a_song_pointed_at_is_not_replaced_by_the_usual(player, said):
    """「播放輕音樂」 was answered with 工作音樂 and 「你沒說要哪一種」."""
    yt, searched = player
    _usual_work_music()
    env = yt.run(said, "c-music")
    assert searched and searched[-1] != "工作音樂"
    assert "平常聽的" not in env["friendly_message"]


def test_light_music_can_become_the_usual_kind():
    """Its key was the one character left after 「音樂」 was taken off, and never counted."""
    for n in (0, 1, 3):
        usage_habits.note_music("輕音樂", today=_day(n))
    assert usage_habits.usual_music() == "輕音樂"


@pytest.mark.parametrize("said", ["不要工作音樂", "我喜歡的音樂", "讀書會影片", "房地產新聞直播"])
def test_a_wish_or_something_to_watch_is_not_a_kind_of_music(said):
    usage_habits.note_music(said)
    assert usage_habits._load().get("music", {}) == {}


def test_nothing_older_than_the_keeping_time_stays_in_the_file():
    usage_habits.note(usage_habits.APP, "old-app", label="Old", today=_day(usage_habits.KEEP_DAYS + 5))
    usage_habits.note(usage_habits.APP, "line", label="LINE", today=_day(0))
    assert list(usage_habits._load()["app"]) == ["line"]


def test_what_a_booked_routine_opens_by_itself_is_not_the_owners_habit(monkeypatch):
    from app.runtime import proactive

    monkeypatch.setattr(proactive, "executing_routine", lambda: True)
    usage_habits.note_tool("desktop_open_app", {"app_name": "LINE"}, _ok())
    assert usage_habits._load() == {}


def test_a_site_is_counted_only_where_the_browser_really_is():
    not_there = ToolResult(success=True, executed=True, verified=False, summary="opened", data={})
    usage_habits.note_tool("browser_open_new_tab", {"url": "https://www.youtube.com/"}, not_there)
    assert usage_habits._load().get("site", {}) == {}
    usage_habits.note_tool("browser_open_new_tab", {"url": "https://fb.com/"},
                           _ok(actual_url="https://www.facebook.com/"))
    assert list(usage_habits._load()["site"]) == [usage_habits._site_of("https://www.facebook.com/")]


def test_a_kind_is_forgotten_by_what_it_is():
    for n in (0, 1, 3):
        usage_habits.note_music("適合工作的音樂", today=_day(n))
    assert usage_habits.forget("工作音樂") == 1
    assert usage_habits.usual_music() == ""


def test_a_new_file_of_that_name_is_not_hidden_by_the_one_opened_before(home, monkeypatch):
    """合約.docx opened on two days; a 合約.pdf put on the Desktop yesterday was never seen
    again by name, and nothing said which one had been opened."""
    desktop = home / "Desktop"
    desktop.mkdir()
    old = home / "工作" / "合約.docx"
    old.parent.mkdir()
    old.write_text("x", encoding="utf-8")
    (desktop / "合約.pdf").write_text("x", encoding="utf-8")
    from app.files import known_folders

    monkeypatch.setattr(known_folders, "all_places", lambda rel: [desktop])
    monkeypatch.setattr(dlt, "_search_common_local_items", lambda q, **k: [])
    _opened(str(old), (1, 4))
    names = sorted(h["name"] for h in dlt._opened_before_or_on_disk("合約"))
    assert names == ["合約.docx", "合約.pdf"]


def test_the_nearest_name_is_said_when_nothing_is_called_exactly_that():
    assert dlt._closest_note("報價單", {"name": "報價單.xlsx"}) == ""
    assert dlt._closest_note("報價單", {"name": "報價單"}) == ""
    said = dlt._closest_note("報價單", {"name": "報價單舊版備份"}, True)
    assert "報價單舊版備份" in said and "沒有剛好叫" in said and "靠近上層" in said
