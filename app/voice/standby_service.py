"""Background standby voice loop (Stage 2): wake → record → whisper → Agent → speak.

Runs in the SERVER process (no browser). It drives the isolated KWS worker (wake-word +
command capture), transcribes each captured command with the local whisper engine, sends
the text through the ONE agent path (``router.handle_chat`` — no second loop / registry /
runtime), and speaks the reply on the local speakers via Windows SAPI. Honest state;
restarts the worker if it dies; clean stop.

24h standby ≠ 24h recording: only the short command utterance AFTER a wake is captured and
transcribed; ambient audio only ever reaches the local KWS spotter (never whisper, never the
LLM) and never leaves the machine. The wav is deleted right after transcription.

Dependencies (transcribe / agent / speak) are injected with real defaults so the event
handling is unit-testable offline without a mic, whisper, an LLM, or speakers.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from typing import Callable, Optional

from app import paths
from app.logging_setup import get_logger
from app.voice.wakeword import kws_bridge

logger = get_logger("app.voice.standby_service")


def _speak_ps(text: str, rate: int) -> list[str]:
    """Build the PowerShell SAPI command. The text is embedded in a single-quoted PS string
    with '' doubling, so ; $() ` etc. in a (whisper-transcribed) command cannot break out."""
    safe = (text or "").replace("'", "''")
    rate = int(max(-10, min(10, rate)))
    ps = ("Add-Type -AssemblyName System.Speech;"
          "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
          f"$s.Rate={rate};$s.Speak('{safe}');$s.Dispose()")
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]


def speak_local(text: str, *, rate: int = 0) -> bool:
    """Speak text on the local default audio device via Windows SAPI (no wav file — plays
    straight to the speakers, which is what a background butler needs). Honest bool."""
    if not (text or "").strip():
        return False
    try:
        proc = subprocess.run(_speak_ps(text, rate), capture_output=True, timeout=60)
        return proc.returncode == 0
    except Exception:  # noqa: BLE001 — speaking is best-effort; never crash the loop
        return False


def _beep(kind: str = "wake") -> None:
    """Instant audible cue so the user KNOWS they were heard — a background butler has no
    screen. 'wake' = a short high tone right after the wake word ('I'm listening, go ahead');
    'miss' = a lower tone when no command followed ('I woke but didn't catch a command')."""
    try:
        import winsound

        if kind == "miss":
            winsound.Beep(440, 180)
        else:
            winsound.Beep(880, 120)
    except Exception:  # noqa: BLE001 — a cue is best-effort; never crash the loop
        pass


def _default_transcribe(path: str) -> str:
    from app.voice.stt import whisper_bridge

    res = whisper_bridge.transcribe_file(path)
    return (res.get("text") or "").strip() if res.get("ok") else ""


def _default_agent(text: str, conversation_id: str) -> dict:
    from app.agent import router

    return router.handle_chat(text, conversation_id)


def _reply_speakable(envelope: dict) -> str:
    """The SHORT spoken form of an agent reply: speakable_text (the composer's spoken form)
    → friendly_message (already short) → a 1–3 sentence form DERIVED from display_text.
    Never the raw display_text wall (a long article must not be read verbatim) and never
    tool JSON."""
    spk = (envelope.get("speakable_text") or "").strip()
    if spk:
        return spk
    fm = (envelope.get("friendly_message") or "").strip()
    if fm:
        return fm
    dt = (envelope.get("display_text") or "").strip()
    if dt:
        from app.agent import voice_response_planner as vrp

        return vrp.to_speakable(dt, max_sentences=3)   # concise, never the raw wall
    return ""


def _audio_out_dir() -> str:
    d = paths.DATA_ROOT / "voice_cmd"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


class StandbyVoiceService:
    """Wake-word standby: spawn the KWS worker, react to its events. The event handling is
    pure-ish (deps injected); the subprocess + reader thread are the only side effects."""

    def __init__(self, wake_word: str, *, conversation_id: str = "standby-voice",
                 on_state: Optional[Callable[[str], None]] = None,
                 transcribe: Optional[Callable[[str], str]] = None,
                 agent: Optional[Callable[[str, str], dict]] = None,
                 speak: Optional[Callable[[str], bool]] = None,
                 cue: Optional[Callable[[str], None]] = None,
                 out_dir: Optional[str] = None) -> None:
        self.wake_word = (wake_word or "").strip()
        self.conversation_id = conversation_id
        self._on_state = on_state or (lambda s: None)
        self._transcribe = transcribe or _default_transcribe
        self._agent = agent or _default_agent
        self._speak = speak or speak_local
        self._cue = cue or _beep
        self._out_dir = out_dir or _audio_out_dir()
        self._proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.state = "stopped"

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _set_state(self, s: str) -> None:
        self.state = s
        try:
            self._on_state(s)
        except Exception:  # noqa: BLE001
            pass

    # ── the testable core ────────────────────────────────────────────────────
    def handle_event(self, ev: dict) -> Optional[dict]:
        """React to ONE worker event. Returns a small result dict for command events
        (so tests can assert transcribe→agent→speak happened) or None for status events."""
        kind = ev.get("event")
        if kind == "listening":
            self._set_state("待命中")
            return None
        if kind == "wake":
            self._cue("wake")                 # instant audible 'I heard you, go ahead' cue
            self._set_state("聆聽中")          # heard the name; now capturing the command
            return None
        if kind == "no_command":
            # Called by name but no command followed → 小言 must still ANSWER (使用者:我叫他
            # 他必須回我). A short spoken 'I'm here, go ahead' instead of dying silently.
            self._cue("wake")
            self._speak("在，請說")
            self._set_state("待命中")
            return None
        if kind == "error":
            logger.warning("kws worker error: %s", ev.get("error"))
            return None
        if kind != "command_audio":
            return None
        # A captured command wav → transcribe → agent → speak.
        path = ev.get("path") or ""
        self._set_state("辨識中")
        text = ""
        try:
            text = self._transcribe(path)
        finally:
            try:
                if path and os.path.isfile(path):
                    os.remove(path)            # never accumulate recordings
            except Exception:  # noqa: BLE001
                pass
        if not text:
            self._set_state("待命中")          # whisper heard nothing usable → honest
            return {"transcript": "", "handled": False}
        self._set_state("執行中")
        envelope = self._agent(text, self.conversation_id)
        spoken = _reply_speakable(envelope or {})
        if spoken:
            self._set_state("回覆中")
            self._speak(spoken)
        self._set_state("待命中")
        return {"transcript": text, "handled": True, "spoke": bool(spoken)}

    # ── subprocess lifecycle (side-effecting shell) ──────────────────────────
    def available(self) -> bool:
        return bool(self.wake_word) and kws_bridge.live_available()

    def start(self) -> bool:
        if not self.available():
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="standby-voice", daemon=True)
        self._thread.start()
        return True

    def _run(self) -> None:
        backoff = 1.0
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        while not self._stop.is_set():
            cmd = kws_bridge.live_command(self.wake_word, capture_command=True,
                                          audio_out_dir=self._out_dir)
            try:
                self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True,
                                              encoding="utf-8", errors="replace", env=env)
            except Exception as e:  # noqa: BLE001
                logger.error("standby voice failed to start: %s", e)
                break
            self._set_state("啟動中")
            for line in self._proc.stdout:  # type: ignore[union-attr]
                if self._stop.is_set():
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                try:
                    self.handle_event(ev)
                except Exception as e:  # noqa: BLE001 — one bad command must not kill standby
                    logger.warning("standby handle_event error: %s", e)
            if self._stop.is_set():
                break
            # Worker exited unexpectedly → restart with exponential backoff (a 24/7 butler
            # should recover from a crashed spotter, not silently go deaf).
            logger.warning("standby worker exited; restarting in %.1fs", backoff)
            self._set_state("重啟中")
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 30.0)
        self._set_state("stopped")

    def stop(self) -> None:
        self._stop.set()
        p = self._proc
        if p:
            try:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        self._proc = None
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=6)               # let the reader thread + restart loop converge
        self._set_state("stopped")
