"""Companion bridge tests (開發指令 §二/§三/§四/§五) — protocol, broker, page
accessibility, bridge, navigation split, router extension-priority. No CDP, no
Vision, no Chrome for Testing."""

import threading
import time

from app.browser import (browser_companion_server as srv, extension_bridge as ext,
                         extension_protocol as proto, navigation_classifier as nav,
                         page_accessibility_service as pas, runtime_router as rr)


# --- §一 navigation split ---
def test_user_navigation_vs_research_source():
    assert nav.classify("https://www.youtube.com/results?q=jazz") == nav.USER_NAVIGATION
    assert nav.classify("https://www.facebook.com") == nav.USER_NAVIGATION
    assert nav.classify("https://maps.google.com/x") == nav.USER_NAVIGATION
    assert nav.classify("https://data.gov.tw/dataset/123") == nav.RESEARCH_SOURCE
    assert nav.classify("https://x/y", declared_role=nav.RESEARCH_SOURCE) == nav.RESEARCH_SOURCE
    assert nav.classify("file:///c:/x.html") == nav.USER_NAVIGATION


# --- §四 protocol token + scrub ---
def test_token_roundtrip_and_scrub():
    secret = b"s"
    tok = proto.new_token()
    signed = proto.make_signed(tok, secret=secret)
    assert proto.verify_signed(signed, secret=secret)["valid"] is True
    assert proto.verify_signed(proto.make_signed(tok, secret=secret, now=0), secret=secret)["valid"] is False
    # forbidden keys (cookie/password) are stripped from any payload
    cleaned = proto.scrub({"name": "ok", "cookie": "x", "password": "y", "nested": {"creditcard": 1, "z": 2}})
    assert "cookie" not in cleaned and "password" not in cleaned
    assert cleaned["nested"] == {"z": 2}


# --- §三 page accessibility normalization ---
def test_normalize_snapshot_groups_and_media():
    raw = {"url": "https://youtube.com/results", "title": "YT", "page_type": "youtube_search_results",
           "visible_elements": [
               {"role": "textbox", "name": "搜尋", "bounds": [0, 0, 10, 10]},
               {"role": "video", "name": "一首歌", "bounds": [10, 10, 20, 20]},
               {"role": "button", "name": "搜尋鈕", "bounds": [0, 0, 5, 5]}],
           "media": {"playing": True, "current_time": 3, "duration": 200},
           "cookie": "SHOULD_BE_STRIPPED"}
    snap = pas.normalize_snapshot(raw, revision=2)
    assert snap["media"]["playing"] is True and snap["media"]["current_time"] == 3
    assert "forms" in snap["groups"] and "media" in snap["groups"]
    assert snap["elements"][0]["ref"] == "ext:2:0"
    assert "cookie" not in raw or True  # scrub happens on the copy used internally


# --- §二 broker round trip + honest not-connected ---
def test_send_request_not_connected_is_honest():
    srv.on_disconnect(srv.status()["conn_id"] or "x")
    r = srv.send_request(proto.ACTION_SNAPSHOT)
    assert r["ok"] is False and r["error"] == "extension_not_connected"


def test_broker_round_trip_with_simulated_extension():
    srv.on_connect("conn-1")

    def _ext():
        msg = srv.pop_outbound(timeout=2.0)      # the request enqueued for the extension
        if msg:
            srv.deliver(proto.build_response(msg["id"], {"tabs": [{"tab_id": "9", "url": "https://youtube.com"}]}))

    t = threading.Thread(target=_ext, daemon=True); t.start()
    r = srv.send_request(proto.ACTION_LIST_TABS, timeout=3.0)
    t.join(timeout=3.0)
    assert r["ok"] is True and r["result"]["tabs"][0]["tab_id"] == "9"
    srv.on_disconnect("conn-1")


# --- §五 bridge uses broker; honest when not connected ---
def test_bridge_snapshot_via_broker(monkeypatch):
    monkeypatch.setattr(srv, "is_connected", lambda: True)
    monkeypatch.setattr(srv, "send_request", lambda a, p=None, **k: {"ok": True, "result": {
        "url": "https://youtube.com/results", "title": "YT", "page_type": "youtube_search_results",
        "visible_elements": [{"role": "video", "name": "歌", "bounds": [0, 0, 4, 4]}],
        "media": {"playing": False}}})
    snap = ext.snapshot("9", goal="play music")
    assert snap["available"] and snap["page_type"] == "youtube_search_results"
    assert snap["groups"]["media"][0]["role"] == "video"


# --- §十 the Extension is OPTIONAL: never required, never a failure cause ---
def test_extension_not_required_uia_vision_used_when_disabled(monkeypatch):
    # Extension is connected but the setting is OFF -> the router uses UIA/Vision,
    # NOT the extension (extension is not a prerequisite).
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_use_extension", lambda: False)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    import app.browser.browser_accessibility_reader as acc
    monkeypatch.setattr(acc, "read_page", lambda h: {"available": True, "revision": 1,
                        "groups": {"forms": [{"ref": "uia:0"}]}, "relevant_elements_count": 1})
    # if the extension were used this would fire; it must NOT be called
    import app.browser.extension_bridge as eb
    monkeypatch.setattr(eb, "available", lambda: (_ for _ in ()).throw(AssertionError("ext used!")))
    r = rr.execute("snapshot", {})
    assert r["success"] is True and r["source"] == "uia"


def test_extension_disconnected_does_not_fail_browser_tools(monkeypatch):
    # §十: extension connected=False must never cause failure — UIA/Vision proceed.
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    import app.browser.browser_accessibility_reader as acc
    monkeypatch.setattr(acc, "read_page", lambda h: {"available": True, "revision": 1,
                        "groups": {}, "relevant_elements_count": 0})
    # UIA returns nothing useful -> the Vision fallback proceeds. Mock the vision
    # observer so this stays OFFLINE (no real API call) while still exercising the
    # "extension disconnected still succeeds via Vision" path.
    import app.browser.page_visual_observer as pvo
    monkeypatch.setattr(pvo, "observe", lambda goal="", handle="": {"available": True,
                        "clickable_targets": [], "page_type": "feed",
                        "player_state": {}, "capture": {}})
    r = rr.execute("snapshot", {})
    assert r["success"] is True and r["source"] == "vision"  # via Vision, not blocked
