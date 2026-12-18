"""「開啟LINE」 then 「幫我開啟章佳豪的對話」 (said: 張家豪): open that chat."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent import direct_local_tasks as dlt
from app.agent import line_chat as lc


def _res(ok=True, data=None, verified=True):
    return SimpleNamespace(success=ok, verified=verified, data=data or {}, summary="",
                           error_type="", error_message="")


LINE_WINDOW = {"title": "LINE", "process_name": "LINE.exe"}


class FakeLine:
    """A LINE window: a chat list, a search box, and search results."""

    def __init__(self, listed, directory=()):
        self.listed, self.directory = list(listed), list(directory)
        self.query = None
        self.open_chat = None
        self.calls = []

    def elements(self):
        els = [{"ref": "d0", "name": "搜尋聊天和好友", "control_type": "Edit"}]
        names = ([n for n in self.directory if self.query in n]   # LINE matches the typed text
                 if self.query else self.listed)
        els += [{"ref": f"d{i + 1}", "name": n, "control_type": "ListItem"} for i, n in enumerate(names)]
        return els

    def dispatch(self, tool, payload):
        self.calls.append((tool, payload))
        if tool == "desktop_snapshot":
            title = f"LINE - {self.open_chat}" if self.open_chat else "LINE"
            return _res(data={"window": {"title": title, "process_name": "LINE.exe"},
                              "revision": 1, "elements": self.elements()})
        if tool == "desktop_type_text":
            self.query = payload["text"]
            return _res()
        if tool == "desktop_click":
            ref = payload["target_ref"]
            hit = next((e for e in self.elements() if e["ref"] == ref), None)
            if hit and hit["control_type"] == "ListItem":
                self.open_chat = hit["name"]
            return _res()
        return _res()


@pytest.fixture
def line(monkeypatch):
    def install(fake):
        from app.tools import registry
        monkeypatch.setattr(registry, "dispatch", fake.dispatch)
        monkeypatch.setattr(dlt, "_open_line_then_snapshot",
                            lambda n=120, **k: (_res(data=LINE_WINDOW), fake.dispatch(
                                "desktop_snapshot", {}), "desktop_open_app"))
        monkeypatch.setattr(lc, "_line_in_play", lambda m, c: True)
        return fake
    return install


def test_the_sentence_is_read_as_a_chat():
    assert lc.contact_in("幫我開啟章佳豪的對話") == "章佳豪"
    assert lc.contact_in("找到並打開張家豪的聊天室") == "張家豪"
    assert lc.contact_in("打開他的對話") is None
    assert lc.contact_in("幫我打開報價單.xlsx") is None


def test_a_misheard_name_on_screen_opens_by_sound(line):
    fake = line(FakeLine(["王小明", "張家豪", "公司群組"]))
    env = lc.handle("幫我開啟章佳豪的對話", "c")
    assert env["meta"]["reason"] == "line_open_chat" and env["meta"]["verified"]
    assert fake.open_chat == "張家豪"
    assert "張家豪" in env["friendly_message"] and "章佳豪" in env["friendly_message"]


def test_a_name_off_screen_is_found_through_search_one_character_at_a_time(line):
    fake = line(FakeLine(["王小明"], directory=["張家豪", "陳大文"]))
    env = lc.handle("幫我開啟章佳豪的對話", "c")
    assert fake.open_chat == "張家豪", env
    typed = [p["text"] for t, p in fake.calls if t == "desktop_type_text"]
    assert typed[0] == "章佳豪" and len(typed) >= 2      # the whole name found nothing


def test_two_similar_names_are_asked_about_not_guessed(line):
    fake = line(FakeLine(["張家豪", "張佳豪"]))
    env = lc.handle("打開章佳豪的對話", "c")
    assert env["meta"]["reason"] == "line_open_chat_ambiguous"
    assert fake.open_chat is None


def test_nobody_like_it_is_said_honestly(line):
    fake = line(FakeLine(["王小明"], directory=["陳大文"]))
    env = lc.handle("打開章佳豪的對話", "c")
    assert env["meta"]["reason"] == "line_open_chat_not_found" and fake.open_chat is None


def test_without_line_in_play_it_is_not_claimed(monkeypatch):
    monkeypatch.setattr(lc, "_line_in_play", lambda m, c: False)
    assert lc.handle("幫我開啟章佳豪的對話", "c") is None
