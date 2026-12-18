"""意見回饋 from the orb (owner, 2026-10-15: 「我需要用戶可以回饋」).

What a member writes goes to the website under their own account (support inbox +
the developer's mail), so it can be answered; the anonymous problem report stays
separate.
"""

from __future__ import annotations

import io
import json
import time
import tkinter as tk
import urllib.error

import pytest

import app.orb.app as orb
from app.orb import auth, feedback_dialog


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_feedback_is_sent_with_the_members_token(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=0):
        seen.update(url=req.full_url, auth=req.get_header("Authorization"),
                    body=json.loads(req.data.decode("utf-8")))
        return _Resp(json.dumps({"ok": True, "emailed": True}).encode("utf-8"))

    monkeypatch.setattr(auth, "stored_token", lambda: "tok-123")
    monkeypatch.setattr(auth.urllib.request, "urlopen", fake_urlopen)
    r = auth.send_feedback("希望可以加深色模式", "0.1.62")
    assert r["ok"] is True
    assert seen["url"].endswith("/api/desktop/feedback")
    assert seen["auth"] == "Bearer tok-123"
    assert seen["body"] == {"body": "希望可以加深色模式", "app_version": "0.1.62"}


def test_no_login_is_said_plainly(monkeypatch):
    monkeypatch.setattr(auth, "stored_token", lambda: "")
    r = auth.send_feedback("hi")
    assert r["ok"] is False and "登入" in r["message"]


def test_the_sites_own_reason_is_shown(monkeypatch):
    def refuse(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {},
                                     io.BytesIO(json.dumps({"message": "回饋送得太頻繁了"}).encode()))

    monkeypatch.setattr(auth, "stored_token", lambda: "tok")
    monkeypatch.setattr(auth.urllib.request, "urlopen", refuse)
    assert auth.send_feedback("x")["message"] == "回饋送得太頻繁了"


def test_offline_is_said_plainly(monkeypatch):
    def offline(req, timeout=0):
        raise OSError("no network")

    monkeypatch.setattr(auth, "stored_token", lambda: "tok")
    monkeypatch.setattr(auth.urllib.request, "urlopen", offline)
    assert "連不上官網" in auth.send_feedback("x")["message"]


@pytest.fixture
def root():
    r = tk.Tk()
    r.withdraw()
    yield r
    r.destroy()


def _dialog(root, send):
    d = feedback_dialog.FeedbackDialog(root, send=send)
    d.withdraw()
    return d


def _pump(root, until, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end and not until():
        root.update()
        time.sleep(0.02)


def test_an_empty_feedback_is_not_sent(root):
    calls = []
    d = _dialog(root, lambda body, ver: calls.append(body) or {"ok": True})
    d.submit()
    assert calls == [] and "先寫下" in d.status.cget("text")


def test_a_written_feedback_is_sent_and_thanked(root):
    calls = []
    d = _dialog(root, lambda body, ver: calls.append((body, ver)) or {"ok": True})
    d.text.insert("1.0", "  語音辨識常聽錯我的名字  ")
    d.submit()
    _pump(root, lambda: "謝謝" in d.status.cget("text"))
    assert calls and calls[0][0] == "語音辨識常聽錯我的名字"
    assert "謝謝" in d.status.cget("text")


def test_a_refusal_keeps_the_words_and_says_why(root):
    d = _dialog(root, lambda body, ver: {"ok": False, "message": "連不上官網，請確認網路後再送一次。"})
    d.text.insert("1.0", "想要深色模式")
    d.submit()
    _pump(root, lambda: "連不上" in d.status.cget("text"))
    assert "連不上" in d.status.cget("text")
    assert d.text.get("1.0", "end").strip() == "想要深色模式"
    assert str(d.send_button.cget("state")) == "normal", "can be sent again"


def test_the_orb_offers_feedback_in_its_menu_and_panel():
    import inspect

    src = inspect.getsource(orb)
    assert 'm.add_command(label="意見回饋", command=self.open_feedback)' in src
    assert '_icon_button(bar, "feedback", self.orb.open_feedback' in src
    assert "feedback" in orb._ICON_GLYPHS


def test_the_login_screen_says_free_until_june_2027():
    assert "2027 年 6 月 30 日" in orb.FREE_PERIOD_NOTE
    assert orb._zh_date("2027-06-30") == "2027 年 6 月 30 日"
