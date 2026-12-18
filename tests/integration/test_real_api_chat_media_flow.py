"""賈維斯化前端接線 §四/§六: the real /api/chat HTTP endpoint, with the brain
forced unreachable, still plays a low-risk YouTube request through the deterministic
youtube_play route and returns a natural reply -- never 'AI unavailable'.

Fully faked: the YouTube search and the browser navigation are stubbed. This test
used to stub only media_entry.play, which the route no longer calls, so it opened a
real (bundled) browser window, maximised it and loaded YouTube on the owner's screen.
"""

from __future__ import annotations

from app.tools import results


def test_api_chat_media_low_risk_does_not_dead_end(monkeypatch):
    # stub network/browser BEFORE creating the app so startup probe is fast + offline
    from app.providers import provider_health
    monkeypatch.setattr(provider_health, "check",
                        lambda *a, **k: {"providers": {"claude": "tls_error"}, "any_ok": False,
                                         "ssl_backend": "windows_system_store",
                                         "brain_state": {"code": "tls_error", "label": "x"},
                                         "details": {}})
    from app.agent import executor, router
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    monkeypatch.setattr("app.browser.youtube_search.fetch_results",
                        lambda q, **k: [{"video_id": "abc123def45", "title": "抖音熱門音樂 合輯",
                                         "length_seconds": 1800}])
    navigated = []
    real_run = executor.run_tool

    def fake_run(name, args, **kw):
        if name == "browser_navigate":
            navigated.append(args.get("url"))
            return results.ok("已開啟", {"url": args.get("url")}, executed=True, verified=True)
        return real_run(name, args, **kw)

    monkeypatch.setattr(executor, "run_tool", fake_run)
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as c:
        r = c.post("/api/chat", json={"message": "幫我播放 YouTube 抖音音樂",
                                      "conversation_id": "itc_media", "client_mode": "test"})
    assert r.status_code == 200
    d = r.json()
    blob = (d.get("display_text", "") or "") + (d.get("friendly_message", "") or "")
    assert "無法連線" not in blob and "你可以自己" not in blob
    # Media commands use the deterministic pre-provider route directly. That is not a
    # provider-failure fallback and must not be labelled as one.
    meta = d.get("meta") or {}
    assert meta.get("reason") == "youtube_play"
    assert meta.get("tool_loop") is False
    assert not (d.get("context_update") or {}).get("fallback_used")
    assert meta.get("mode") in {"play_first", "play_pick"}
    assert navigated and "abc123def45" in navigated[0]
