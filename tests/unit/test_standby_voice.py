"""Background standby voice (Stage 2): the event-handling core, deps injected (offline).

No mic / whisper / LLM / speakers — fakes are injected, so these lock the honest flow:
a captured command → transcribe → ONE agent call → speak, and the honest skips (no wake,
empty transcript, woke-but-no-command) that must NEVER reach the agent or the speakers.
"""

from __future__ import annotations

from app.voice import standby_service as ss


def _svc(**kw):
    calls = {"transcribe": [], "agent": [], "speak": [], "state": [], "cue": []}

    def transcribe(path):
        calls["transcribe"].append(path)
        return kw.get("transcript", "現在台北幾度")

    def agent(text, cid):
        calls["agent"].append((text, cid))
        return kw.get("envelope", {"speakable_text": "台北現在 28 度。"})

    def speak(text):
        calls["speak"].append(text)
        return True

    svc = ss.StandbyVoiceService(
        "小安", conversation_id="t", transcribe=transcribe, agent=agent, speak=speak,
        cue=lambda kind: calls["cue"].append(kind),
        on_state=lambda s: calls["state"].append(s), out_dir=".")
    return svc, calls


def test_command_audio_flows_transcribe_agent_speak():
    svc, calls = _svc()
    res = svc.handle_event({"event": "command_audio", "path": "nope_missing.wav"})
    assert res == {"transcript": "現在台北幾度", "handled": True, "spoke": True}
    assert calls["transcribe"] == ["nope_missing.wav"]
    assert calls["agent"] == [("現在台北幾度", "t")]      # the ONE agent path, with the transcript
    assert calls["speak"] == ["台北現在 28 度。"]          # speakable reply spoken
    assert calls["state"][-1] == "待命中"                  # ends back on standby


def test_empty_transcript_never_reaches_agent():
    svc, calls = _svc(transcript="")
    res = svc.handle_event({"event": "command_audio", "path": "x.wav"})
    assert res == {"transcript": "", "handled": False}
    assert calls["agent"] == [] and calls["speak"] == []   # honest: heard nothing → no agent/voice


def test_reply_with_no_text_at_all_is_not_spoken():
    svc, calls = _svc(envelope={"ok": True})               # no speakable/display/friendly
    res = svc.handle_event({"event": "command_audio", "path": "x.wav"})
    assert res["handled"] is True and res["spoke"] is False
    assert calls["speak"] == []


def test_reply_falls_back_to_friendly_message():
    svc, calls = _svc(envelope={"friendly_message": "好的，已完成。"})
    svc.handle_event({"event": "command_audio", "path": "x.wav"})
    assert calls["speak"] == ["好的，已完成。"]


def test_long_display_text_spoken_as_short_form_not_a_wall():
    """A long display_text (e.g. an article) must be spoken as a CONCISE form, never read
    verbatim as a wall of speech."""
    wall = "。".join(f"這是第{i}句很長的內容用來測試是否會整段唸出來" for i in range(20))
    svc, calls = _svc(envelope={"display_text": wall})
    svc.handle_event({"event": "command_audio", "path": "x.wav"})
    assert len(calls["speak"]) == 1
    spoken = calls["speak"][0]
    assert spoken and len(spoken) < len(wall)              # shortened, not the raw wall


def test_speak_ps_doubles_single_quotes_no_injection():
    cmd = ss._speak_ps("關掉'; rm -rf /; '所有檔案", 0)
    ps = cmd[-1]
    assert "''; rm -rf /; ''" in ps                        # quotes doubled → stays one PS string
    assert cmd[0] == "powershell"


def test_command_audio_deletes_the_wav(tmp_path):
    wav = tmp_path / "cmd.wav"
    wav.write_bytes(b"RIFF....fake")
    svc, calls = _svc()
    svc.handle_event({"event": "command_audio", "path": str(wav)})
    assert not wav.exists()                                # transcribed wav is removed, never kept


def test_wake_and_no_command_and_error_do_not_call_agent():
    svc, calls = _svc()
    assert svc.handle_event({"event": "wake", "keyword": "小安"}) is None
    assert svc.state == "聆聽中"
    assert svc.handle_event({"event": "no_command"}) is None
    assert svc.state == "待命中"
    assert svc.handle_event({"event": "error", "error": "boom"}) is None
    assert svc.handle_event({"event": "listening"}) is None
    assert calls["agent"] == []                 # status events never run the agent...
    # ...but calling the name always gets a response: a cue + spoken 'I'm here' on no-command
    assert calls["cue"] == ["wake", "wake"]
    assert calls["speak"] == ["在，請說"]


def test_reply_speakable_prefers_speakable_then_friendly():
    assert ss._reply_speakable({"speakable_text": "A", "display_text": "B"}) == "A"
    assert ss._reply_speakable({"friendly_message": "F", "display_text": "B"}) == "F"
    assert ss._reply_speakable({}) == ""
