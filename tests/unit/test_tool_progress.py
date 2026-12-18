"""A long tool says where it is: a whole video took a minute and the spinner said
「我正在操作。」 the entire time, which looked frozen."""

from __future__ import annotations

import time

from app.agent import progress_bus as pb


def _collect():
    got = []
    return got, pb.Emitter(got.append)


def test_a_tool_reports_its_stages_through_the_loops_emitter():
    got, emitter = _collect()
    with pb.tool_scope(emitter, "video_produce"):
        pb.report("畫面 1/5 段完成")
        pb.report("畫面 1/5 段完成")                 # the same line twice is said once
        pb.report("剪接輸出中 40%", fraction=0.4)
    texts = [e["message"] for e in got]
    assert texts == ["畫面 1/5 段完成", "剪接輸出中 40%"]
    assert all(e["event"] == pb.EXECUTING and e["tool"] == "video_produce" for e in got)
    assert got[-1]["data"]["fraction"] == 0.4


def test_the_same_stage_is_throttled_but_a_new_stage_is_not():
    got, emitter = _collect()
    with pb.tool_scope(emitter, "video_edit"):
        for p in range(0, 100, 10):
            pb.report(f"剪接輸出中 {p}%")
        pb.report("人臉打馬賽克中")
    texts = [e["message"] for e in got]
    assert texts[0] == "剪接輸出中 0%" and texts[-1] == "人臉打馬賽克中" and len(texts) < 6


def test_a_quiet_tool_gets_a_heartbeat_with_the_time_spent(monkeypatch):
    monkeypatch.setattr(pb, "HEARTBEAT_SECONDS", 0.1)
    got, emitter = _collect()
    with pb.tool_scope(emitter, "create_video"):
        time.sleep(2.5)
    beats = [e for e in got if e["data"].get("heartbeat")]
    assert beats and "還在進行" in beats[0]["message"] and "AI 影片" in beats[0]["message"]


def test_outside_a_scope_or_without_a_sink_nothing_happens():
    pb.report("畫面 1/5 段完成")                     # no scope: a no-op, never an error
    with pb.tool_scope(pb.NULL_EMITTER, "video_edit"):
        pb.report("剪接輸出中 10%")
    got, emitter = _collect()
    with pb.tool_scope(emitter, "video_edit"):
        pass
    pb.report("after")                               # the scope is closed
    assert got == []


def test_media_tools_have_their_own_first_words():
    assert "影片" in pb.humanize(pb.EXECUTING, "video_produce")
    assert pb.humanize(pb.EXECUTING, "create_image") != pb.humanize(pb.EXECUTING, "unknown_tool")


def test_the_stream_keepalive_repeats_what_the_user_was_last_told(monkeypatch):
    """The keep-alive said 「我還在想」 over 「畫面 4/6 段完成」 while a tool worked."""
    import json
    import threading

    from app.agent import router

    release = threading.Event()

    def core(message, conversation_id, **kw):
        kw["_emitter"].emit(pb.EXECUTING, tool="video_produce", message="畫面 4/6 段完成")
        release.wait(5)
        raise RuntimeError("stop here")

    monkeypatch.setattr(router, "_execute_turn_core", core)
    monkeypatch.setattr(router, "STREAM_KEEPALIVE_S", 0.2)
    frames = []
    for chunk in router.handle_chat_stream("做一支影片", "keepalive-test"):
        if chunk.startswith("data:"):
            frames.append(json.loads(chunk[5:]))
        if any(f.get("heartbeat") for f in frames):
            break
    release.set()
    beat = next(f for f in frames if f.get("heartbeat"))
    assert beat["message"] == "畫面 4/6 段完成"
