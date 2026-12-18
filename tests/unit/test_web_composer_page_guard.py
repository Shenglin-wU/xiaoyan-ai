"""Web composer page guard: publishing must stop on the wrong page or chat UI."""

from __future__ import annotations

from types import SimpleNamespace

from app.browser import web_composer_agent as wca
from app.browser import site_profiles as sp


def test_clipboard_get_reads_clipresult(monkeypatch):
    from app.system import clipboard

    monkeypatch.setattr(clipboard, "read_text",
                        lambda: SimpleNamespace(ok=True, text="端午節快樂"))

    assert wca._clipboard_get() == "端午節快樂"  # noqa: SLF001


def test_non_ascii_prefers_clipboard_path():
    assert wca._keyboard_text_safe("plain ascii 123") is True  # noqa: SLF001
    assert wca._keyboard_text_safe("端午節快樂") is False  # noqa: SLF001


def test_facebook_fill_stops_on_line_page(monkeypatch):
    monkeypatch.setattr(wca, "_perceive", lambda *a, **k: {
        "available": True,
        "url": "https://page.line.me/id26304c?openQrModal=true",
        "title": "LINE OFFICIAL ACCOUNT",
        "elements": [
            {"ref": "x", "role": "button", "label": "帳號資訊",
             "bounds": [1, 1, 10, 10], "clickable_point": [5, 5], "source": "dom"},
        ],
    })

    r = wca.fill("draft text", handle="h", platform="facebook")

    assert r["result"] == "partial"
    assert r["why_stopped"] == "wrong_target_page"
    assert r["page_guard"]["blocked"] is True


def test_visible_facebook_tab_allows_stale_nonfacebook_dom_url():
    guard = wca._page_guard(  # noqa: SLF001
        {"url": "https://page.line.me/foo", "title": "LINE",
         "active_probable_domain": "facebook.com"},
        [{"label": "在想些什麼？", "role": "button"}],
        sp.FACEBOOK,
    )
    assert guard["blocked"] is False


def test_facebook_fill_reopens_target_when_foreground_is_google(monkeypatch):
    observations = [
        {
            "available": True,
            "url": "https://www.google.com/",
            "title": "Google",
            "active_probable_domain": "google.com",
            "elements": [
                {"ref": "search", "role": "textbox", "label": "搜尋 Google 或輸入網址",
                 "bounds": [560, 340, 1320, 430], "clickable_point": [900, 390],
                 "source": "uia"},
            ],
        },
        {
            "available": True,
            "url": "https://www.facebook.com/",
            "title": "Facebook",
            "active_probable_domain": "facebook.com",
            "elements": [],
        },
    ]

    def fake_perceive(*a, **k):
        return observations.pop(0) if len(observations) > 1 else observations[0]

    calls = []
    monkeypatch.setattr(wca, "_perceive", fake_perceive)
    monkeypatch.setattr("app.browser.operation_gateway.execute",
                        lambda op, payload, **k: calls.append((op, payload, k)) or
                        {"success": True})
    monkeypatch.setattr("app.browser.composer_action_ladder.locate",
                        lambda *a, **k: {"found": False, "editable": None,
                                         "method": "", "ladder": [],
                                         "attempts_count": 0, "candidate_count": 0,
                                         "compose_trigger_candidates": 0})

    r = wca.fill("draft text", handle="h", platform="facebook", task_id="t1")

    assert r["target_reopened"] is True
    assert calls[0][0] == "open_url"
    assert calls[0][1]["url"] == "https://www.facebook.com/"
    assert r["why_stopped"] == "composer_not_opened"


def test_facebook_fill_never_uses_google_searchbox_as_editor(monkeypatch):
    monkeypatch.setattr(wca, "_perceive", lambda *a, **k: {
        "available": True,
        "url": "https://www.google.com/",
        "title": "Google",
        "active_probable_domain": "google.com",
        "elements": [
            {"ref": "search", "role": "textbox", "label": "搜尋 Google 或輸入網址",
             "bounds": [560, 340, 1320, 430], "clickable_point": [900, 390],
             "source": "uia"},
        ],
    })
    monkeypatch.setattr("app.browser.operation_gateway.execute",
                        lambda *a, **k: {"success": False})

    r = wca.fill("draft text", handle="h", platform="facebook", task_id="t1")

    assert r["why_stopped"] == "target_page_not_verified"
    assert r["page_guard"]["reason"] == "target_page_not_verified"


