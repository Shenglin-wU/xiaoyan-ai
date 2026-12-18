"""Progress event bus (§11) — emit human-phrased, real-time task progress so the
user sees activity immediately instead of a silent 10-second wait.

The loop (and router) call Emitter.emit(event_type, ...). A sink callback ships
each event somewhere — a queue for SSE streaming, or nowhere (no-op) for the
plain /api/chat path. Event text is phrased like a human assistant; the raw tool
name is carried separately in `tool` for the "查看執行過程" detail panel only.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

# Lifecycle event types (the brief's vocabulary).
ACCEPTED = "accepted"
UNDERSTANDING = "understanding"
UNDERSTOOD = "understood"
PLANNING = "planning"
THINKING = "thinking"          # heartbeat while a single LLM call runs long (§ no silent freeze)
STREAMING = "streaming"        # live reply text as the model streams it (cumulative in data.text)
SPEAKING_PREVIEW = "speaking_preview"  # safe first sentence after terminal gates pass
OBSERVING = "observing"
SELECTING_CHANNEL = "selecting_channel"
SELECTING_TOOL = "selecting_tool"
EXECUTING = "executing"
VERIFYING = "verifying"
REPLANNING = "replanning"
WAITING_CONFIRMATION = "waiting_confirmation"
WAITING_CLARIFICATION = "waiting_clarification"
RESPONDING = "responding"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"

# Default human phrasing per lifecycle event (no jargon).
_EVENT_TEXT = {
    ACCEPTED: "好的，我看到了，馬上幫你處理。",
    UNDERSTANDING: "我先理解一下你的意思。",
    UNDERSTOOD: "我了解你的目標了，正在安排怎麼做。",
    PLANNING: "我正在規劃接下來的步驟。",
    THINKING: "我還在想，這次比較久一點，再等我一下。",
    STREAMING: "我正在回覆…",
    SPEAKING_PREVIEW: "開始回覆。",
    OBSERVING: "我正在查看目前的狀態。",
    SELECTING_CHANNEL: "我正在選擇最快、最可靠的做法。",
    SELECTING_TOOL: "我正在決定下一步要怎麼操作。",
    EXECUTING: "我正在執行。",
    VERIFYING: "我正在確認結果。",
    REPLANNING: "正在依目前狀況調整做法…",
    WAITING_CONFIRMATION: "這個動作需要你的確認，我先停下來等你。",
    WAITING_CLARIFICATION: "我還需要確認一項必要資訊，再繼續處理。",
    RESPONDING: "我正在整理結果回覆你。",
    COMPLETED: "完成了。",
    FAILED: "這次沒能完成，我說明一下情況。",
    CANCELLED: "好的，已取消。",
}

# Human phrasing per tool (shown while EXECUTING). Site-agnostic.
_TOOL_TEXT = {
    "browser_navigate": "我正在開啟網頁。",
    "browser_snapshot": "我正在查看目前頁面的可操作內容。",
    "browser_click": "我正在點選頁面上的項目。",
    "browser_click_candidate": "我正在點選選定的項目。",
    "browser_type": "我正在輸入文字。",
    "browser_steps": "我正在一步一步填寫頁面。",
    "browser_find_candidates": "我正在挑選最相關的結果。",
    "browser_inspect_form": "我正在了解表單的欄位。",
    "browser_get_options": "我正在查看選單的選項。",
    "browser_select_option": "我正在選擇選單選項。",
    "browser_set_field": "我正在設定欄位內容。",
    "browser_verify_media": "我正在確認媒體是否真的在播放。",
    "browser_get_url": "我正在確認目前的網址。",
    "browser_screenshot": "我正在擷取畫面。",
    "browser_wait": "我稍等頁面載入完成。",
    # Publish flow — reflect the REAL stage, not just「正在操作瀏覽器」(§16).
    "browser_find_primary_commit_action": "我正在找出真正的發布按鈕。",
    "browser_commit_action": "我正在送出，並確認是否真的發布成功。",
    "browser_inspect_dialogs": "我正在確認發布介面跳出的提示。",
    "browser_inspect_blockers": "我正在檢查有沒有東西擋住操作。",
    "desktop_bring_to_front": "我正在把要操作的視窗移到前面，方便你看到。",
    "browser_bring_to_front": "我正在把瀏覽器視窗移到前面，方便你看到我的操作。",
    # Long media work: the tool reports its own stages on top of these.
    "video_produce": "我正在做影片：先畫畫面、錄旁白。",
    "video_edit": "我正在剪影片。",
    "video_info": "我正在看這支影片的內容。",
    "video_find": "我正在找你說的影片。",
    "video_transcript": "我正在聽影片裡說了什麼。",
    "create_image": "我正在畫圖。",
    "create_video": "我正在生成 AI 影片，這要一兩分鐘。",
    "make_music": "我正在做配樂。",
    "image_enhance": "我正在把圖片變清晰。",
    "image_ai_enhance": "我正在用 AI 修圖，會花一點時間。",
    "create_speech": "我正在錄語音。",
}


def humanize(event_type: str, tool: Optional[str] = None) -> str:
    if event_type == EXECUTING and tool:
        return _TOOL_TEXT.get(tool, "我正在操作。")
    return _EVENT_TEXT.get(event_type, "處理中…")


class Emitter:
    """Emits progress events to an optional sink. Safe to call when sink is None."""

    def __init__(self, sink: Optional[Callable[[dict], None]] = None) -> None:
        self._sink = sink

    def emit(self, event_type: str, *, tool: Optional[str] = None,
             message: Optional[str] = None, data: Optional[dict] = None) -> dict:
        payload: dict[str, Any] = {
            "event": event_type,
            "message": message or humanize(event_type, tool),
            "tool": tool,
            "data": data or {},
        }
        if self._sink is not None:
            try:
                self._sink(payload)
            except Exception:  # noqa: BLE001 progress must never break the task
                pass
        return payload


NULL_EMITTER = Emitter(None)


# ── progress from inside a long tool ────────────────────────────────────────
# A whole video takes a minute or more; the spinner said 「我正在操作。」 the entire time,
# which reads as frozen. The loop opens a scope around each tool call; the tool says
# where it is (「第 3/5 段畫面完成」「剪接輸出 40%」) through report(), and a quiet tool
# still gets a heartbeat with the time spent, so a long wait never looks like a hang.

import contextvars  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from contextlib import contextmanager  # noqa: E402

_TOOL_SCOPE: contextvars.ContextVar = contextvars.ContextVar("xiaoyan_tool_progress", default=None)
HEARTBEAT_SECONDS = 12.0
_MIN_GAP = 0.8                 # seconds between two reports of the same stage


class _Scope:
    def __init__(self, emitter: Emitter, tool: str) -> None:
        self.emitter, self.tool = emitter, tool
        self.started = self.last_t = time.monotonic()
        self.last_message = ""
        self.pending = None            # a throttled line, said before the next stage
        self.lock = threading.Lock()


def _stage(message: str) -> str:
    return "".join(ch for ch in message if not ch.isdigit() and ch not in "%/")


# Whether this thread is inside a tool call the agent loop made (with or without a stream
# to report to): a tool may add to its result what only a model would read.
_INSIDE_LOOP_CALL: contextvars.ContextVar = contextvars.ContextVar("xiaoyan_inside_loop_tool_call", default=False)


def inside_loop_call() -> bool:
    return bool(_INSIDE_LOOP_CALL.get())


@contextmanager
def tool_scope(emitter: Optional[Emitter], tool: str):
    """Around every tool call the loop makes: marks it as the loop's, and lets the tool
    report its own progress through `emitter` when there is one."""
    mark = _INSIDE_LOOP_CALL.set(True)
    try:
        with _reporting_scope(emitter, tool):
            yield
    finally:
        _INSIDE_LOOP_CALL.reset(mark)


@contextmanager
def _reporting_scope(emitter: Optional[Emitter], tool: str):
    if emitter is None or emitter is NULL_EMITTER or getattr(emitter, "_sink", None) is None:
        yield
        return
    scope = _Scope(emitter, tool)
    token = _TOOL_SCOPE.set(scope)
    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.wait(2.0):
            with scope.lock:
                quiet = time.monotonic() - scope.last_t
                spent = int(time.monotonic() - scope.started)
                if quiet < HEARTBEAT_SECONDS:
                    continue
                scope.last_t = time.monotonic()
                said = scope.last_message or humanize(EXECUTING, tool)
            emitter.emit(EXECUTING, tool=tool, message=f"{said.rstrip('。…')}…（已經 {spent} 秒，還在進行）",
                         data={"elapsed": spent, "heartbeat": True})

    beat = threading.Thread(target=heartbeat, name="tool-progress-heartbeat", daemon=True)
    beat.start()
    try:
        yield
    finally:
        stop.set()
        _TOOL_SCOPE.reset(token)


_LISTENER: contextvars.ContextVar = contextvars.ContextVar("xiaoyan_tool_progress_listener", default=None)


class Stopped(Exception):
    """Raised out of `report` by a listener: the work that is reporting was told to stop.
    The film tools read no stop signal of their own (review, 2026-11-12: a 「stopped」 cut
    rendered to the end and was saved); every long stage reports its progress, so the
    report is where a stop reaches them, as an ordinary failure they already clean up after."""


def listen(callback) -> None:
    """In this thread's context, every report is also handed to `callback(message)` - a
    background job keeps its last one so 「做到哪了」 can be answered after the turn that
    started it is gone (background_jobs)."""
    _LISTENER.set(callback)


def current_scope():
    """The progress scope of the tool call this thread is inside, or None."""
    return _TOOL_SCOPE.get()


def report(message: str, *, fraction: Optional[float] = None) -> None:
    """Called by a long tool: where it is now, in the user's words. Outside a tool scope
    (tests, the plain /api/chat path) only a listener hears it."""
    heard = _LISTENER.get()
    if heard is not None and message:
        try:
            heard(message)
        except Stopped:
            raise
        except Exception:  # noqa: BLE001 - a listener never costs the tool its work
            pass
    scope = _TOOL_SCOPE.get()
    if scope is None or not message:
        return
    now = time.monotonic()
    data = {"elapsed": int(now - scope.started)}
    if fraction is not None:
        data["fraction"] = round(max(0.0, min(1.0, float(fraction))), 3)
    with scope.lock:
        same_stage = _stage(message) == _stage(scope.last_message)
        if message == scope.last_message:
            return
        if same_stage and now - scope.last_t < _MIN_GAP:
            # Held, not dropped: the last count of a stage (「畫面 5/5」) is said before
            # the next stage starts.
            scope.pending = (message, data)
            return
        held, scope.pending = scope.pending, None
        if held and _stage(held[0]) == _stage(message):
            held = None
        scope.last_message, scope.last_t = message, now
    if held:
        scope.emitter.emit(EXECUTING, tool=scope.tool, message=held[0], data=held[1])
    scope.emitter.emit(EXECUTING, tool=scope.tool, message=message, data=data)
