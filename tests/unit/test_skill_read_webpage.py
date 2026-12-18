"""SKILL read_webpage — background HTTP read of a user-given public URL + summary.

Locks: trigger (URL + read cue, NOT YouTube / operate / local file), mutual exclusion,
run() summary path + honest excerpt fallback + honest error, and registration.
"""

from __future__ import annotations

import pytest

from app.agent import router
from app.agent.skills import read_webpage as rw
from app.agent.skills import registry as skill_registry


@pytest.fixture(autouse=True)
def _db():
    from app.db import database
    database.init_db()
    skill_registry._reset_for_tests(autoload=True)
    yield
    skill_registry._reset_for_tests(autoload=True)


@pytest.mark.parametrize("msg", [
    "讀這個網址在講什麼 https://news.site/article",
    "幫我看這個網頁的內容 https://blog.site/x",
    "https://docs.site/guide 這頁在說什麼",
    "幫我摘要 https://site/post",
])
def test_eligible_for_read_requests(msg):
    assert rw._eligible(msg, {}) is True


@pytest.mark.parametrize("msg", [
    "播這個 https://youtu.be/abc",            # YouTube -> youtube_play
    "幫我登入 https://site/login",            # operate, not read
    "幫我下載 https://site/file",             # operate
    "列出我桌面的檔案",                        # no URL
    "https://site/a",                         # URL but no read cue
])
def test_not_eligible(msg):
    assert rw._eligible(msg, {}) is False


def test_read_request_owns_it_not_other_skills():
    from app.agent.skills import file_browse as fb
    from app.agent.skills import youtube_play as yt
    msg = "讀這個網址在講什麼 https://news.site/article"
    assert rw._eligible(msg, {}) is True
    assert yt._eligible(msg, {}) is False        # not a play
    assert fb._eligible(msg, {}) is False
    assert router._task_skill_eligible("read_webpage", msg, None, None)


def test_run_summarises_when_provider_available(monkeypatch):
    from app.browser import web_read
    monkeypatch.setattr(web_read, "read",
                        lambda u, **k: {"ok": True, "url": u, "final_url": u,
                                        "title": "新青安政策說明", "text": "內容" * 50,
                                        "truncated": False})
    monkeypatch.setattr(rw, "_summarize", lambda title, text: "這頁在講新青安貸款的重點。")
    env = rw.run("讀這個網址 https://news.site/a 在講什麼", "c1")
    assert env["meta"]["reason"] == "read_webpage" and env["meta"]["summarized"] is True
    assert "新青安" in env["friendly_message"] and "只讀你給的這個公開網址" in env["friendly_message"]


def test_run_falls_back_to_excerpt_without_provider(monkeypatch):
    from app.browser import web_read
    monkeypatch.setattr(web_read, "read",
                        lambda u, **k: {"ok": True, "url": u, "final_url": u,
                                        "title": "標題", "text": "可讀的內容片段。" * 30,
                                        "truncated": True})
    monkeypatch.setattr(rw, "_summarize", lambda title, text: None)   # no provider/key
    env = rw.run("看這個網頁的內容 https://site/x", "c1")
    assert env["meta"]["summarized"] is False
    assert "可讀的內容片段" in env["friendly_message"]
    assert "沒接 AI" in env["friendly_message"]


def test_run_honest_on_unsafe_url(monkeypatch):
    from app.browser import web_read
    monkeypatch.setattr(web_read, "read", lambda u, **k: {"ok": False, "error": "unsafe_or_invalid_url"})
    env = rw.run("讀這個網址的內容 http://10.0.0.1/internal", "c1")
    assert env["meta"]["reason"] == "read_webpage_failed"
    assert env["status"] != "已完成" and "內網" in env["friendly_message"]


def test_registered_as_enabled_tier2_tool():
    spec = skill_registry.get("read_webpage")
    assert spec is not None and spec.enabled
    assert spec.kind == "tool" and spec.tier == 2 and spec.steps.is_valid()
    assert spec in skill_registry.tier_specs(2)
