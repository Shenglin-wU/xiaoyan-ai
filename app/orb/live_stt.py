"""Persistent Gemini Live input transcription for the desktop microphone.

This is an optional low-latency STT candidate. It only transcribes input audio;
the official router remains the single place that understands and executes a
command. Any connection, quota, or model failure is contained here so the
existing cloud-WAV/local-Whisper path can continue immediately.
"""
from __future__ import annotations

import asyncio
import os
import queue
import threading
import time
from typing import Callable

from app.agent.providers import live_voice
from app.voice import voice_lexicon


_TRANSCRIPT_STABLE_S = 0.22
# Before the next utterance opens, the previous one gets this long to finish
# arriving (Gemini Live input transcription carries no utterance id).
_PREVIOUS_SETTLE_MAX_S = 0.6
_KEEP_TEXTS = 8


def _merge_transcript(previous: str, piece: str) -> str:
    """Merge incremental chunks and provider revisions without duplicating text."""
    old = (previous or "").strip()
    new = (piece or "").strip()
    if not old:
        return new
    if not new:
        return old
    if new.startswith(old) or new.endswith(old):
        return new
    if old.startswith(new) or old.endswith(new):
        return old
    max_overlap = min(len(old), len(new))
    for size in range(max_overlap, 0, -1):
        if old[-size:] == new[:size]:
            return old + new[size:]
    return old + new


