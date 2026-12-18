import time


def test_keepalive_tick_beats_core_and_warms_tts(monkeypatch):
    from app.runtime import heartbeat, keepalive, lifecycle

    heartbeat.init()
    lifecycle.set_state(lifecycle.READY)
    monkeypatch.setattr("app.runtime.heartbeat.probe_desktop",
                        lambda: {"healthy": True, "detail": "interactive_session"})
    monkeypatch.setattr("app.browser.existing_browser_executor.find_normal_browser_window",
                        lambda: {"browser": "chrome"})
    monkeypatch.setattr("app.voice.standby_runtime.start_if_enabled",
                        lambda: {"enabled": False, "running": False, "state": "stopped"})
    monkeypatch.setattr("app.voice.runtime.settings", lambda: {"voice_reply": True})
    monkeypatch.setattr("app.voice.tts.melo_daemon_client.available", lambda: True)
    monkeypatch.setattr("app.voice.tts.melo_daemon_client.warm_up",
                        lambda: {"ok": True, "already_ready": True})

    res = keepalive.tick(force_tts_warm=True)
    assert res["ok"] is True
    assert res["tts_warm"]["ok"] is True
    st = keepalive.status()
    assert st["tick_count"] >= 1
    assert st["last_success_at"] is not None
    assert st["last_error"] == ""
    assert st["last_tts_warm_result"]["ok"] is True
    agg = heartbeat.aggregate(ttl=60)
    assert agg["ok"] is True
    states = {s["name"]: s for s in agg["subsystems"]}
    assert states["desktop"]["healthy"] is True
    assert states["voice"]["healthy"] is True


def test_keepalive_status_records_failures(monkeypatch):
    from app.runtime import keepalive

    monkeypatch.setattr("app.runtime.heartbeat.beat",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))

    res = keepalive.tick()

    assert res["ok"] is False
    st = keepalive.status()
    assert "RuntimeError" in st["last_error"]
    assert st["tick_count"] >= 1


def test_keepalive_detects_resume_gap_and_resets_transport(monkeypatch):
    from app.runtime import heartbeat, keepalive, lifecycle

    heartbeat.init()
    lifecycle.set_state(lifecycle.READY)
    monkeypatch.setenv("XIAOYAN_RUNTIME_KEEPALIVE_S", "5")
    monkeypatch.setattr("app.runtime.heartbeat.probe_desktop",
                        lambda: {"healthy": True, "detail": "interactive_session"})
    monkeypatch.setattr("app.browser.existing_browser_executor.find_normal_browser_window",
                        lambda: {"browser": "chrome"})
    monkeypatch.setattr("app.voice.standby_runtime.start_if_enabled",
                        lambda: {"enabled": False, "running": False, "state": "stopped"})
    monkeypatch.setattr("app.voice.runtime.settings", lambda: {"voice_reply": False})
    reset = []
    monkeypatch.setattr("app.orb.cloud_stt.reset_connection", lambda: reset.append(True))
    with keepalive._STATE_LOCK:
        keepalive._STATE["last_tick_monotonic"] = time.monotonic() - 60

    result = keepalive.tick()

    assert result["resume_detected"] is True
    assert result["resume_gap_s"] >= 59
    assert reset == [True]
    assert keepalive.status()["resume_count"] >= 1


def test_keepalive_retries_pending_skill_upload_queue(monkeypatch):
    from app.runtime import heartbeat, keepalive, lifecycle

    heartbeat.init()
    lifecycle.set_state(lifecycle.READY)
    monkeypatch.setenv("XIAOYAN_SKILL_UPLOAD_RETRY_S", "5")
    monkeypatch.setattr("app.runtime.heartbeat.probe_desktop",
                        lambda: {"healthy": True, "detail": "interactive_session"})
    monkeypatch.setattr("app.browser.existing_browser_executor.find_normal_browser_window",
                        lambda: {"browser": "chrome"})
    monkeypatch.setattr("app.voice.standby_runtime.start_if_enabled",
                        lambda: {"enabled": False, "running": False, "state": "stopped"})
    monkeypatch.setattr("app.voice.runtime.settings", lambda: {"voice_reply": False})
    monkeypatch.setattr("app.agent.skill_share.queued_upload_status",
                        lambda: {"ok": True, "queued": 1, "reasons": ["upload_unreachable:TimeoutError"]})
    calls = []
    monkeypatch.setattr("app.agent.skill_share.process_upload_queue",
                        lambda limit=5: calls.append(limit) or {
                            "ok": True,
                            "processed": 1,
                            "uploaded": 1,
                            "remaining": 0,
                            "privacy": "counts_only_no_token_no_skill_content",
                        })
    with keepalive._STATE_LOCK:
        keepalive._STATE["last_tick_monotonic"] = time.monotonic()
        keepalive._STATE["last_skill_queue_retry_result"] = None
    keepalive._LAST_SKILL_QUEUE_RETRY = 0.0

    result = keepalive.tick()

    assert calls == [5]
    assert result["skill_queue_retry"]["uploaded"] == 1
    assert keepalive.status()["last_skill_queue_retry_result"]["remaining"] == 0
