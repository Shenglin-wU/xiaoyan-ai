"""A publish to a logged-out account says so.

Owner, 2026-10-14: 「我想發文 fb 關於最新的房地產新聞 幫我發文」 opened Facebook on its
sign-in page (登入 / 尋找你的帳號並登入。 / 忘記密碼？ / 建立新帳號) and the reply was
「內容還沒完整放進發文框，我先把它準備好，還沒有發布。」.
"""

from __future__ import annotations

from app.agent import loop, session_readiness
from app.tools.results import ToolResult

FB_SIGN_IN = {"primary_actions": [{"ref": "page:0:12", "role": "button", "name": "登入"}],
              "result_links": [{"ref": "page:0:9", "role": "link", "name": "尋找你的帳號並登入。"},
                               {"ref": "page:0:13", "role": "link", "name": "忘記密碼？"},
                               {"ref": "page:0:14", "role": "link", "name": "建立新帳號"}]}


def test_a_sign_in_page_is_not_read_as_a_logged_in_one():
    els = [e for v in FB_SIGN_IN.values() for e in v]
    assert session_readiness.detect_page_blockers(els)["login_required"]
    logged_in = [{"name": "在想些什麼？"}, {"name": "帳號"}, {"name": "登出"}]
    assert not session_readiness.detect_page_blockers(logged_in)["login_required"]


def test_the_snapshot_names_the_sign_in_wall(monkeypatch):
    from app.tools import browser

    monkeypatch.setattr(browser.runtime_router, "execute",
                        lambda action, payload, timeout=30: {"success": True, "groups": FB_SIGN_IN,
                                                             "revision": 2})
    r = browser._snapshot({})
    assert r.success and (r.data["obstruction"] or {}).get("reason") == "login_required"


def test_the_publish_stops_and_says_to_sign_in():
    ctx: dict = {}
    snap = ToolResult(success=True, summary="", data={"obstruction": {"reason": "login_required"}},
                      executed=True, verified=True)
    loop._track_publish(ctx, "", "browser_snapshot", snap)
    assert ctx["publish"]["login_required"]
    msg = loop._publish_stall_message({"next_action": "fill_editor"}, ctx["publish"])
    assert "登出" in msg and "登入" in msg and "發文框" not in msg


def test_a_logged_in_feed_with_a_small_dialog_is_not_a_sign_in_wall():
    """Live, the same afternoon: Facebook logged in (「王小明，在想些什麼？」, Messenger),
    a small 「關閉／確定／稍後再說」 dialog over it, and the snapshot said login_required."""
    feed = [{"name": "搜尋 Facebook", "role": "edit"}, {"name": "你的個人檔案", "role": "button"},
            {"name": "關閉", "role": "button"}, {"name": "確定", "role": "button"},
            {"name": "稍後再說", "role": "button"}, {"name": "王小明，在想些什麼？", "role": "button"},
            {"name": "要儲存登入資料和密碼嗎？", "role": "text"}, {"name": "登入資料", "role": "text"}]
    assert not session_readiness.detect_page_blockers(feed)["login_required"]
    asks_again = feed + [{"name": "密碼", "role": "edit"}]       # a real password box
    assert session_readiness.detect_page_blockers(asks_again)["login_required"]