class LiveInputTranscriber:
    def __init__(self, on_partial: Callable[[str], None] | None = None):
        self.on_partial = on_partial or (lambda _text: None)
        self._queue: queue.Queue = queue.Queue(maxsize=256)
        self._run = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._token = 0
        self._gen = 0                  # +1 per start(); an older session thread stops
        # The utterance the SERVER is transcribing: the one whose activity was opened
        # last. A piece is that utterance's, whatever the microphone is doing now.
        self._rx_token = 0
        self._texts: dict[int, str] = {}
        self._last_piece_at = 0.0
        self._ended_at = 0.0           # when the server was told the last utterance ended
        self._last_text_at = 0.0
        self._text_event = threading.Event()
        self._turn_complete = threading.Event()
        self._ready = threading.Event()
        self.last_error = ""

    @property
    def enabled(self) -> bool:
        flag = os.environ.get("XIAOYAN_LIVE_STT", "1").lower()
        return flag not in {"0", "false", "no", "off"} and live_voice.available()

    @property
    def ready(self) -> bool:
        return self._run and self._ready.is_set()

    @property
    def _text(self) -> str:
        """The current utterance's transcript (kept for callers and diagnostics)."""
        return self._texts.get(self._token, "")

    @_text.setter
    def _text(self, value: str) -> None:
        self._texts[self._token] = str(value or "")

    def start(self) -> bool:
        if self._run or not self.enabled:
            return self._run
        self._run = True
        self._gen += 1
        gen = self._gen
        self._thread = threading.Thread(target=lambda: self._thread_main(gen),
                                        name="orb-live-stt", daemon=True)
        self._thread.start()
        return True

    def _wanted(self, gen) -> bool:
        return bool(self._run and (gen is None or gen == self._gen))

    def stop(self) -> None:
        self._run = False
        self._offer(("stop", 0, b""))
        self._ready.clear()

    def begin(self) -> int:
        with self._lock:
            self._token += 1
            token = self._token
            self._texts[token] = ""
            for old in sorted(self._texts)[:-_KEEP_TEXTS]:
                self._texts.pop(old, None)
            self._last_text_at = 0.0
            self._text_event.clear()
            self._turn_complete.clear()
        self._offer(("begin", token, b""))
        return token

    def push(self, token: int, pcm16: bytes) -> None:
        if self._run and pcm16:
            self._offer(("audio", int(token), bytes(pcm16)))

    def finish(self, token: int) -> None:
        if self._run:
            self._offer(("end", int(token), b""))

    def result(self, token: int, timeout: float = 0.45) -> dict:
        started = time.monotonic()
        deadline = started + max(0.0, timeout)
        while time.monotonic() < deadline:
            self._text_event.wait(min(0.08, max(0.0, deadline - time.monotonic())))
            with self._lock:
                has_text = (bool(self._texts.get(int(token), "").strip())
                            and int(token) == self._token)
                stable_for = time.monotonic() - self._last_text_at if self._last_text_at else 0.0
            if has_text and (
                    self._turn_complete.is_set()
                    or stable_for >= _TRANSCRIPT_STABLE_S):
                break
        with self._lock:
            text = self._texts.get(int(token), "") if int(token) == self._token else ""
        return {
            "ok": bool(text.strip()),
            "text": text.strip(),
            "avg_lp": 0.0 if text.strip() else -9.0,
            "no_sp": 0.0 if text.strip() else 1.0,
            "source": "cloud:live" if text.strip() else "cloud:live",
            "reason": "ok" if text.strip() else (self.last_error or "live_no_transcript"),
            "latency_s": round(time.monotonic() - started, 3),
        }

    def _offer(self, item: tuple[str, int, bytes]) -> None:
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(item)
            except (queue.Empty, queue.Full):
                pass

    def _thread_main(self, gen=None) -> None:
        try:
            asyncio.run(self._run_async(gen))
        except Exception as exc:  # noqa: BLE001
            self.last_error = type(exc).__name__
        finally:
            self._ready.clear()

    async def _run_async(self, gen=None) -> None:
        backoff = 0.5
        while self._wanted(gen):
            session = live_voice.LiveVoiceSession(
                input_transcription=True,
                manual_activity=True,
                system_instruction=(
                    "只做語音逐字轉錄，不要執行任何任務。只接受台灣中文與英文。"
                    "中文必須輸出台灣繁體中文，英文保留英文，不可互相翻譯或改寫；"
                    "不可輸出日文或韓文。只有產品名稱與使用者設定的英文名字可保留原文。"
                    + voice_lexicon.stt_entity_prompt_snippet(max_words=100)
                ),
            )
            try:
                await session.connect()
                self.last_error = ""
                self._ready.set()
                backoff = 0.5
                sender = asyncio.create_task(self._sender(session, gen))
                receiver = asyncio.create_task(self._receiver(session, gen))
                done, pending = await asyncio.wait(
                    {sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*done, *pending, return_exceptions=True)
            except Exception as exc:  # noqa: BLE001
                self.last_error = type(exc).__name__
                self._ready.clear()
            finally:
                await session.close()
            if self._wanted(gen):
                await asyncio.sleep(backoff)
                backoff = min(8.0, backoff * 2.0)

    async def _sender(self, session: live_voice.LiveVoiceSession, gen=None) -> None:
        while self._wanted(gen):
            kind, token, payload = await asyncio.to_thread(self._queue.get)
            if kind == "stop":
                return
            with self._lock:
                current = self._token
            if token != current:
                continue
            if kind == "begin":
                await self._settle_previous()
                self._open_activity(token)
                await session.start_activity()
            elif kind == "audio":
                await session.send_audio(payload)
            elif kind == "end":
                await session.end_activity()
                self._ended_at = time.monotonic()

    async def _settle_previous(self) -> None:
        """Let the utterance just ended finish arriving before the next one opens.

        The transcript of an utterance can arrive after the microphone has moved on
        to the next one. Pieces are credited to the activity the server has open, so
        the next activity opens once the previous transcript has been quiet for a
        moment (bounded - the new audio waits in the queue, it is not lost)."""
        with self._lock:
            previous = self._rx_token
        if not previous:
            return
        # Counted from when that utterance ended: by the time the next one starts,
        # most of the wait has usually passed already.
        started = self._ended_at or time.monotonic()
        while time.monotonic() - started < _PREVIOUS_SETTLE_MAX_S:
            with self._lock:
                heard = bool(self._texts.get(previous))
                quiet_for = (time.monotonic() - self._last_piece_at
                             if self._last_piece_at else 0.0)
            if heard and quiet_for >= _TRANSCRIPT_STABLE_S:
                return
            await asyncio.sleep(0.04)

    def _open_activity(self, token: int) -> None:
        with self._lock:
            self._rx_token = int(token)
            self._texts.setdefault(int(token), "")

    def _on_piece(self, piece: str) -> None:
        """A transcript piece from the server: it belongs to the activity it has open.

        Late text of utterance N used to be merged into utterance N+1 (the text was
        reset at begin, then the late piece arrived) and shown as N+1's subtitle."""
        piece = str(piece or "").strip()
        if not piece:
            return
        with self._lock:
            owner = self._rx_token
            if not owner:
                return
            merged = _merge_transcript(self._texts.get(owner, ""), piece)
            self._texts[owner] = merged
            self._last_piece_at = time.monotonic()
            current = owner == self._token
            if current:
                self._last_text_at = self._last_piece_at
                self._text_event.set()
        if not current:
            return                        # an earlier utterance's tail: not this subtitle
        try:
            self.on_partial(merged)
        except Exception:  # noqa: BLE001
            pass

    async def _receiver(self, session: live_voice.LiveVoiceSession, gen=None) -> None:
        async for event in session.events():
            if not self._wanted(gen):
                return
            if event.get("turn_complete"):
                self._turn_complete.set()
            self._on_piece(str(event.get("input_transcript") or ""))