def test_facebook_fill_stops_on_messenger_overlay(monkeypatch):
    monkeypatch.setattr(wca, "_perceive", lambda *a, **k: {
        "available": True,
        "url": "https://www.facebook.com/",
        "title": "Facebook",
        "elements": [
            {"ref": "m1", "role": "button", "label": "新消息",
             "bounds": [1, 1, 20, 20], "clickable_point": [10, 10], "source": "dom"},
            {"ref": "m2", "role": "textbox", "label": "致：",
             "bounds": [1, 21, 200, 50], "clickable_point": [20, 35], "source": "dom"},
            {"ref": "m3", "role": "button", "label": "發訊息",
             "bounds": [1, 51, 100, 80], "clickable_point": [20, 65], "source": "dom"},
        ],
    })

    r = wca.fill("draft text", handle="h", platform="facebook")

    assert r["result"] == "partial"
    assert r["why_stopped"] == "facebook_messenger_overlay"
    assert r["page_guard"]["blocked"] is True


def test_composer_ladder_gets_operation_goal_not_article_text(monkeypatch):
    monkeypatch.setattr(wca, "_perceive", lambda *a, **k: {
        "available": True,
        "url": "https://www.facebook.com/",
        "title": "Facebook",
        "elements": [],
    })
    seen = {}

    def fake_locate(*args, **kwargs):
        seen["goal"] = kwargs.get("goal", "")
        return {"found": False, "editable": None, "method": "",
                "ladder": [], "attempts_count": 0, "candidate_count": 0,
                "compose_trigger_candidates": 0}

    monkeypatch.setattr("app.browser.composer_action_ladder.locate", fake_locate)

    r = wca.fill("端午節快樂，今天一起吃粽子。", handle="h", platform="facebook")

    assert r["why_stopped"] == "composer_not_opened"
    assert "authoring_surface" in seen["goal"]
    assert "contenteditable" in seen["goal"]
    assert "端午節" not in seen["goal"]


def test_content_viewer_surface_is_normalized_before_composer_search(monkeypatch):
    observations = [
        {
            "available": True,
            "url": "https://www.facebook.com/reel/1749123696452657",
            "title": "Facebook Reel",
            "elements": [],
        },
        {
            "available": True,
            "url": "https://www.facebook.com/",
            "title": "Facebook",
            "elements": [],
        },
    ]

    def fake_perceive(*a, **k):
        return observations.pop(0) if len(observations) > 1 else observations[0]

    calls = []
    monkeypatch.setattr(wca, "_perceive", fake_perceive)
    monkeypatch.setattr("app.browser.operation_gateway.execute",
                        lambda op, payload, **k: calls.append((op, payload, k)) or
                        {"success": True})
    monkeypatch.setattr("app.browser.composer_action_ladder.locate",
                        lambda *a, **k: {"found": False, "editable": None,
                                         "method": "", "ladder": [],
                                         "attempts_count": 0, "candidate_count": 0,
                                         "compose_trigger_candidates": 0})

    r = wca.fill("draft text", handle="h", platform="facebook", task_id="t1")

    assert r["surface_normalized"] is True
    assert calls[0][0] == "open_url"
    assert calls[0][1]["url"] == "https://www.facebook.com/"
    assert calls[0][1]["same_tab"] is False
    assert calls[0][2]["task_type"] == "social_post"


def test_browser_chrome_uia_candidate_is_not_used_as_composer(monkeypatch):
    monkeypatch.setattr(wca, "_perceive", lambda *a, **k: {
        "available": True,
        "url": "https://www.facebook.com/",
        "title": "Facebook",
        "elements": [
            {"ref": "chrome-new-chat", "role": "button", "label": "New chat",
             "bounds": [713, 86, 800, 114], "clickable_point": [756, 100],
             "source": "uia"},
            {"ref": "post", "role": "button", "label": "王小明，在想些什麼？",
             "bounds": [660, 205, 1130, 248], "clickable_point": [895, 226],
             "source": "uia"},
        ],
    })
    seen = {}

    def fake_locate(ops, profile, **kwargs):
        obs = ops.observe()
        seen["labels"] = [c.get("label") for c in obs["classified"]]
        return {"found": False, "editable": None, "method": "",
                "ladder": [], "attempts_count": 0, "candidate_count": len(obs["classified"]),
                "compose_trigger_candidates": obs["counts"].get("composer_trigger", 0)}

    monkeypatch.setattr("app.browser.composer_action_ladder.locate", fake_locate)
    r = wca.fill("draft text", handle="h", platform="facebook")

    assert r["why_stopped"] == "composer_not_opened"
    assert "New chat" not in seen["labels"]
    assert "王小明，在想些什麼？" in seen["labels"]
