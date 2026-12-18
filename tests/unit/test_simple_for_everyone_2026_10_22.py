"""Simple enough for anyone (2026-10-22, owner: 「我需要他夠簡單」「放出去就是普通人也可以用」).
A walk-through as an ordinary person found: a wrong key told 「不是你的金鑰」, a member
with no key told to log in, a quota message with no time and no warning, answers that
listed every method there is, and lists with a blank line between every item."""

from __future__ import annotations

import datetime as dt
import urllib.error

from app.agent import quota_notice, response_formatter, router, tone_planner


def test_a_refused_key_is_called_a_key_problem(monkeypatch):
    from app.providers import provider_config

    monkeypatch.setattr(provider_config, "active_provider", lambda: "gemini")

    def boom():
        raise urllib.error.HTTPError("", 400, "API key not valid. Please pass a valid API key. API_KEY_INVALID",
                                     None, None)

    r = router._run_loop_safely(boom, "c1")
    assert r["meta"]["reason"] == "key_refused"
    assert "金鑰無效" in r["friendly_message"] and "更換 AI 金鑰" in r["friendly_message"]
    assert "不是你的金鑰" not in r["friendly_message"]

    def forbidden():
        raise urllib.error.HTTPError("", 403, "PERMISSION_DENIED", None, None)

    assert router._run_loop_safely(forbidden, "c1")["meta"]["reason"] == "key_refused"

    def ours():
        raise urllib.error.HTTPError("", 400, "Invalid JSON payload received", None, None)

    assert router._run_loop_safely(ours, "c1")["meta"]["reason"] == "provider_rejected_request"


def test_no_message_sends_people_to_a_settings_page_that_is_gone():
    for reason in ("no_api_key", "unknown_provider", "provider_init_error", "key_refused"):
        text = router._PROVIDER_REASON_FRIENDLY[reason]
        assert "設定頁" not in text and "API Key" not in text and "更換 AI 金鑰" in text


def test_the_quota_message_says_when_in_taiwan_time():
    # 2026-10-22 10:00 Taiwan = before the Pacific midnight (15:00 Taiwan in summer time)
    now = dt.datetime(2026, 10, 22, 10, 0, tzinfo=quota_notice.TAIPEI).timestamp()
    assert quota_notice.back_at(now) == "今天下午 3:00"
    later = dt.datetime(2026, 10, 22, 20, 0, tzinfo=quota_notice.TAIPEI).timestamp()
    assert quota_notice.back_at(later) == "明天下午 3:00"
    text = quota_notice.spent_message(now)
    assert "今天下午 3:00 會恢復" in text and "twfzai.com/guide/api-key" in text
    assert router._provider_failed("daily_quota")["friendly_message"].startswith("今天免費的 AI 額度用完了")


def test_one_heads_up_a_day_when_the_last_free_models_are_left(monkeypatch):
    from app.agent import model_availability, model_router
    from app.db import database

    chain = model_router.free_tier_chain("gemini")
    store = {}
    monkeypatch.setattr(database, "get_setting", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(database, "set_setting", lambda k, v: store.__setitem__(k, v))
    monkeypatch.setattr(model_availability, "spent_today", lambda p: list(chain[:2]))
    assert quota_notice.heads_up() == ""                       # four left: nothing to say
    monkeypatch.setattr(model_availability, "spent_today", lambda p: list(chain[:-2]))
    note = quota_notice.heads_up()
    assert "快用完了" in note and "會重新補滿" in note
    assert quota_notice.heads_up() == ""                       # once a day


def test_a_list_is_one_block_and_a_flat_heading_heads_its_items():
    blocks = response_formatter.markdown_to_blocks(
        "防颱準備：\n\n- 民生物資：\n- 飲用水\n- 乾糧\n- 照明：\n- 手電筒")
    assert [b["type"] for b in blocks] == ["paragraph", "heading", "list", "heading", "list"]
    plain = response_formatter._blocks_to_plain(blocks)
    assert "【民生物資】\n・飲用水\n・乾糧" in plain and "\n\n・" not in plain


def test_a_plain_list_with_no_colons_stays_a_list():
    blocks = response_formatter.markdown_to_blocks("- 蘋果\n- 香蕉\n- 芭樂")
    assert blocks == [{"type": "list", "items": ["蘋果", "香蕉", "芭樂"]}]


def test_everyday_how_to_questions_are_answered_short():
    for q in ("怎麼把手機照片傳到電腦", "颱風天要準備什麼", "電腦好慢怎麼辦"):
        assert tone_planner.asks_how(q), q
        assert "一到三種" in tone_planner.plan({}, user_text=q)["directive"]
    for q in ("幫我想三個FB貼文的點子", "怎麼申請護照，步驟詳細一點", "幫我寫一封請假信", "明天會下雨嗎"):
        assert not tone_planner.asks_how(q), q


def test_the_orb_says_which_step_is_missing():
    from app.orb.app import Orb

    class Fake:
        missing_step_text = Orb.missing_step_text

    f = Fake()
    f._gate_state = (True, True, False)
    assert "貼上 AI 金鑰" in f.missing_step_text() and "登入" not in f.missing_step_text()
    f._gate_state = (False, False, False)
    assert "登入" in f.missing_step_text()


def test_paste_from_clipboard_finds_the_key_and_never_shows_what_was_copied(monkeypatch):
    """Route A (owner, 2026-10-22): the key card reads the clipboard only when its
    button is pressed. A fake clipboard here - a test must not touch the real one."""
    import tkinter as tk

    from app.orb import app as orb

    root = tk.Tk()
    root.withdraw()
    try:
        card = orb.Onboarding(root, True, True, False, {})
        sent = []
        card._do_key = lambda: sent.append(card.e_key.get())
        monkeypatch.setattr(card, "clipboard_get", lambda: "我的金鑰是：AIza" "SyA1234567890abcdefghijklmnopqrstuv ，謝謝")
        card._paste_key()
        assert sent == ["AIza" "SyA1234567890abcdefghijklmnopqrstuv"]
        assert "AIza…stuv" in card.status.cget("text")
        monkeypatch.setattr(card, "clipboard_get", lambda: "gen-lang-client-0123456789")
        card._paste_key()
        assert "專案名稱" in card.status.cget("text") and "0123456789" not in card.status.cget("text")
        assert len(sent) == 1
        monkeypatch.setattr(card, "clipboard_get", lambda: "")
        card._paste_key()
        assert "剪貼簿是空的" in card.status.cget("text")
        card.destroy()
    finally:
        root.destroy()


def test_letting_clicks_through_says_how_to_come_back():
    """Once clicks go through the ball it cannot be right-clicked again: the way back
    (the tray icon's 一般模式) is said when the ball's own menu switches it."""
    from app.orb.app import Orb

    said, modes = [], []

    class Panel:
        def _add(self, kind, text):
            said.append(text)

        def show(self):
            said.append("shown")

    class Fake:
        _let_clicks_through = Orb._let_clicks_through
        panel = Panel()

        def set_mode(self, mode):
            modes.append(mode)

    Fake()._let_clicks_through()
    assert modes == ["through"] and "一般模式" in said[0] and said[-1] == "shown"
