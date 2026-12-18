"""小言桌面對話球 — JARVIS 風格高科技浮球。

視覺:PIL 反鋸齒渲染(發光反應爐核心 + 旋轉 HUD 環)透過 Win32 layered window(per-pixel
alpha)繪製——平滑、無鋸齒、無方框光暈。
互動:拖曳移動、點開對話、系統匣、三種模式(一般/背景淡化/滑鼠穿透)、語音回覆(SAPI)。
架構:thin client → 本機 /api/chat(大腦仍是唯一 mainline,不是第二套 agent)。
"""
from __future__ import annotations

import base64
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from pathlib import Path

from app import RELEASE_VERSION, __version__, hostos
from app.agent import hearing_check_intent, product_version_intent, wake_greeting
from app.orb import (auth, exit_log, layered, panel_shadow, region_capture, render, tray, updater,
                     voice_native, voice_out)
from app.orb.tts_scheduler import ReplyTTSScheduler
from app.audio import output_meter
from app.runtime import diagnostic_bundle, problem_reporting
from app.voice import diagnostics as voice_diagnostics
from app.voice import latency_metrics
from app.voice import transcript_filter

BACKEND = "http://127.0.0.1:8800"
# 官網 = 我們寫的 xiaoyan-web。部署後位於 twfzai.com;尚未部署可用 XIAOYAN_SITE_URL
# 指到本機站(例: http://127.0.0.1:5000)。
OFFICIAL_SITE = auth.SITE
ORB = 168                              # orb size — 小(角落待命)
SIZE_LARGE = 360                       # orb size — 大(置中放大)
SNAP = 56
MARGIN = 10


def _is_quiet_line(text) -> bool:
    """A reply that says 「this was not said to me」 (app/agent/addressed.py)."""
    try:
        from app.agent import addressed

        return addressed.is_quiet_line(str(text or ""))
    except Exception:  # noqa: BLE001
        return False
CREATE_NO_WINDOW = 0x08000000

# Panel palette. Light, at the owner's request: the panel was a dark glassy blue
# and read as heavy next to everything else on the desktop. The ORB itself is
# unchanged - it draws its own blue gradient and never uses these.
P_BG = "#FFFFFF"          # panel background
P_BAR = "#F1F5FB"         # fills: input field, the + button, dialog bars
DIVIDER = "#EEF1F6"       # the one hairline under the panel header
P_LINE = "#E2E7EC"        # hairlines and borders
CYAN = "#1F63C4"          # links and accents, readable on white
INK = "#16202B"           # primary text
SUB = "#6B7885"           # secondary text
YOU = "#1E6FE0"
# The assistant bubble was #F1F4F7 with no edge on a white panel - so close to the
# background that the owner could not tell where a reply began or ended. A touch
# darker, and a hairline edge.
BOT_BUBBLE = "#E9EEF4"    # assistant bubble on a white panel
CHIP_BG = "#EAF2FD"       # link / source chips: light, so blue text reads on them
BOT_INK = "#16202B"

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.environ.get("XIAOYAN_DATA_ROOT") or os.path.join(_ROOT, "runtime")
_STATE_FILE = os.path.join(_DATA, "orb_state.json")
_ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "orb.ico")
_MODEL_DIR = os.path.join(_DATA, "whisper_models")     # 離線 whisper 模型
_CA_CERT = os.path.join(_DATA, "win-ca-bundle.pem")    # Avast 相容憑證(模型首載用)
_UPDATE_DIR = os.path.join(_DATA, "updates")

_APP_USER_MODEL_ID = "Twfzai.Xiaoyan.Orb"

_ALPHA = {"normal": 255, "ambient": 120, "through": 165}
IDLE_PERIOD_S = render.IDLE_PERIOD


# 對話框裡自動辨識網址→可點連結(中文標點/括號不吃進網址)
_URL_RE = re.compile(r'(https?://[^\s，。、；）)】\]」』】　]+)')
_TTS_SCHEDULER = ReplyTTSScheduler(
    lambda text, on_started=None, on_completed=None, on_failed=None: voice_out.speak(
        text, on_started=on_started, on_completed=on_completed, on_failed=on_failed
    ),
    lambda: voice_out.stop(),
)


def _note_for_the_ear(display: str) -> None:
    """Tell the speech recogniser what 小言 just said (its next words often answer it)."""
    try:
        from app.agent import addressed
        from app.orb import cloud_stt

        if addressed.is_quiet_line(display):
            return                      # not something 小言 said: nobody will be answering it
        cloud_stt.note_reply(display)
    except Exception:  # noqa: BLE001 - a hint, never a reason for a reply to fail
        pass


def _log_backend_error(stage: str, exc: BaseException) -> None:
    try:
        from app.logging_setup import get_logger

        code = getattr(exc, "code", "")
        get_logger("app.orb.transport").warning(
            "%s failed: %s%s",
            stage,
            type(exc).__name__,
            f":http_{code}" if code else "",
        )
    except Exception:  # noqa: BLE001
        pass


def _is_backend_transport_error(exc: BaseException) -> bool:
    # HTTPError means the API process answered. Restarting a healthy process hides
    # the actual task bug and creates the intermittent disconnect users observe.
    if isinstance(exc, urllib.error.HTTPError):
        return False
    return isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError, OSError))


def _backend_request_failed_reply(started_at: float, exc: BaseException) -> dict:
    code = getattr(exc, "code", "")
    suffix = f"（HTTP {code}）" if code else ""
    msg = f"小言主程式有收到指令，但處理回覆時發生錯誤{suffix}。我沒有重複執行。"
    return {"display": msg, "speakable": msg, "blocks": [], "status": "failed", "artifacts": [],
            "latency_s": round(time.time() - started_at, 3)}


def _backend_health_detail(timeout: float = 1.0) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(BACKEND + "/healthz", timeout=timeout) as r:
            status = int(getattr(r, "status", 200))
            payload = json.loads(r.read().decode("utf-8"))
        if not 200 <= status < 500 or not bool(payload.get("ok")):
            return False, f"http_{status}"
        backend_version = str(payload.get("release_version") or "").strip()
        if backend_version and backend_version != RELEASE_VERSION:
            # The API is reachable and healthy. During an in-place update the new
            # orb can start a few seconds before the supervisor has recycled the
            # old API child. Treating that short version overlap as "offline"
            # made every chat enter the connection-recovery path even though the
            # existing API could still serve it. The status poll schedules one
            # background recycle; foreground requests remain available.
            return True, f"version_mismatch:{backend_version}->{RELEASE_VERSION}"
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__


def _backend_health(timeout: float = 1.0) -> bool:
    return _backend_health_detail(timeout=timeout)[0]


def _supervisor_python() -> str:
    exe = sys.executable
    if os.name == "nt" and exe.lower().endswith("pythonw.exe"):
        console = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(console):
            return console
    return exe


def _start_supervisor_if_needed() -> bool:
    try:
        from app.runtime import service_manager

        if service_manager.is_running():
            return False
    except Exception:  # noqa: BLE001
        pass
    try:
        kwargs = {
            "cwd": _ROOT,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        subprocess.Popen([_supervisor_python(), "-X", "utf8", "-m", "app.runtime.supervisor"],
                         **kwargs)
        return True
    except Exception:  # noqa: BLE001
        return False


def _ensure_backend_ready(*, max_wait_s: float = 18.0, on_progress=None) -> bool:
    """Wait for the supervisor-owned API without competing with its watchdog.

    The orb may start a missing supervisor, but it must never recycle a live
    supervisor's child merely because this foreground request timed out.  On a
    slower laptop that used to race the supervisor watchdog and kill an in-flight
    task, which then looked like repeated disconnects and duplicate execution.
    """
    healthy, _ = _backend_health_detail(timeout=0.8)
    if healthy:
        return True
    try:
        if on_progress:
            on_progress("小言主程式重新連線中…")
    except Exception:  # noqa: BLE001
        pass
    started = _start_supervisor_if_needed()
    deadline = time.time() + max(0.5, float(max_wait_s))
    delay = 0.35
    while time.time() < deadline:
        if _backend_health(timeout=1.2):
            return True
        time.sleep(delay)
        delay = min(1.0, delay + 0.15)
    return False


def _backend_unavailable_reply(started_at: float) -> dict:
    msg = "小言主程式目前無法連線。我已嘗試重新啟動，請稍後再按一次送出。"
    return {"display": msg, "speakable": msg, "blocks": [], "status": "failed", "artifacts": [],
            "latency_s": round(time.time() - started_at, 3)}


def _post_chat(message: str, conv_id: str, *, client_mode: str = "fast",
               _recovered: bool = False, on_progress=None,
               request_id: str = "", heard: str = "") -> dict:
    """回傳 {display, speakable}:display=面板顯示的完整文字、speakable=唸出來的簡短版(1-3句)。"""
    t0 = time.time()
    request_id = request_id or uuid.uuid4().hex
    body = json.dumps({
        "message": message,
        "conversation_id": conv_id,
        "client_mode": client_mode,
        "request_id": request_id,
        **({"heard": heard} if heard else {}),
    }).encode()
    req = urllib.request.Request(BACKEND + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=420) as r:
            d = json.loads(r.read().decode("utf-8"))
        display = d.get("display_text") or d.get("reply") or d.get("friendly_message") \
            or "（沒有回覆內容）"
        _note_for_the_ear(display)
        return {"display": display, "speakable": d.get("speakable_text") or display,
                "blocks": d.get("content_blocks") or [], "status": d.get("status_message") or "",
                "artifacts": d.get("artifacts") or [],
                # Local control actions (microphone, standby, product update) travel in
                # meta. The SSE path already forwards it; the plain path must too, or a
                # stream fallback would answer 「已關閉」 while the listener stays on.
                "meta": d.get("meta") or {},
                "request_id": request_id,
                "reply_id": str(d.get("reply_id") or request_id),
                "latency_s": round(time.time() - t0, 3)}
    except Exception as exc:  # noqa: BLE001 — honest, never fake a reply
        _log_backend_error("plain_chat", exc)
        if not _is_backend_transport_error(exc):
            return _backend_request_failed_reply(t0, exc)
        if not _recovered and _ensure_backend_ready(on_progress=on_progress):
            return _post_chat(message, conv_id, client_mode=client_mode,
                              _recovered=True, on_progress=on_progress,
                              request_id=request_id, heard=heard)
        return _backend_unavailable_reply(t0)


def _post_chat_stream(message: str, conv_id: str, *, request_id: str = "", **kw) -> dict:
    """Send a request to the server and wait for its answer. Its id is written down BEFORE
    it leaves (request_journal), so a ball that crashes, is closed or loses the line while
    the server works can ask for that result later - the request itself is never sent again.
    The row goes when the answer was shown (note_request_handled)."""
    request_id = request_id or uuid.uuid4().hex
    try:
        note_request_sent(request_id, conv_id)
    except Exception:  # noqa: BLE001 - the request still goes; only its recovery is weaker
        pass
    reply = _post_chat_stream_once(message, conv_id, request_id=request_id, **kw)
    if isinstance(reply, dict):
        reply.setdefault("request_id", request_id)
    return reply


def _post_chat_stream_once(message: str, conv_id: str, *, client_mode: str = "fast",
                           on_progress=None, on_stream_text=None, on_speak_preview=None,
                           _recovered: bool = False, request_id: str = "",
                           heard: str = "") -> dict:
    """Streaming version of _post_chat for the desktop orb.

    The backend already exposes the single official chat path as SSE. The orb uses
    it so the user sees progress while the same router/loop is working. If SSE is
    unavailable, fall back to the plain endpoint instead of creating a second path.
    """
    t0 = time.time()
    perf0 = time.perf_counter()
    first_token_ms = None
    first_sentence_ms = None
    spoken_preview = ""
    accepted_seen = False
    request_id = request_id or uuid.uuid4().hex
    body = json.dumps({
        "message": message,
        "conversation_id": conv_id,
        "client_mode": client_mode,
        "request_id": request_id,
        **({"heard": heard} if heard else {}),
    }).encode()
    req = urllib.request.Request(BACKEND + "/api/chat/stream", data=body,
                                 headers={"Content-Type": "application/json"})

    def progress(text: str) -> None:
        if not on_progress:
            return
        msg = (text or "").strip()
        if not msg:
            return
        try:
            on_progress(msg)
        except Exception:  # noqa: BLE001
            pass

    def normalize_result(result: dict) -> dict:
        display = result.get("display_text") or result.get("reply") or result.get("friendly_message") \
            or "（沒有回覆內容）"
        _note_for_the_ear(display)
        reply_id = str(result.get("reply_id") or request_id)
        return {"display": display, "speakable": result.get("speakable_text") or display,
                "blocks": result.get("content_blocks") or [], "status": result.get("status_message") or "",
                "artifacts": result.get("artifacts") or [],
                "meta": result.get("meta") or {},
                "spoken_preview": spoken_preview,
                # What is left to say after the early sentence, worked out by the server
                # against the spoken reply (None when nothing was said early).
                "voice_continuation": result.get("voice_continuation"),
                "first_token_ms": first_token_ms,
                "first_sentence_ms": first_sentence_ms,
                "request_id": request_id,
                "reply_id": reply_id,
                "latency_s": round(time.time() - t0, 3)}

    def recover_accepted_result() -> dict | None:
        progress("回應連線中斷，正在取得原任務結果…")
        deadline = time.time() + 20.0
        while time.time() < deadline:
            query = urllib.parse.urlencode({
                "request_id": request_id,
                "conversation_id": conv_id,
            })
            poll = urllib.request.Request(BACKEND + "/api/chat/result?" + query)
            try:
                with urllib.request.urlopen(poll, timeout=3.0) as response:
                    state = json.loads(response.read().decode("utf-8"))
                if state.get("status") == "completed" and isinstance(state.get("result"), dict):
                    return normalize_result(state["result"])
                if state.get("status") in ("not_found", "interrupted"):
                    break
            except Exception as exc:  # noqa: BLE001
                _log_backend_error("chat_result_poll", exc)
            time.sleep(0.4)
        return None

    try:
        data_lines: list[str] = []
        with urllib.request.urlopen(req, timeout=180) as r:
            for raw in r:
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if line.startswith("data:"):
                    data_lines.append(line[5:].strip())
                    continue
                if line:
                    continue
                if not data_lines:
                    continue
                payload = "\n".join(data_lines)
                data_lines = []
                try:
                    event = json.loads(payload)
                except Exception:  # noqa: BLE001
                    continue
                event_type = str(event.get("event") or "")
                if event_type == "accepted":
                    if not accepted_seen:
                        try:
                            note_request_accepted(request_id)
                        except Exception:  # noqa: BLE001
                            pass
                    accepted_seen = True
                if event_type == "result":
                    result = event.get("result") or {}
                    if isinstance(result, dict):
                        return normalize_result(result)
                elif event_type == "streaming":
                    text = str((event.get("data") or {}).get("text") or "")
                    if text:
                        if first_token_ms is None:
                            first_token_ms = round((time.perf_counter() - perf0) * 1000, 1)
                        try:
                            if on_stream_text:
                                on_stream_text(text)
                        except Exception:  # noqa: BLE001
                            pass
                elif event_type == "speaking_preview":
                    data = event.get("data") or {}
                    preview = str(data.get("spoken") or data.get("text") or "").strip()
                    if preview and preview != spoken_preview and on_speak_preview is not None:
                        spoken_preview = preview
                        if first_sentence_ms is None:
                            first_sentence_ms = round((time.perf_counter() - perf0) * 1000, 1)
                        try:
                            if on_speak_preview:
                                on_speak_preview(preview)
                        except Exception:  # noqa: BLE001
                            pass
                else:
                    progress(str(event.get("message") or ""))
        progress("正在整理回覆…")
        if accepted_seen:
            recovered = recover_accepted_result()
            if recovered is not None:
                return recovered
            # Accepted by the server, the reply lost on the way: it is asked for again until
            # it comes (Orb._fetch_lost_replies), never done again.
            remember_lost_reply(request_id, conv_id)
            return {
                "display": "任務已送出，但回應連線中斷了。系統不會重複執行；結果一出來我會自動補給你。",
                "speakable": "回應連線中斷了，結果出來我會自動補給你。",
                "blocks": [], "status": "failed", "artifacts": [],
                "latency_s": round(time.time() - t0, 3),
                "awaiting_recovery": True,      # not the answer: its row stays for the poller
            }
        return _post_chat(
            message, conv_id, client_mode=client_mode, on_progress=on_progress,
            request_id=request_id, heard=heard,
        )
    except Exception as exc:  # noqa: BLE001
        _log_backend_error("stream_chat", exc)
        if accepted_seen:
            recovered = recover_accepted_result()
            if recovered is not None:
                return recovered
            # Accepted by the server, the reply lost on the way: it is asked for again until
            # it comes (Orb._fetch_lost_replies), never done again.
            remember_lost_reply(request_id, conv_id)
            return {
                "display": "任務已送出，但回應連線中斷了。系統不會重複執行；結果一出來我會自動補給你。",
                "speakable": "回應連線中斷了，結果出來我會自動補給你。",
                "blocks": [], "status": "failed", "artifacts": [],
                "latency_s": round(time.time() - t0, 3),
                "awaiting_recovery": True,      # not the answer: its row stays for the poller
            }
        if not _is_backend_transport_error(exc):
            return _backend_request_failed_reply(t0, exc)
        if not _recovered and _ensure_backend_ready(on_progress=on_progress):
            return _post_chat_stream_once(message, conv_id, client_mode=client_mode,
                                          on_progress=on_progress, on_stream_text=on_stream_text,
                                          on_speak_preview=on_speak_preview, _recovered=True,
                                          request_id=request_id, heard=heard)
        return _post_chat(message, conv_id, client_mode=client_mode, _recovered=True,
                          on_progress=on_progress, request_id=request_id, heard=heard)


def _post_interrupt(conv_id: str, text: str, modality: str = "text", heard: str = "") -> dict:
    """把『任務進行中的插話』送到高優先中斷通道(獨立連線,不排在 /api/chat 後面)。
    後端 interrupt_controller 立即處理:停/取消/先不要發 → 翻 cancel token;
    更正/重定向 → needs_followup_turn。回 {ok, handled, type, needs_followup_turn, reply}。
    `heard`: how the sentence was heard (among other people's talk, no name); the server
    then reads whom it was for before it lets it stop or replace the running task.
    """
    body = json.dumps({"text": text, "modality": modality,
                       **({"heard": heard} if heard else {})}).encode()
    url = BACKEND + "/api/tasks/" + urllib.parse.quote(conv_id) + "/interrupt"
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode("utf-8"))
        d.setdefault("ok", True)
        return d
    except Exception as e:  # noqa: BLE001 — 誠實回失敗,不假裝已停
        return {"ok": False, "error": type(e).__name__}


def _record_exchange(conv_id: str, *turns) -> None:
    """Store an exchange the orb answered locally (background, best effort)."""
    messages = [{"role": role, "content": text} for role, text in turns if text]
    if not messages:
        return

    def work():
        try:
            body = json.dumps({"conversation_id": conv_id or "orb", "messages": messages}).encode("utf-8")
            req = urllib.request.Request(BACKEND + "/api/chat/record", data=body,
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5).close()
        except Exception:  # noqa: BLE001 - history is a convenience, never a failure
            pass

    threading.Thread(target=work, daemon=True).start()


def _get_history(conv_id: str, limit: int = 30) -> list | None:
    """向本機大腦讀之前的對話紀錄(重啟後把畫面補回來=記憶感)。
    None = 連不到(還在啟動中),[] = 真的沒有對話 —— 兩者要分開:
    重啟時球比大腦先起來,連不到被當成「沒有對話」,畫面就一直是空的(2026-10-15)。"""
    try:
        url = (BACKEND + "/api/chat/history?conversation_id="
               + urllib.parse.quote(conv_id or "orb") + "&limit=" + str(int(limit)))
        with urllib.request.urlopen(url, timeout=8) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d.get("messages") or []
    except Exception:  # noqa: BLE001
        return None


def _foreground_window() -> int:
    try:
        import ctypes

        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:  # noqa: BLE001 - not Windows
        return 0


def _give_foreground_back(hwnd: int) -> None:
    try:
        import ctypes

        ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    except Exception:  # noqa: BLE001
        pass


# Notices that call for the owner now (a reminder, a failed routine, a watched page that
# changed): shown from the tray when the panel is closed.
# ...and work that went on behind the conversation and is now done (task_done): the
# owner was told 「好了通知你」.
_CALLS_THE_OWNER = ("reminder", "alert", "watch", "task_done")


def _recent_notice(notice: dict, within_s: float = 600.0) -> bool:
    from datetime import datetime, timezone

    try:
        at = datetime.fromisoformat(str(notice.get("created_at") or ""))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - at).total_seconds() <= within_s


def _get_unread_notifications(limit: int = 20) -> list:
    """Fetch background notices so proactive voice-only work is also visible."""
    try:
        url = BACKEND + "/api/notifications?status=unread&offer=1&limit=" + str(int(limit))
        with urllib.request.urlopen(url, timeout=8) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d.get("notifications") or []
    except Exception:  # noqa: BLE001
        return []


# Notices that matter whatever their age: a task's result or an alert is shown at start even
# when it is old (a film finished while the orb was closed must still be told).
_ALWAYS_DELIVERED = frozenset({"task_done", "alert"})


def _read_notification(notification_id: int) -> bool:
    """The owner opened it - sent only for the owner's own action (see Orb._mark_notices_read)."""
    try:
        req = urllib.request.Request(
            BACKEND + "/api/notifications/" + str(int(notification_id)) + "/read",
            data=b"{}", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
        return bool(d.get("ok"))
    except Exception:  # noqa: BLE001
        return False


# -- requests whose answer is not shown yet (2026-12-07) ------------------------------------
# A request the server accepted keeps running when the connection drops, and its result is
# kept by request id (/api/chat/result, 24 h). Every request is written down BEFORE it leaves
# the ball (app/orb/request_journal.py): a line that drops, a ball that crashes or is closed
# mid-request - each leaves the id on disk, and the result is asked for again until it comes.
# The request is never sent again: only its result is asked for.
_LOST_FILE = os.path.join(_DATA, "pending_requests.json")
_OLD_LOST_FILE = os.path.join(_DATA, "lost_replies.json")     # the first version's list
LOST_KEEP_S = 24 * 3600            # the server keeps a result for 24 h
_LOST_LOCK = threading.Lock()


def _journal():
    from app.orb import request_journal

    return request_journal.Journal(_LOST_FILE)


def _take_over_old_list() -> None:
    """Rows the first version (lost_replies.json) kept are asked for like any other."""
    try:
        if not os.path.exists(_OLD_LOST_FILE):
            return
        with open(_OLD_LOST_FILE, "r", encoding="utf-8") as f:
            old = json.load(f)
        j = _journal()
        for row in old if isinstance(old, list) else []:
            rid = str((row or {}).get("request_id") or "")
            if rid:
                j.begin(rid, str(row.get("conversation_id") or ""), now=float(row.get("since") or time.time()))
                j.mark(rid, "lost")
        os.replace(_OLD_LOST_FILE, _OLD_LOST_FILE + ".taken")
    except Exception:  # noqa: BLE001 - asked for again at the next start
        pass


def _lost_load() -> list:
    return _journal().rows()


def note_request_sent(request_id: str, conv_id: str) -> None:
    """Before a request leaves the ball: keep its id on disk."""
    _journal().begin(request_id, conv_id)


def note_request_accepted(request_id: str) -> None:
    _journal().mark(request_id, "accepted")


def note_request_handled(reply) -> None:
    """The answer was shown (or the turn deliberately dropped it): forget the row. A reply
    that only says the line dropped is not the answer - its row stays for the poller."""
    if not isinstance(reply, dict) or reply.get("awaiting_recovery"):
        return
    rid = str(reply.get("request_id") or "")
    if rid:
        _journal().finish(rid)


def _release_request(reply) -> None:
    if isinstance(reply, dict) and reply.get("request_id"):
        from app.orb import request_journal

        request_journal.release(str(reply["request_id"]))


def remember_lost_reply(request_id: str, conv_id: str) -> None:
    if not request_id:
        return
    j = _journal()
    j.begin(request_id, conv_id)
    j.mark(request_id, "lost")


def _result_text(result: dict) -> str:
    return str(result.get("display_text") or result.get("reply") or result.get("friendly_message") or "").strip()


def _sent_at(row: dict) -> str:
    try:
        return time.strftime("%H:%M", time.localtime(float(row.get("since") or 0)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def fetch_lost_replies(*, now: float | None = None, ask=None) -> list[dict]:
    """Ask the server for the result of every request whose answer was never shown and that
    no thread of this ball is still waiting on. Returns what is to be shown now
    ({request_id, conversation_id, text, artifacts} or {..., lost: True, text}); a request
    still running stays; nothing is ever sent again. The caller shows each and then calls
    finish_lost_replies with their ids. `ask(request_id, conv_id)` -> the /api/chat/result
    answer (tests stand it in)."""
    now = time.time() if now is None else now
    ask = ask or _ask_chat_result
    with _LOST_LOCK:
        _take_over_old_list()
        rows = _journal().waiting()
    ready = []
    for row in rows:
        rid, conv = str(row.get("request_id") or ""), str(row.get("conversation_id") or "")
        at = _sent_at(row)
        try:
            state = ask(rid, conv) or {}
        except Exception:  # noqa: BLE001 - not reachable now: asked again later
            continue
        status = state.get("status")
        if status == "completed" and isinstance(state.get("result"), dict):
            ready.append({"request_id": rid, "conversation_id": conv,
                          "text": _result_text(state["result"]) or "（沒有回覆內容）",
                          "artifacts": state["result"].get("artifacts") or []})
        elif status == "interrupted":
            ready.append({"request_id": rid, "conversation_id": conv, "lost": True,
                          "text": f"你{at}交代的那個工作，在小言主程式重新啟動時中斷了，沒有做完。"
                                  "我沒有重新執行；要的話跟我說一聲再做一次。"})
        elif status == "not_found" and row.get("state") == "sending":
            ready.append({"request_id": rid, "conversation_id": conv, "lost": True,
                          "text": f"你{at}交代的那個工作，在送出時小言關掉了，主程式沒有收到。"
                                  "我沒有重新送出；要的話再跟我說一次。"})
        elif status == "not_found" or now - float(row.get("since") or now) > LOST_KEEP_S:
            ready.append({"request_id": rid, "conversation_id": conv, "lost": True,
                          "text": "剛剛有一個工作的結果沒有傳回來，伺服器那邊也找不到了（可能已經過期）。"
                                  "我沒有重新執行；要的話跟我說一聲，我再做一次。"})
    from app.orb import request_journal

    request_journal.hold(r["request_id"] for r in ready)     # one poll shows it, not the next too
    return ready


def finish_lost_replies(request_ids) -> None:
    """The recovered answers were shown: forget their rows (only after they were shown)."""
    _journal().forget(request_ids)


def _ask_chat_result(request_id: str, conv_id: str) -> dict:
    query = urllib.parse.urlencode({"request_id": request_id, "conversation_id": conv_id})
    with urllib.request.urlopen(BACKEND + "/api/chat/result?" + query, timeout=5.0) as response:
        return json.loads(response.read().decode("utf-8"))


def _ack_in_background(orb, nid) -> None:
    """Tell the server this notice was received, off the Tk thread; a receipt that does not
    get through is sent again with the next poll (the notice itself is not shown twice)."""
    def work():
        if _ack_notification(nid):
            return
        try:
            orb.after(0, lambda: orb._unacked_notifications.add(nid))
        except Exception:  # noqa: BLE001 - no Tk to hand it to: the next start offers it again
            pass
    threading.Thread(target=work, daemon=True).start()


def _ack_notification(notification_id: int) -> bool:
    try:
        req = urllib.request.Request(
            BACKEND + "/api/notifications/" + str(int(notification_id)) + "/ack",
            data=b"{}", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
        return bool(d.get("ok"))
    except Exception:  # noqa: BLE001
        return False


def _upload_file(path: str, conv_id: str) -> dict:
    """multipart/form-data 上傳到本機 /api/uploads(純 urllib,不依賴 requests)。"""
    import mimetypes
    import uuid as _uuid
    with open(path, "rb") as f:
        data = f.read()
    fname = os.path.basename(path)
    ctype = mimetypes.guess_type(fname)[0] or "application/octet-stream"
    boundary = "----orb" + _uuid.uuid4().hex
    parts = [
        ("--" + boundary).encode(),
        ('Content-Disposition: form-data; name="file"; filename="%s"' % fname).encode("utf-8"),
        ("Content-Type: " + ctype).encode(), b"", data,
        ("--" + boundary).encode(),
        b'Content-Disposition: form-data; name="conversation_id"', b"", conv_id.encode(),
        ("--" + boundary + "--").encode(), b"",
    ]
    body = b"\r\n".join(parts)
    req = urllib.request.Request(
        BACKEND + "/api/uploads", data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def _post_voice_reply(enabled: bool) -> None:
    """The orb's voice switch, told to the server: routine reports and alerts are
    spoken BY THE SERVER, and with the orb's voice off they still played."""
    def send() -> None:
        try:
            body = json.dumps({"voice_reply": bool(enabled)}).encode()
            req = urllib.request.Request(BACKEND + "/api/voice/runtime/configure", data=body,
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=3.0).read()
        except Exception:  # noqa: BLE001 - told again at the next toggle / start
            pass

    threading.Thread(target=send, daemon=True).start()


def _post_voice_activity(kind: str, active: bool) -> None:
    """Tell the server the orb started or stopped recording or speaking (fire and
    forget: the voice state is a courtesy, never a reason to wait)."""
    def send() -> None:
        try:
            body = json.dumps({"kind": kind, "active": bool(active), "source": "orb"}).encode()
            req = urllib.request.Request(BACKEND + "/api/voice/runtime/activity", data=body,
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=2.0).read()
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=send, daemon=True).start()


def _server_said_it(text: str) -> bool:
    """Whether the server itself just said `text` (a routine report heard through the
    microphone); asked only with a short timeout."""
    try:
        body = json.dumps({"text": text}).encode()
        req = urllib.request.Request(BACKEND + "/api/voice/runtime/echo", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=0.4) as r:
            return bool(json.loads(r.read().decode("utf-8")).get("echo"))
    except Exception:  # noqa: BLE001
        return False


def _connect_voice_to_server() -> None:
    """Once, when the orb starts: its speaker reports to the server, and its echo
    check also asks the server what IT just said."""
    if getattr(_connect_voice_to_server, "done", False):
        return
    _connect_voice_to_server.done = True
    voice_out.add_activity_listener(lambda speaking: _post_voice_activity("speaking", speaking))
    voice_out.set_remote_echo_check(_server_said_it)


def _speak_with_latency(text: str, *, started_at: float | None = None,
                        capture_mode: str = "", request_id: str = "",
                        reply_id: str = "", after_current: bool = False) -> None:
    if not (text or "").strip():
        return
    baseline = started_at if started_at is not None else time.perf_counter()
    request_meta = {"request_id": request_id} if request_id else {}
    started = {"done": False}
    lock = threading.Lock()

    def on_started() -> None:
        with lock:
            started["done"] = True
        latency_metrics.record_response(
            response_to_tts_ms=max(0.0, time.perf_counter() - baseline) * 1000,
            capture_mode=capture_mode,
            **request_meta,
        )

    # Local replies do not cross the API and therefore have no server id. Give
    # them one stable id for this generation instead of bypassing scheduler
    # idempotency with an empty key.
    logical_reply_id = str(reply_id or request_id or uuid.uuid4().hex)
    queued = _TTS_SCHEDULER.speak_once(
        logical_reply_id,
        text,
        on_started=on_started,
        after_current=after_current,
    )
    if queued is None:
        latency_metrics.record_response(
            success=False,
            capture_mode=capture_mode,
            reason="duplicate_reply_id",
            **request_meta,
        )
        return
    if not queued:
        reason = "tts_not_queued"
        try:
            if not voice_out.is_enabled():
                reason = "voice_output_disabled"
        except Exception:  # noqa: BLE001
            pass
        latency_metrics.record_response(
            success=False,
            capture_mode=capture_mode,
            reason=reason,
            **request_meta,
        )
        return

    try:
        stops = int(voice_out.stops_so_far())
    except Exception:  # noqa: BLE001
        stops = None

    def mark_timeout() -> None:
        with lock:
            if started["done"]:
                return
        try:
            # Stopped before it began - the owner talked over it, or a newer turn took
            # its place. Fourteen of these were written down as speech that failed to
            # start (installed records, 2026-11-10), each beside a barge-in.
            if stops is not None and int(voice_out.stops_so_far()) != stops:
                return
        except Exception:  # noqa: BLE001
            pass
        latency_metrics.record_response(
            success=False,
            capture_mode=capture_mode,
            reason="tts_start_timeout",
            **request_meta,
        )

    timer = threading.Timer(8.0, mark_timeout)
    timer.daemon = True
    timer.start()


def _spoken_reply_text(reply: dict) -> str:
    """Return the text the desktop orb should read aloud.

    For a JARVIS-style desktop assistant, default to the backend's short
    speakable_text so replies start faster and don't read screen-only detail.
    Set XIAOYAN_TTS_READ_FULL=1 for long read-aloud testing.
    """
    if not isinstance(reply, dict):
        return ""
    if os.environ.get("XIAOYAN_TTS_READ_FULL", "").lower() in {"1", "true", "yes", "on"}:
        text = reply.get("display") or reply.get("speakable") or ""
    else:
        text = reply.get("speakable") or reply.get("display") or ""
    # 「念給我聽」: the owner asked to HEAR all of it - a long regulation was cut at 360
    # characters with 「完整內容我放在畫面上」 (the server already bounds it, read_it_aloud).
    whole = bool((reply.get("meta") or {}).get("read_whole"))
    return _speech_safe_text(str(text), max_len=0 if whole else None)


def _speak_early(text: str, turn_key: str, *, capture_mode: str) -> None:
    """The first sentence of a reply, said while the rest is still being written.
    Queued behind anything already playing (the 「收到」 acknowledgement)."""
    text = _speech_safe_text(text)
    if text:
        _speak_with_latency(text, capture_mode=capture_mode,
                            reply_id=f"{turn_key}:early:{uuid.uuid4().hex[:6]}",
                            after_current=True)


def _remaining_spoken_text(reply: dict) -> str:
    """Do not repeat a first sentence already spoken from the safe SSE preview."""
    if isinstance(reply, dict) and reply.get("spoken_preview") \
            and isinstance(reply.get("voice_continuation"), str) \
            and not os.environ.get("XIAOYAN_TTS_READ_FULL", "").lower() in {"1", "true", "yes", "on"}:
        # The server worked this out against the spoken reply, ignoring punctuation;
        # "" means the early sentence was all there was to say.
        whole = bool((reply.get("meta") or {}).get("read_whole"))
        return _speech_safe_text(reply["voice_continuation"], max_len=0 if whole else None)
    spoken = _spoken_reply_text(reply)
    preview = _speech_safe_text(str((reply or {}).get("spoken_preview") or ""))
    if preview and spoken.startswith(preview):
        return spoken[len(preview):].lstrip(" ，,。.!！?？:：;；")
    return spoken


def _speech_safe_text(text: str, *, max_len: int | None = None) -> str:
    """Remove screen-only details that should not be read aloud. `max_len` 0: no cut."""
    raw = (text or "").strip()
    if not raw:
        return ""
    had_url = bool(_URL_RE.search(raw))
    cleaned = _URL_RE.sub(" ", raw)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_len is None:
        max_len = int(os.environ.get("XIAOYAN_TTS_MAX_REPLY_CHARS", "360"))
    if max_len > 0 and len(cleaned) > max_len:
        cut = cleaned[:max_len].rstrip("，,。.!！?？；;、 ")
        cleaned = cut + "。完整內容我放在畫面上。"
    if had_url and "連結" not in cleaned:
        cleaned = (cleaned + " 我把連結放在畫面上。").strip()
    return cleaned


def _post_skill_zip(url: str, path: str, *, owner_confirmed: bool = True,
                    timeout: int = 60) -> dict:
    """POST a .zip to the local install endpoint as multipart/form-data.

    Hand-built rather than pulled from requests: the orb is a thin client that ships
    with stdlib only, and this is one field plus one file.
    """
    boundary = "----xiaoyanskill" + uuid.uuid4().hex
    with open(path, "rb") as handle:
        blob = handle.read()
    sep = ("--" + boundary).encode("utf-8")
    crlf = bytes((13, 10))
    parts = [
        sep, crlf,
        b'Content-Disposition: form-data; name="owner_confirmed"', crlf, crlf,
        (b"true" if owner_confirmed else b"false"), crlf,
        sep, crlf,
        ('Content-Disposition: form-data; name="file"; filename="'
         + os.path.basename(path).replace('"', "") + '"').encode("utf-8"), crlf,
        b"Content-Type: application/zip", crlf, crlf,
        blob, crlf,
        sep + b"--", crlf,
    ]
    body = b"".join(parts)
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary,
                 "Content-Length": str(len(body))})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _skill_market_error_text(reason: str = "") -> str:
    """Return a user-facing marketplace error without exposing sensitive detail."""
    r = re.sub(r"\s+", " ", str(reason or "")).strip()
    r = re.sub(r"Bearer\s+\S+", "Bearer <redacted>", r, flags=re.I)
    r = re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "<email>", r)
    r = re.sub(r"[A-Za-z]:\\[^\s\"']+", "<path>", r)
    if len(r) > 120:
        r = r[:120].rstrip() + "..."
    if not r:
        return "技能市集暫時無法連線，請稍後再試。"
    if "market_rejected:404" in r:
        return "找不到這個技能，可能已被移除。"
    if "market_rejected:503" in r:
        return "技能市集暫時維護中，請稍後再試。"
    if "market_unreachable" in r:
        return "技能市集連線失敗，請檢查網路或稍後再試。"
    return "技能市集操作失敗：" + r


def _strip_local_wake_name(text: str, assistant_name: str) -> str:
    from app.voice import wake_names

    body = wake_names.strip_called_name(text, [assistant_name or "小言"])
    return body.strip("，、。！!?？~～ 　")



def _command_summary(text: str, max_len: int = 22, assistant_name: str = "") -> str:
    """Make a short spoken summary of the user's command.

    This is intentionally generic: it preserves the user's own assistant name and
    title settings by never hardcoding Friday/BOSS, and it avoids reading a long
    command back word-for-word.
    """
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return ""
    prefix_words = ["幫我", "請你", "麻煩你", "可以幫我"]
    for nm in wake_greeting._variants([assistant_name or ""]):
        if nm:
            prefix_words.append(nm)
    pattern = r"^(?:" + "|".join(re.escape(w) for w in prefix_words if w) + r")[，,、\s]*"
    t = re.sub(pattern, "", t, flags=re.IGNORECASE).strip()
    if len(t) <= max_len:
        return t
    return t[:max_len].rstrip("，,、。.!！?？ ") + "…"


def _clean_ack_command(text: str) -> str:
    t = transcript_filter.normalize_domain_terms(text or "")
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(幫我|請你|麻煩你|可以幫我|請幫我|我要你|你幫我)[，,、\s]*", "",
               t, flags=re.IGNORECASE).strip()
    return t


def _with_user_title(user_title: str, sentence: str) -> str:
    title = (user_title or "").strip()
    return f"{title}，{sentence}" if title else sentence


def _voice_task_kind(text: str) -> str:
    """Classify a voice command for short JARVIS-style status lines.

    This is not a planner; it only selects acknowledgement/progress phrasing.
    Real task routing remains in the router/skills layer.
    """
    raw = transcript_filter.normalize_domain_terms(text or "")
    t = raw.lower()
    compact = re.sub(r"[\s，,。.!！?？~～、]+", "", raw).lower()
    if not compact:
        return "general"
    if any(w in t for w in ("停", "取消", "先不要", "不要發", "待機", "休息")):
        return "stop"
    if _media_ack_target(raw):
        return "media"
    if any(w in compact for w in ("音樂", "歌曲", "播放", "聽歌")):
        return "media"
    if any(w in compact for w in ("pdf", "docx", "xlsx", "檔案", "下載", "整理成", "匯出", "報告")):
        return "file"
    if any(w in compact for w in ("天氣", "氣溫", "下雨", "颱風")):
        return "weather"
    if re.fullmatch(r"(現在)?(幾點|幾點了|時間|現在時間|日期|幾月幾號|星期幾|禮拜幾)", compact):
        return "time"
    if any(w in compact for w in ("截圖", "螢幕截圖", "擷取畫面", "screenshot")):
        return "screenshot"
    if any(w in compact for w in ("搜尋", "google", "查", "找", "看一下", "幫我看", "分析", "實價登錄")):
        return "research"
    if any(w in compact for w in ("開啟", "打開", "開", "關閉", "發文", "回覆", "送出", "複製", "貼上", "line")):
        return "operate"
    return "general"


# 播 inside a word (直播 / 轉播 / 重播 / 廣播 / 主播) is not the verb: 「打開youtube 我想看新聞
# 直播」 was acknowledged 「我現在幫您播放音樂」 (owner's other computer, 2026-10-25).
_PLAY_VERB_RE = re.compile(r"播放|(?<![直轉重廣主聯首])播|聽歌|聽|看")


def _media_ack_target(text: str) -> str:
    t = _clean_ack_command(text)
    if "youtube" not in t.lower() and "YouTube" not in t:
        return ""
    if not (_PLAY_VERB_RE.search(t) or any(w in t for w in ("音樂", "歌曲", "歌"))):
        return ""
    parts = _PLAY_VERB_RE.split(t, maxsplit=1)
    query = parts[-1] if len(parts) > 1 else ""
    query = re.sub(r"(?i)youtube", " ", query)
    query = re.sub(r"^(音樂|歌曲|歌)[，,、\s]*", "", query.strip())
    query = query.strip("，,、。.!！?？ ")
    if not query:
        query = "音樂"
    return query


def _open_ack_target(text: str) -> str:
    t = _clean_ack_command(text)
    if any(w in t for w in ("播放", "播", "聽歌")):
        return ""
    m = re.search(r"(?:開啟|打開|開|前往|上)(.+)", t, flags=re.IGNORECASE)
    if not m:
        return ""
    target = m.group(1).strip("，,、。.!！?？ ")
    target = re.sub(r"^(網站|網頁|瀏覽器)\s*", "", target)
    target = target.strip()
    known = {
        "youtube": "YouTube",
        "YouTube": "YouTube",
        "line": "LINE",
        "LINE": "LINE",
        "chrome": "Chrome",
        "Chrome": "Chrome",
        "gmail": "Gmail",
        "Gmail": "Gmail",
        "facebook": "Facebook",
        "Facebook": "Facebook",
    }
    return known.get(target, target[:28])


def _voice_ack_text(text: str, user_title: str = "", assistant_name: str = "") -> str:
    """Immediate acknowledgement for commands that start real work.

    Social conversation and direct questions must not get a synthetic "收到"
    followed by the actual answer. That sounds like two assistants replying.
    Real computer/research/document tasks keep a short receipt to remove dead air.
    """
    raw = (text or "").strip()
    t = raw.lower()
    if not t:
        return ""
    media = _media_ack_target(raw)
    if media:
        return _with_user_title(user_title, f"好的，我現在幫您播放{media}。")
    target = _open_ack_target(raw)
    if target:
        return _with_user_title(user_title, f"好的，我現在幫您打開{target}。")
    from app.agent import standby_intent
    if standby_intent.is_standby(raw):
        return ""          # the standby reply itself answers; no 「先停止目前動作」 before it
    kind = _voice_task_kind(raw)
    if kind == "stop":
        return _with_user_title(user_title, "收到，我先停止目前動作。")
    if kind == "file":
        return _with_user_title(user_title, "收到，我現在整理檔案，完成後放在對話裡。")
    if kind == "weather":
        return _with_user_title(user_title, "收到，我現在查天氣，結果會放在畫面上。")
    if kind == "time":
        return _with_user_title(user_title, "收到，我看一下。")
    if kind == "screenshot":
        return _with_user_title(user_title, "收到，我現在幫您截圖。")
    if kind == "research":
        return _with_user_title(user_title, "收到，我現在查資料，結果會放在畫面上。")
    if kind == "operate":
        return _with_user_title(user_title, "收到，我現在操作電腦，需要確認會先問你。")
    return ""


def _thinking_text(name: str, text: str) -> str:
    """Visible in-chat progress text for the desktop orb."""
    n = (name or "小言").strip() or "小言"
    kind = _voice_task_kind(text)
    if kind == "file":
        return f"{n}正在整理檔案…"
    if kind == "weather":
        return f"{n}正在查天氣…"
    if kind == "time":
        return f"{n}正在確認時間…"
    if kind == "media":
        return f"{n}正在準備播放…"
    if kind == "screenshot":
        return f"{n}正在擷取畫面…"
    if kind == "research":
        return f"{n}正在查資料…"
    if kind == "operate":
        return f"{n}正在操作電腦…"
    return f"{n}思考中…"


def _voice_status_for(stage: str, text: str = "") -> str:
    kind = _voice_task_kind(text)
    label = {
        "media": "播放",
        "file": "文件",
        "weather": "天氣",
        "time": "時間",
        "screenshot": "截圖",
        "research": "查資料",
        "operate": "操作",
        "stop": "停止",
    }.get(kind, "指令")
    if stage == "received":
        return f"已收到 · {label}"
    if stage == "executing":
        return {
            "media": "準備播放…",
            "file": "整理文件…",
            "weather": "查天氣…",
            "time": "確認時間…",
            "screenshot": "擷取畫面…",
            "research": "查資料…",
            "operate": "操作中…",
            "stop": "正在停止…",
        }.get(kind, "處理中…")
    if stage == "done":
        return "完成"
    if stage == "failed":
        return "卡住 · 請看畫面"
    return label


def _local_voice_reply(text: str, assistant_name: str) -> str:
    """Immediate local replies for tiny social turns.

    These do not need an LLM round. Real tasks still go through /api/chat.
    """
    name = (assistant_name or "小言").strip() or "小言"
    version_reply = product_version_intent.answer(text)
    if version_reply is not None:
        return version_reply["friendly_message"]
    hearing_reply = hearing_check_intent.answer(text)
    if hearing_reply is not None:
        return hearing_reply["friendly_message"]
    raw_wake = (text or "").strip("，、。！!?？~～ 　").lower()
    if any(raw_wake == alias.lower() for alias in wake_greeting._variants([name])):
        return "我在，請說。"
    compact = re.sub(r"[\s，,。.!！?？~～、]+", "", _strip_local_wake_name(text, name)).lower()
    if not compact:
        return ""
    if compact in {"早安", "早", "早上好"}:
        return "早安，我在。今天要我先處理什麼？"
    if compact in {"起床", "醒醒", "醒來", "醒了嗎", "出來"}:
        return "我在，已經醒著了。請直接說你要我做什麼。"
    if wake_greeting.is_wake_greeting(text, [name]) or wake_greeting.is_plain_greeting(
            _strip_local_wake_name(text, name)):
        return "我在，請說。"
    if compact == "午安":
        return "午安，我在。需要我處理什麼直接跟我說。"
    if compact == "晚安":
        return "晚安，我會保持待命；需要我時叫我就好。"
    if compact in {"謝謝", "謝謝你", "感謝", "感謝你"}:
        return "不客氣。我在這裡，有事直接交給我。"
    if compact in {"你在嗎", "在嗎"}:
        return "我在，正在待命。請直接說你要我做的事。"
    if compact in {"講話", "說話", "回我", "回答我", "回我話", "跟我說話", "陪我說話"}:
        return "我在，正在聽你說。你說的每一句話，我都會回應。"
    return ""


def _is_mic_status_question(text: str) -> bool:
    """Questions about whether the desktop orb can hear the microphone.

    These must be answered locally. Sending them to the LLM makes it invent
    vague replies like "我無法直接連到你的麥克風", even though the orb process is
    the component that actually owns the microphone stream.
    """
    t = (text or "").strip().lower()
    if not t:
        return False
    if hearing_check_intent.is_hearing_check(text):
        return False
    # STT often appends ?/？/。 after 「嗎」. Checking the raw string made
    # 「有聽到我說話嗎？」 miss this local route and receive both a generic
    # command acknowledgement and a later model answer.
    sentence = re.sub(r"[\s，,。.!！?？~～、；;：:]+$", "", t)
    if "語音診斷" in t or "診斷語音" in t:
        return True
    mic_words = ("麥克風", "mic", "microphone", "聽得到", "聽的到", "聽見", "聽到我",
                 "收音", "語音", "語音診斷", "診斷語音")
    ask_words = ("可以", "能", "有沒有", "是否", "為什麼", "不能", "無法", "狀態")
    return any(w in sentence for w in mic_words) and (
        any(w in sentence for w in ask_words) or sentence.endswith("嗎")
    )


def _is_voice_diagnostic_bundle_question(text: str) -> bool:
    t = (text or "").strip().lower()
    return ("語音診斷包" in t or "語音測試包" in t or
            ("語音診斷" in t and any(w in t for w in ("檔", "文件", "輸出", "產生", "建立", "包"))))


def _is_runtime_diagnostic_bundle_question(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    return ("小言診斷包" in t or "安裝診斷包" in t or "系統診斷包" in t or
            ("診斷包" in t and "語音" not in t) or
            ("診斷" in t and any(w in t for w in ("匯出", "輸出", "建立", "產生", "打包"))))


def _voice_race_summary(race: dict) -> str:
    if not isinstance(race, dict) or not race:
        return ""
    chosen = race.get("chosen") or ""
    mode = race.get("mode") or ""
    parts = []
    for r in race.get("results") or []:
        src = r.get("source") or "unknown"
        ok = "成功" if r.get("ok") else "失敗"
        latency = r.get("latency_s")
        reason = r.get("reason") or ""
        bit = f"{src}{ok}"
        if latency is not None:
            bit += f"{latency}秒"
        if reason and reason != "ok":
            bit += f"({reason})"
        parts.append(bit)
    if not parts and mode == "local_only":
        return " 目前使用本機語音辨識。"
    if not parts:
        return ""
    return f" 上次 STT 仲裁選用 {chosen or '未知'}；" + "、".join(parts) + "。"

# 推廣期(owner, 2026-10-15):官網把所有免費會員的使用期延到 2027-06-30,7/1 起收費。
# 登入前看不到帳號資料,所以登入畫面用這句;登入後以官網回傳的 free_until 為準。
FREE_PERIOD_NOTE = "推廣期間免費使用至 2027 年 6 月 30 日"


def _zh_date(iso) -> str:
    """2027-06-30 -> 2027 年 6 月 30 日;看不懂就原樣回傳。"""
    try:
        y, m, d = (int(x) for x in str(iso)[:10].split("-"))
    except ValueError:
        return str(iso or "")
    return f"{y} 年 {m} 月 {d} 日"


def _member_expiry(me) -> str:
    """從官網回傳的身分資料抓「到期日」(容錯多種欄位名);回 YYYY-MM-DD 或空字串。
    到期時間以官網(server)為唯一真相,球端只顯示、不本機儲存(本機時間可被竄改)。"""
    if not me:
        return ""
    for k in ("plan_expires", "expires_at", "valid_until", "subscription_until",
              "expire_date", "expiry", "member_until"):
        v = me.get(k)
        if v:
            return str(v)[:10]
    return ""


_AVATAR_CACHE = {}


def _hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def orb_avatar_image(size, bg_hex, *, save_path=None):
    """用 Pillow 畫平滑抗鋸齒的 radial 藍球(與官網 .cm-orb 一致):超取樣 4x + 高斯光暈 +
    LANCZOS 縮放 → 高畫質、無色帶/鋸齒。回 ImageTk.PhotoImage(有快取);缺 Pillow 回 None。
    save_path 給開發時輸出 PNG 檢視用。"""
    key = (size, bg_hex)
    if save_path is None and key in _AVATAR_CACHE:
        return _AVATAR_CACHE[key]
    try:
        import numpy as np
        from PIL import Image, ImageFilter, ImageTk
    except Exception:  # noqa: BLE001
        return None
    try:
        ss = 4
        s = size * ss
        rad = s * 0.44                                 # 球半徑(留一點邊給光暈)
        yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
        cx = cy = (s - 1) / 2.0
        cyg = s * 0.42                                 # 漸層中心略偏上(對應官網 50% 45%)
        dg = np.sqrt((xx - cx) ** 2 + (yy - cyg) ** 2) / rad
        xs = [0.0, 0.55, 0.9, 1.2]                     # 色停:飽和中藍→只在最外緣轉淡,不洗白
        r = np.interp(dg, xs, [0x24, 0x35, 0x6C, 0x9C])
        g = np.interp(dg, xs, [0x5c, 0x72, 0xA6, 0xCE])
        b = np.interp(dg, xs, [0xd4, 0xEC, 0xF6, 0xFF])
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        alpha = np.clip((rad - dist) / float(ss * 1.4), 0, 1) * 255   # 抗鋸齒圓邊
        # 左上一點高光,讓球體有立體光澤(不搶戲)
        hl = np.clip(1.0 - np.sqrt((xx - cx * 0.72) ** 2 + (yy - cy * 0.66) ** 2) / (rad * 0.5), 0, 1)
        r = np.clip(r + hl * 55, 0, 255)
        g = np.clip(g + hl * 55, 0, 255)
        b = np.clip(b + hl * 40, 0, 255)
        ball = Image.fromarray(np.dstack([r, g, b, alpha]).astype(np.uint8), "RGBA")
        # 光暈(像官網 box-shadow):球體 alpha 模糊、染品牌藍,墊在後面
        glowa = ball.split()[3].point(lambda a: int(a * 0.5)).filter(
            ImageFilter.GaussianBlur(s * 0.10))
        glow = Image.new("RGBA", (s, s), (0x3B, 0x6F, 0xE0, 0))
        glow.putalpha(glowa)
        comp = Image.alpha_composite(glow, ball).resize((size, size), Image.LANCZOS)
        base = Image.new("RGBA", (size, size), _hex_rgb(bg_hex) + (255,))
        out = Image.alpha_composite(base, comp).convert("RGB")
        if save_path:
            out.save(save_path)
            return out
        photo = ImageTk.PhotoImage(out)
        _AVATAR_CACHE[key] = photo
        return photo
    except Exception:  # noqa: BLE001
        return None


def _orb_avatar(parent, size=24, bg=None):
    """小言頭像:優先用 Pillow 畫的高畫質平滑藍球;無 Pillow 才退回 Canvas 同心圓近似。"""
    bg = bg or P_BAR
    img = orb_avatar_image(size, bg)
    if img is not None:
        lbl = tk.Label(parent, image=img, bg=bg, bd=0, highlightthickness=0)
        lbl._imgref = img                              # 保留參照,免被 GC 變空白
        return lbl
    c = tk.Canvas(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
    cx = cy = size / 2
    for f, col in ((1.0, "#96CDFF"), (0.82, "#5E97EF"), (0.58, "#3A78E6"), (0.32, "#2A5FC8")):
        r = size * 0.5 * f
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")
    return c


def _round_rect_pts(x1, y1, x2, y2, r):
    """圓角矩形的頂點(給 Canvas.create_polygon(smooth=True) 用),讓按鈕/輸入框有弧度。"""
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
            x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


def blocks_to_lines(blocks, display=""):
    """content_blocks -> [(kind, text)] for the orb card. kind in title/text/check.

    A `content` block carries BOTH its structured children and the same text
    flattened for clients that cannot render nesting. Rendering both printed the
    whole answer twice - the style analysis came back duplicated on screen. Pick
    one, the way the web UI already does."""
    out = []
    chips = []
    if not blocks and display:
        out.append(("text", display))
    for b in blocks:
        t = b.get("type")
        if t == "heading":
            out.append(("title", b.get("text", "")))
        elif t in ("paragraph", "status"):
            out.append(("text", b.get("text", "")))
        elif t == "quote":
            out.append(("text", "「" + (b.get("text", "") or "") + "」"))
        elif t == "list":
            for it in b.get("items", []):
                out.append(("check", str(it)))
        elif t in ("source_list", "news_list"):
            for it in b.get("items", []):
                # A news item's title is its `headline`: it was not read, so every
                # headline showed as its Google News address cut to 25 characters
                # (owner, 2026-11-05: 「我要他顯示文章標題，點文章標題就跳轉到新聞頁面」).
                label = (it.get("headline") or it.get("label") or it.get("title")
                         or it.get("url", ""))
                url = it.get("url") or it.get("href", "")
                if url:
                    text = str(label).strip()
                    if t == "news_list":
                        # The list card wraps long lines: the whole headline is the link.
                        source = str(it.get("source") or "").strip()
                        if source and not text.endswith(source):
                            text += f"（{source}）"
                        chips.append(("🔗 " + (text[:79] + "…" if len(text) > 80 else text), url))
                    else:
                        chips.append(("🔗 " + (text[:25] + "…" if len(text) > 26 else text), url))
        elif t == "content":
            if b.get("title"):
                out.append(("title", b.get("title")))
            for ib in (b.get("blocks") or []):
                if ib.get("text"):
                    out.append(("text", ib.get("text")))
                for it in (ib.get("items") or []):
                    out.append(("check", str(it)))
            if not (b.get("blocks") or []) and b.get("text"):
                # only when there were no children to render
                out.append(("text", b.get("text")))
    return out, chips


class RoundedButton(tk.Canvas):
    """Canvas 畫的圓角按鈕(Tkinter 內建按鈕是方角,自己畫才有弧度)。"""

    def __init__(self, master, text, command, *, bg, fg, hover, font,
                 width, height, parent_bg, radius=None):
        super().__init__(master, width=width, height=height, bg=parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=0)
        self._cmd, self._t, self._fg, self._font = command, text, fg, font
        self._bg, self._hover = bg, hover
        self._cw, self._ch = width, height    # 注意:不能用 self._w/_h(那是 Tk 的 widget 路徑名)
        self._r = radius if radius is not None else min(width, height) // 2
        self._render(bg)
        self.bind("<Button-1>", lambda e: self._cmd())
        self.bind("<Enter>", lambda e: self._render(self._hover))
        self.bind("<Leave>", lambda e: self._render(self._bg))

    def _render(self, fill):
        self.delete("all")
        self.create_polygon(_round_rect_pts(1, 1, self._cw - 1, self._ch - 1, self._r),
                            smooth=True, fill=fill, outline=fill)
        self.create_text(self._cw // 2, self._ch // 2, text=self._t, fill=self._fg,
                         font=self._font)


def _work_area(win) -> tuple[int, int, int, int]:
    """使用者這台螢幕『真正可用』的範圍 (x, y, w, h)。

    Maximise used to be screen-width x (height - 48) pinned at 0,0 — a guess that
    the taskbar is 48px tall and sits at the bottom of the primary monitor.  On a
    second screen, a side/top taskbar, or a different DPI that is simply the wrong
    rectangle.  Windows already knows the answer per monitor, so ask it: the panel
    fills the monitor it is currently on, minus whatever that monitor's taskbar
    takes.  Falls back to the old estimate only if the call is unavailable.
    """
    try:
        import ctypes
        from ctypes import wintypes

        class _RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                        ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                        ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

        u32 = ctypes.windll.user32
        hwnd = win.winfo_id()
        hwnd = u32.GetParent(hwnd) or hwnd
        mon = u32.MonitorFromWindow(hwnd, 2)            # MONITOR_DEFAULTTONEAREST
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if mon and u32.GetMonitorInfoW(mon, ctypes.byref(info)):
            r = info.rcWork
            w, h = r.right - r.left, r.bottom - r.top
            if w > 200 and h > 200:
                return r.left, r.top, w, h
    except Exception:  # noqa: BLE001
        pass
    try:
        return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight() - 48
    except Exception:  # noqa: BLE001
        return 0, 0, 1280, 752


# 「我現在是雙螢幕 但我的小言球不能移動到另一個螢幕」: every position was clamped to
# winfo_screenwidth/height, which is the PRIMARY monitor only. Positions are now held to
# the monitor the orb is on, and may cross to any other one.
def _monitor_rect(win, x: float, y: float, *, work: bool = False) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the monitor nearest the screen point (x, y)."""
    try:
        import ctypes
        from ctypes import wintypes

        class _RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                        ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                        ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

        u32 = ctypes.WinDLL("user32")
        u32.MonitorFromPoint.restype = wintypes.HMONITOR
        u32.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
        u32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO))
        mon = u32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)   # NEAREST
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if mon and u32.GetMonitorInfoW(mon, ctypes.byref(info)):
            r = info.rcWork if work else info.rcMonitor
            if r.right - r.left > 200 and r.bottom - r.top > 200:
                return r.left, r.top, r.right, r.bottom
    except Exception:  # noqa: BLE001 - not Windows, or the call is unavailable
        pass
    try:
        return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()
    except Exception:  # noqa: BLE001
        return 0, 0, 1280, 800


def _panel_spot(orb: tuple[int, int, int], work: tuple[int, int, int, int],
               w: int, h: int, *, gap: int = 6, margin: int = 8) -> tuple[int, int]:
    """Where the chat panel goes: beside the ball, never over it when the screen allows.

    Above, then below; on a short laptop screen neither fits a 520px panel, and the
    panel was pushed back on screen right over the ball, which could then not be
    dragged (owner, 2026-10-15). So the sides are tried too - the one with more room
    first - and when nothing clears the ball, the spot that covers least of it wins.
    """
    ox, oy, sz = orb
    left, top, right, bottom = work
    min_x, min_y = left + margin, top + margin
    max_x, max_y = max(min_x, right - w - margin), max(min_y, bottom - h - margin)
    cx, cy = ox + sz // 2 - w // 2, oy + sz // 2 - h // 2
    sides = [(ox - w - gap, cy), (ox + sz + gap, cy)]
    if ox + sz / 2 < (left + right) / 2:           # ball on the left half: right side first
        sides.reverse()
    best, best_cover = None, None
    for x, y in [(cx, oy - h - gap), (cx, oy + sz + gap)] + sides:
        x, y = min(max(x, min_x), max_x), min(max(y, min_y), max_y)
        cover = (max(0, min(x + w, ox + sz) - max(x, ox))
                 * max(0, min(y + h, oy + sz) - max(y, oy)))
        if cover == 0:
            return int(x), int(y)
        if best_cover is None or cover < best_cover:
            best, best_cover = (int(x), int(y)), cover
    return best


# How large the words of the conversation are (owner, 2026-11-10: 「我還需要可以調整文字訊息
# 的文字大小 有的使用者看不到字」). Points added to every message font; the panel's own
# buttons and title keep their size.
TEXT_SIZES = (("標準", 0), ("大", 2), ("特大", 4), ("最大", 7))
_MSG_FONT_STEP = 0


def set_text_size(step) -> int:
    """Points added to the message fonts; an unknown value gives the standard size."""
    global _MSG_FONT_STEP
    try:
        step = int(step)
    except (TypeError, ValueError):
        step = 0
    _MSG_FONT_STEP = step if step in {points for _name, points in TEXT_SIZES} else 0
    return _MSG_FONT_STEP


def _mf(size: int, *style) -> tuple:
    """A message font at the owner's chosen size."""
    return ("Microsoft JhengHei", size + _MSG_FONT_STEP, *style)


_MENU_LOOK = dict(bg=P_BAR, fg=INK, activebackground="#1E6FE0",
                  activeforeground="#FFFFFF", font=("Microsoft JhengHei", 10))


class _GrowingBox(tk.Text):
    """The chat box: one line that wraps and grows to MAX_LINES as the owner types.

    It was a one-line Entry: a long request scrolled out of sight on the left, and the
    owner could only see 「末聖誕派對的名單 需要人」 of what they had typed (2026-10-15).
    Speaks the Entry calls the panel already makes (get / delete(0, "end") /
    insert / icursor / selection_present / select_range), so nothing else changes.
    """

    MAX_LINES = 4

    def __init__(self, master, *, on_lines=None, **kw):
        super().__init__(master, height=1, wrap="char", undo=True, padx=0, pady=0,
                         bd=0, highlightthickness=0, relief="flat", **kw)
        self._on_lines = on_lines
        self._lines = 1
        self.bind("<KeyRelease>", lambda e: self.after_idle(self._fit), add="+")
        self.bind("<<Paste>>", lambda e: self.after(10, self._fit), add="+")
        self.bind("<Configure>", lambda e: self.after_idle(self._fit), add="+")

    @staticmethod
    def _index(i):
        return "1.0" if i in (0, "0") else ("end-1c" if i == "end" else i)

    def get(self, first=None, last=None):          # noqa: D401 - Entry-style
        if first is None:
            return super().get("1.0", "end-1c")
        return super().get(self._index(first), self._index(last) if last is not None else None)

    def delete(self, first, last=None):
        super().delete("1.0" if first in (0, "0") else first,
                       "end" if last == "end" else last)
        self.after_idle(self._fit)

    def insert(self, index, chars, *args):
        super().insert(self._index(index) if index != "end" else "end", chars, *args)
        self.after_idle(self._fit)

    def icursor(self, index):
        self.mark_set("insert", "end-1c" if index == "end" else index)

    def selection_present(self):
        return bool(self.tag_ranges("sel"))

    def select_range(self, first, last):
        self.tag_add("sel", "1.0", "end-1c")

    def _fit(self):
        try:
            counted = self.count("1.0", "end-1c", "displaylines")
        except tk.TclError:
            return
        shown = (counted[0] if isinstance(counted, tuple) else counted) or 0
        lines = max(1, min(self.MAX_LINES, int(shown) + 1))
        if lines != self._lines:
            self._lines = lines
            self.configure(height=lines)
            if self._on_lines:
                self._on_lines(lines)


def _edit_menu(entry) -> None:
    """Right-click cut / copy / paste / select-all on a text box.

    A Tk entry has no menu of its own: people who copy and paste with the mouse could
    not put text into 小言's box or take it out again (owner, 2026-10-15)."""
    def popup(event):
        has_sel = False
        try:
            has_sel = bool(entry.selection_present())
        except Exception:  # noqa: BLE001
            pass
        has_clip = False
        try:
            has_clip = bool(entry.clipboard_get())
        except Exception:  # noqa: BLE001 - empty clipboard, or not text
            pass
        m = tk.Menu(entry, tearoff=0, **_MENU_LOOK)
        state = "normal" if has_sel else "disabled"
        m.add_command(label="剪下", state=state, command=lambda: entry.event_generate("<<Cut>>"))
        m.add_command(label="複製", state=state, command=lambda: entry.event_generate("<<Copy>>"))
        m.add_command(label="貼上", state="normal" if has_clip else "disabled",
                      command=lambda: entry.event_generate("<<Paste>>"))
        m.add_separator()
        m.add_command(label="全選", command=lambda: (entry.select_range(0, "end"),
                                                    entry.icursor("end")))
        entry.focus_set()
        m.tk_popup(event.x_root, event.y_root)
        return "break"

    entry.bind("<Button-3>", popup)


def _virtual_screen(win) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of all monitors together."""
    try:
        import ctypes

        m = ctypes.windll.user32.GetSystemMetrics
        left, top, w, h = m(76), m(77), m(78), m(79)   # SM_X/Y/CX/CYVIRTUALSCREEN
        if w > 200 and h > 200:
            return left, top, left + w, top + h
    except Exception:  # noqa: BLE001
        pass
    try:
        return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()
    except Exception:  # noqa: BLE001
        return 0, 0, 1280, 800


def _round_corners(win, radius: int = 18) -> None:
    """把一個 Tk 視窗裁成圓角(Win32 SetWindowRgn)——所有對話框都圓角(使用者要的)。
    需視窗已顯示且有尺寸;失敗就安靜略過(不影響功能)。"""
    try:
        import ctypes
        win.update_idletasks()
        w, h = win.winfo_width(), win.winfo_height()
        if w <= 1 or h <= 1:
            return
        hwnd = win.winfo_id()
        parent = ctypes.windll.user32.GetParent(hwnd)   # overrideredirect 時真正的頂層窗
        target = parent or hwnd
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, radius, radius)
        ctypes.windll.user32.SetWindowRgn(target, rgn, True)
    except Exception:  # noqa: BLE001
        pass


_ARTIFACT_LINK_RE = re.compile(r"^" + re.escape(BACKEND) + r"/api/artifacts/([^/?#]+)/(download|preview)\b")


def _fresh_artifact_link(url: str) -> str:
    """A file link in an old reply carries a token that lasts 10 minutes; clicked later it
    answered {"ok":false,"reason":"expired"} (2026-10-28, another person's computer). The
    file's metadata hands out a fresh link, so the click asks for one first."""
    m = _ARTIFACT_LINK_RE.match(url or "")
    if not m:
        return url
    try:
        with urllib.request.urlopen(f"{BACKEND}/api/artifacts/{m.group(1)}", timeout=5) as r:
            art = (json.loads(r.read().decode("utf-8")) or {}).get("artifact") or {}
    except Exception:  # noqa: BLE001 - the old link is still tried
        return url
    fresh = art.get("download_url" if m.group(2) == "download" else "preview_url") or ""
    if not fresh:
        return url
    return fresh if fresh.startswith("http") else BACKEND + fresh


def _open_link(url):
    try:
        webbrowser.open(_fresh_artifact_link(url))
    except Exception:  # noqa: BLE001
        pass


def _edge_for(fill: str) -> str:
    """No bubble carries an outline.

    Only the assistant's bubble had one, so the panel showed lines in some places
    and not in others - the owner's 「有些地方有線，有些地方沒線」. The fill alone
    separates it from the white panel.
    """
    return fill


def _bubble_pts(x1, y1, x2, y2, r, tail):
    """Rounded rectangle whose corner on the speaker's side is nearly square.

    tail="e": the user's bubble (bottom-right tucked), "w": the assistant's.
    """
    small = 4
    tl = tr = r
    br = small if tail == "e" else r
    bl = small if tail == "w" else r
    return [x1 + tl, y1, x2 - tr, y1, x2, y1, x2, y1 + tr, x2, y2 - br, x2, y2,
            x2 - br, y2, x1 + bl, y2, x1, y2, x1, y2 - bl, x1, y1 + tl, x1, y1]


# One icon family for the header. Segoe MDL2 Assets ships with Windows 10 and 11;
# the emoji mix before it (✎ ⚠ 🔊 ⬜ ✕) came from three fonts and looked it.
_MDL2 = "Segoe MDL2 Assets"
_ICON_GLYPHS = {
    "edit": ("\uE70F", "✎"), "warn": ("\uE7BA", "⚠"), "voice_on": ("\uE767", "🔊"),
    "voice_off": ("\uE74F", "🔇"), "maximise": ("\uE740", "⬜"),
    "restore": ("\uE73F", "❐"), "close": ("\uE711", "✕"), "feedback": ("\uED15", "✉"),
}
_ICON_FONT_OK: bool | None = None


def _icon(name: str) -> tuple[str, tuple]:
    """(text, font) for a header icon; the old symbols where MDL2 is missing."""
    global _ICON_FONT_OK
    if _ICON_FONT_OK is None:
        try:
            _ICON_FONT_OK = _MDL2 in set(tkfont.families())
        except Exception:  # noqa: BLE001
            _ICON_FONT_OK = False
    glyph, fallback = _ICON_GLYPHS[name]
    if _ICON_FONT_OK:
        return glyph, (_MDL2, 10)
    return fallback, ("Segoe UI Symbol", 10)


# What each header icon does, said when the pointer rests on it: the icons alone meant
# nothing to someone who had not been shown them (2026-10-22).
_ICON_TIPS = {"edit": "幫小言改名、改稱呼", "close": "收起對話", "maximise": "放大／還原",
              "restore": "放大／還原", "voice_on": "語音回覆：按一下開或關",
              "voice_off": "語音回覆：按一下開或關", "warn": "回報問題", "feedback": "意見回饋"}


def _tooltip(widget, text: str, delay_ms: int = 450) -> None:
    """A small note beside the widget while the pointer rests on it."""
    state = {"job": None, "tip": None}

    def show():
        state["job"] = None
        try:
            tip = tk.Toplevel(widget)
            tip.overrideredirect(True)
            tip.attributes("-topmost", True)
            tk.Label(tip, text=text, bg="#2B2B2B", fg="white", padx=8, pady=3,
                     font=("Microsoft JhengHei", 9)).pack()
            tip.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() + widget.winfo_height() + 4}")
            state["tip"] = tip
        except Exception:  # noqa: BLE001 - a note never breaks the panel
            state["tip"] = None

    def hide(_e=None):
        if state["job"] is not None:
            widget.after_cancel(state["job"])
            state["job"] = None
        if state["tip"] is not None:
            try:
                state["tip"].destroy()
            except Exception:  # noqa: BLE001
                pass
            state["tip"] = None

    def enter(_e=None):
        hide()
        state["job"] = widget.after(delay_ms, show)

    widget.bind("<Enter>", enter, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<ButtonPress>", hide, add="+")


def _icon_button(parent, name, command, *, bg, fg, hover_fg):
    text, font = _icon(name)
    button = tk.Button(parent, text=text, font=font, bg=bg, fg=fg, bd=0, relief="flat",
                       activebackground=bg, activeforeground=hover_fg, cursor="hand2",
                       padx=6, pady=2, command=command)
    if name in _ICON_TIPS:
        _tooltip(button, _ICON_TIPS[name])
    return button


class Pill(tk.Canvas):
    """A small rounded tag (the header's 已登入 / 未登入)."""

    def __init__(self, master, *, parent_bg, font=("Microsoft JhengHei", 9)):
        super().__init__(master, bg=parent_bg, highlightthickness=0, bd=0, height=20, width=10)
        self._font = font
        self._text, self._fg, self._fill = "", SUB, P_BAR

    def config(self, text=None, fg=None, fill=None, **kw):  # noqa: D401 - Tk-style
        if kw:
            return super().config(**kw)
        self._text = self._text if text is None else text
        self._fg = self._fg if fg is None else fg
        self._fill = self._fill if fill is None else fill
        self.delete("all")
        tid = self.create_text(9, 10, text=self._text, fill=self._fg, font=self._font, anchor="w")
        bbox = self.bbox(tid)
        w = (bbox[2] if bbox else 20) + 9
        super().config(width=w)
        self.tag_lower(self.create_polygon(_round_rect_pts(0, 1, w, 19, 9), smooth=True,
                                           fill=self._fill, outline=self._fill))
        return None

    configure = config


def _make_draggable(win, bar):
    """Let a borderless window be moved by holding its title bar.

    Every dialog here draws its own bar (overrideredirect), so Windows gives it no
    title bar to hold: the sign-in / API-key window sat fixed in the middle of the
    screen, on top of the very page the user had opened to get a key. The bar and
    everything on it except its buttons (the ✕ must still close) start a drag.
    Bound a moment later so parts added to the bar after it was built are included.
    """
    state: dict = {}

    def press(e):
        state["from"] = (e.x_root, e.y_root, win.winfo_x(), win.winfo_y())

    def drag(e):
        start = state.get("from")
        if not start:
            return
        left, top, right, bottom = _virtual_screen(win)
        # Keep a strip on screen so it can always be dragged back.
        x = min(max(start[2] + e.x_root - start[0], left + 80 - win.winfo_width()), right - 80)
        y = min(max(start[3] + e.y_root - start[1], top), bottom - 40)
        win.geometry(f"+{x}+{y}")

    def release(_e):
        state.pop("from", None)

    def bind():
        try:
            handles = [bar] + [c for c in bar.winfo_children() if not isinstance(c, tk.Button)]
        except tk.TclError:
            return
        for handle in handles:
            handle.bind("<ButtonPress-1>", press, add="+")
            handle.bind("<B1-Motion>", drag, add="+")
            handle.bind("<ButtonRelease-1>", release, add="+")
            try:
                handle.configure(cursor="fleur")
            except tk.TclError:
                pass

    try:
        win.after(50, bind)
    except tk.TclError:
        pass


def _set_windows_app_id() -> None:
    """Give the orb its own Windows taskbar identity instead of pythonw.exe."""
    if not hostos.is_windows():
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_APP_USER_MODEL_ID)
    except Exception:  # noqa: BLE001 - icon polish must never block startup
        pass


def _apply_window_icon(win) -> None:
    """Use the Xiaoyan orb icon for any Tk window Windows may surface."""
    if not os.path.exists(_ICON):
        return
    try:
        win.iconbitmap(_ICON)
    except Exception:  # noqa: BLE001
        pass


def _thumbnail(path, box=(160, 110)):
    """A small PhotoImage of a local picture, or None."""
    try:
        from PIL import Image, ImageTk

        if not path or not os.path.isfile(path):
            return None
        with Image.open(path) as img:
            img = img.convert("RGB")
            img.thumbnail(box)
            return ImageTk.PhotoImage(img)
    except Exception:  # noqa: BLE001
        return None


def _stamp_text(at) -> str:
    """「2026/9/17」 over 「下午 3:40」: where LINE shows 已讀, the date (owner's ask)."""
    import datetime as _dt

    if isinstance(at, str):
        try:
            at = _dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
        except ValueError:
            return ""
    if not isinstance(at, _dt.datetime):
        return ""
    if at.tzinfo is not None:
        at = at.astimezone()               # the computer's own time zone
    half = "上午" if at.hour < 12 else "下午"
    hour = at.hour % 12 or 12
    return f"{at.year}/{at.month}/{at.day}\n{half} {hour}:{at.minute:02d}"


def _links_of(text):
    """抓文字裡的網址,回傳 [(label,url)] 給 chip 用。"""
    return [(u, u) for u in _URL_RE.findall(text or "")]


def _artifact_chips(arts):
    """把產出的檔案(圖片/文件)轉成可點 chip:🖼 預覽 / 👉 點此下載 / 🔗 連結。
    下載 chip 的字樣就是「點此下載 檔名」——使用者看到的那行字本身就是下載點。"""
    out = []
    for a in (arts or []):
        nm = (a.get("name") or "").strip()
        if len(nm) > 34:
            nm = nm[:31] + "…"
        uv = a.get("url_value")
        if uv:
            out.append(("🔗 " + (nm or "連結"), uv))
            continue

        def _abs(u):
            return u if (u or "").startswith("http") else BACKEND + (u or "")

        if a.get("previewable") and a.get("preview_url"):
            out.append(("🖼 預覽" + ((" " + nm) if nm else ""), _abs(a["preview_url"])))
        if a.get("download_url"):
            # 泡泡內一行放不下長檔名(中文無空格不換行會被切掉)→ 檔名縮短,點得到最重要
            short = nm if len(nm) <= 12 else (nm[:9] + "…" + nm.split(".")[-1] if "." in nm else nm[:11] + "…")
            out.append(("👉 點此下載" + ((" " + short) if short else ""), _abs(a["download_url"])))
    return out


# 回覆裡「可以點下方連結下載/點此下載/👉 下載 檔名/您可以直接下載查看:」這類
# 『純文字的下載承諾』——真正的下載點是畫在泡泡內的可點藍字;死文字整行拿掉,
# 使用者看到的「點此下載」就只有真的能點的那行。
_DL_PROMISES = (
    # 「(您可以)點(擊)下方連結下載…」— 必須有 點/按 才算承諾句
    re.compile(r"^.{0,6}(可以)?(直接)?(點擊?|按)(下方|以下|此)?(的)?(連結|按鈕|檔案)?(即可|就可以)?下載.{0,20}$"),
    # 「下載 檔名.xlsx」— 整行以下載開頭(👉 已在外層 strip 掉)
    re.compile(r"^(直接)?下載\s*.{0,60}$"),
    # 「您可以直接下載查看」
    re.compile(r"^(您|你)?可以(直接)?下載(查看|使用|看看)?$"),
)


def _scrub_download_promise(text: str, has_download: bool) -> str:
    if not has_download or not text:
        return text
    kept = []
    for ln in text.splitlines():
        s = ln.strip().strip("👉>·。！!:： ")
        # 模型自寫的 markdown/本機路徑下載行(**[下載 …](sandbox:/C:\…) )一律拿掉——
        # 本機路徑絕不該出現在回覆裡,真下載點是泡泡內可點藍字
        if "sandbox:" in s or ("下載" in s and ("](" in s or s.startswith("**[") or s.startswith("["))):
            continue
        # 死的下載承諾/檔名行在有真下載點時整行拿掉;一般提到「下載」的內文句保留
        if "下載" in s and any(p.match(s.lstrip("*[")) for p in _DL_PROMISES):
            continue
        kept.append(ln)
    return "\n".join(kept).rstrip()


class BubbleChat(tk.Frame):
    """Canvas 圓角泡泡對話區:你的訊息=藍泡泡靠右、小言=深色泡泡靠左、系統=低調文字;
    連結/下載/來源=可點的圓角小標籤(chip)。可捲動、自動到底。"""

    def __init__(self, master, bg):
        super().__init__(master, bg=bg)
        self._bg = bg
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        # The message column is held at a height with room to spare and only grows in
        # steps. When it grew with every message, Windows repainted every bubble each
        # time one was added: with 20 messages a send froze the panel ~0.6 s, more the
        # longer the conversation (owner: 「送出時感覺 LAG」, 2026-11-03). The scroll
        # range follows the messages themselves (_fit_room), not the spare room.
        self._room = self.ROOM_STEP
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw",
                                              height=self._room)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        self._thinking = None
        self._thinking_label = None
        self._last_sys_label = None
        self._quiet = False

    def begin_batch(self):
        """Add many rows without showing each one arrive.

        Restoring earlier conversations added about thirty messages one at a time,
        and every add re-measured the panel and scrolled - the owner watched the
        list flicker and jump down through old replies bubble by bubble. The rows are
        now built out of sight and shown once, already at the bottom.
        """
        self._quiet = True
        try:
            self.canvas.itemconfigure(self._win, state="hidden")
        except tk.TclError:
            pass

    def end_batch(self):
        self._quiet = False
        try:
            self.canvas.itemconfigure(self._win, state="normal")
        except tk.TclError:
            pass
        self._to_bottom()

    def _wheel(self, e):
        try:
            self.canvas.yview_scroll(int(-e.delta / 120), "units")
        except Exception:  # noqa: BLE001
            pass

    ROOM_STEP = 2400

    def _fit_room(self) -> int:
        """Lay out, give the column more room when the messages need it, and set the
        scroll range to the messages. Returns their height."""
        self.update_idletasks()
        used = max(1, self.inner.winfo_reqheight())
        if used > self._room:
            self._room = used + self.ROOM_STEP
            self.canvas.itemconfigure(self._win, height=self._room)
        self.canvas.configure(scrollregion=(0, 0, max(1, self.canvas.winfo_width()), used))
        return used

    def _to_bottom(self):
        if self._quiet:
            return
        try:
            self._fit_room()
            self.canvas.yview_moveto(1.0)
        except Exception:  # noqa: BLE001
            pass

    def _scroll_to(self, row):
        """捲到最新一則。短則捲到底;但這則若比可視區還高 → 把它的『頂端』對齊視窗頂,
        讓你從頭讀起,不會像捲到底那樣把回覆的上半截切掉(使用者:提示被切掉)。"""
        if self._quiet:
            return
        try:
            total = self._fit_room()
            view_h = self.canvas.winfo_height()
            if total <= 0 or total <= view_h:
                self.canvas.yview_moveto(0.0)
                return
            if row is not None and row.winfo_height() > view_h * 0.85:
                self.canvas.yview_moveto(min(1.0, max(0.0, row.winfo_y() / total)))
            else:
                self.canvas.yview_moveto(1.0)
        except Exception:  # noqa: BLE001
            pass

    def _on_resize(self, event):
        """Follow the panel's width; when it really changed, draw the bubbles again
        (after a short pause, so dragging the edge does not redraw every pixel)."""
        self.canvas.itemconfig(self._win, width=event.width)
        if getattr(self, "_last_width", None) == event.width:
            return
        first = getattr(self, "_last_width", None) is None
        self._last_width = event.width
        if first:
            return
        pending = getattr(self, "_relayout_job", None)
        if pending is not None:
            try:
                self.after_cancel(pending)
            except Exception:  # noqa: BLE001
                pass
        self._relayout_job = self.after(150, self._relayout_now)

    def _relayout_now(self):
        self._relayout_job = None
        self.relayout()

    def relayout(self, force: bool = False):
        """Re-wrap every bubble for the current width.

        Bubble widths are computed when the message is added, so after the panel
        is maximised the old rows keep a narrow column on a wide screen.
        """
        try:
            self.canvas.itemconfig(self._win, width=self.canvas.winfo_width())
            self.update_idletasks()
            maxw = self._maxw()
            for row in self.inner.winfo_children():
                args = getattr(row, "_bubble_args", None)
                if args is not None:
                    # A bubble drawn while the panel was wider (maximised, dragged
                    # larger) kept that width when it went back, and its right side
                    # and time were cut off. Draw it again at the width it has now.
                    if force or getattr(row, "_drawn_maxw", maxw) != maxw:
                        for child in row.winfo_children():
                            child.destroy()
                        self._fill_bubble_row(row, *args)
                    continue
                for child in row.winfo_children():
                    if isinstance(child, tk.Label):
                        child.configure(wraplength=self._sys_wrapw())
                        if force:
                            child.configure(font=_mf(9))
            self._to_bottom()
        except Exception:  # noqa: BLE001
            pass

    def _maxw(self):
        w = self.canvas.winfo_width()
        # 硬上限=面板固定寬(ChatPanel.W):winfo_width 在面板顯示/隱藏切換的瞬間會回報
        # 過大的值 → 換行寬算太寬 → 泡泡超出面板被切(真機:使用者藍泡泡右邊被切)。
        # 固定寬是唯一可信的上限;之後就算 winfo 亂報也切不掉。
        panel_w = int(getattr(self.master, "W", 0) or 0)
        if w <= 1:
            w = panel_w or 330
        if panel_w:
            w = min(w, panel_w)
        # room for the date/time label beside the bubble
        return max(150, int(w * 0.78) - 56)

    def _sys_wrapw(self):
        """System notices are plain labels, so their wrap width must include row padding.

        A previous +70 expansion made the label wider than the 350px orb panel on
        high-DPI Windows, which clipped the right edge of login/status messages.
        """
        panel_w = int(getattr(self.master, "W", 0) or 0) or 330
        canvas_w = self.canvas.winfo_width()
        if canvas_w > 1:
            panel_w = min(panel_w, canvas_w)
        return max(180, panel_w - 44)

    def clear(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self._thinking = None

    def add(self, text, who, chips=None, name=None, links=None, rich=None, at=None):
        """who: 'you'|'bot'|'sys'。chips:[(label,url)] 泡泡外可點小標籤;
        links:[(label,url)] 畫在泡泡『內』的可點藍字(下載點);
        rich:[(kind,text)] 官網風格結構化卡片(kind∈title/text/check/bullet)——有 rich 就用它渲染。
        回傳 row(可 destroy)。name 保留相容但不再逐則顯示(標題列已有名字,官網版也不重複)。"""
        row = tk.Frame(self.inner, bg=self._bg)
        row.pack(fill="x", padx=6, pady=3)
        if who == "sys":
            label = tk.Label(row, text=text, bg=self._bg, fg=SUB,
                             wraplength=self._sys_wrapw(), justify="left",
                             font=_mf(9))
            label.pack(anchor="w", padx=12)
            self._last_sys_label = label      # so a progress line can update in place
            self._to_bottom()
            return row
        import datetime as _dt
        at = at if at is not None else _dt.datetime.now()
        # Kept on the row so relayout() can draw the bubble again at a new width.
        row._bubble_args = (text, who, chips, links, rich, at)
        self._fill_bubble_row(row, text, who, chips, links, rich, at)
        self._scroll_to(row)      # 長回覆從頂端顯示,不切上半截
        return row

    def _fill_bubble_row(self, row, text, who, chips, links, rich, at):
        """Draw one message's bubble, time and link chips into `row` at today's width."""
        row._drawn_maxw = self._maxw()
        anchor = "e" if who == "you" else "w"
        color = "#1E6FE0" if who == "you" else BOT_BUBBLE
        fg = "#FFFFFF" if who == "you" else BOT_INK
        stamp = _stamp_text(at)
        line = tk.Frame(row, bg=self._bg)
        line.pack(anchor=anchor)
        meta = tk.Label(line, text=stamp, bg=self._bg, fg=SUB, font=("Microsoft JhengHei", 8),
                        justify="right" if who == "you" else "left")
        if who == "you" and stamp:
            meta.pack(side="left", anchor="s", padx=(0, 0), pady=(0, 2))
        if rich:
            self._bubble_rich(line, rich, color, anchor, links=links, side="left")
        else:
            self._bubble(line, text, color, fg, anchor, links=links, side="left")
        if who != "you" and stamp:
            meta.pack(side="left", anchor="s", pady=(0, 2))
        chips = [(label, url) for label, url in (chips or []) if url]
        sources = [c for c in chips if str(c[0]).startswith("🔗")]
        if len(sources) >= 2:
            self._sources(row, sources, anchor)
            chips = [c for c in chips if c not in sources]
        for label, url in chips:
            self._chip(row, label, url, anchor)

    def add_image(self, photo, who="you"):
        """A picture the user attached, shown with their message (it vanished on send)."""
        row = tk.Frame(self.inner, bg=self._bg)
        row.pack(fill="x", padx=6, pady=(0, 3))
        label = tk.Label(row, image=photo, bg=self._bg, bd=0)
        label.image = photo                      # keep a reference, or Tk drops it
        label.pack(anchor="e" if who == "you" else "w", padx=14)
        self._to_bottom()
        return row

    def _sources(self, parent, sources, anchor):
        """Several sources as ONE quiet card: a small 「來源」 heading and a line per
        link. Five stacked pill buttons under a two-line reply were what made the
        owner call the window ugly - the links shouted louder than the answer."""
        maxw = self._maxw()
        c = tk.Canvas(parent, bg=self._bg, highlightthickness=0, bd=0)
        pad = 10
        y = 7
        c.create_text(pad, y, text="來源", fill=SUB, anchor="nw",
                      font=("Microsoft JhengHei", 8, "bold"))
        y += 18
        for label, url in sources:
            text = str(label).replace("🔗", "").strip()
            lid = c.create_text(pad, y, text="· " + text, fill=CYAN, anchor="nw",
                                font=_mf(9), width=maxw - 2 * pad)
            c.tag_bind(lid, "<Button-1>", lambda e, u=url: _open_link(u))
            c.tag_bind(lid, "<Enter>", lambda e, cv=c: cv.configure(cursor="hand2"))
            c.tag_bind(lid, "<Leave>", lambda e, cv=c: cv.configure(cursor=""))
            y = c.bbox(lid)[3] + 4
        bx2 = max(c.bbox("all")[2], 120)
        w, h = min(maxw, bx2 + pad), y + 5
        c.configure(width=w, height=h)
        card = c.create_polygon(_round_rect_pts(1, 1, w - 1, h - 1, 10),
                                smooth=True, fill=P_BAR, outline=P_BAR)
        c.tag_lower(card)
        c.pack(anchor=anchor, padx=8, pady=(4, 0))

    def _copy_menu(self, event, text):
        """右鍵選單:複製選取的文字(有反白時)或整則訊息到剪貼簿。

        The words fill almost the whole bubble, and only the bubble's canvas had the
        menu, so a right-click on the text itself did nothing (owner, 2026-10-15)."""
        try:
            m = tk.Menu(self, tearoff=0, **_MENU_LOOK)
            picked = ""
            try:
                picked = event.widget.get("sel.first", "sel.last")
            except Exception:  # noqa: BLE001 - no selection, or not a text widget
                picked = ""
            if picked.strip():
                m.add_command(label="複製選取的文字", command=lambda: self._to_clipboard(picked))
            m.add_command(label="複製整則訊息", command=lambda: self._to_clipboard(text))
            m.tk_popup(event.x_root, event.y_root)
        except Exception:  # noqa: BLE001
            pass

    def _to_clipboard(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)

    @property
    def _TEXT_FONT(self):
        return _mf(10)

    def _selectable_text(self, master, text, fg, wrap_px, font=None):
        """A read-only Text sized in PIXELS, so the words can be selected.

        Canvas text is drawn, not laid out - there is nothing to drag over, and the
        only way to take a line out of a reply was the right-click menu, which
        copies the whole message.

        Sized by measuring the font, not by Text's own width/height: those are in
        character units of the font (about 8px here, not the 6 a half-width guess
        gives), and count(displaylines) is unreliable before the widget is mapped -
        together they produced an empty panel with one bubble 40 rows tall.
        """
        # wrap="char", the same rule _text_extent measures with: word wrap moved
        # 「BOSS」 to a new line, the text needed a row more than the bubble was
        # sized for, and the last line of a reply was cut off.
        widget = tk.Text(master, wrap="char", bd=0, highlightthickness=0,
                         font=font or self._TEXT_FONT, fg=fg, bg=self._bubble_bg,
                         cursor="xterm", padx=0, pady=0, spacing1=0, spacing3=2,
                         insertwidth=0, takefocus=0)
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        widget.bind("<Control-c>", lambda e: None)
        return widget

    def _text_extent(self, text, wrap_px, font=None):
        """(width, height) in pixels for `text` wrapped at `wrap_px`."""
        font = tkfont.Font(font=font or self._TEXT_FONT)
        line_h = font.metrics("linespace") + 2
        used = 0
        rows = 0
        for para in (text or " ").split(chr(10)):
            if not para:
                rows += 1
                continue
            line = ""
            for ch in para:
                trial = line + ch
                if font.measure(trial) > wrap_px and line:
                    used = max(used, font.measure(line))
                    rows += 1
                    line = ch
                else:
                    line = trial
            used = max(used, font.measure(line))
            rows += 1
        return max(24, min(int(wrap_px), used)), max(line_h, rows * line_h)

    def _bubble(self, parent, text, color, fg, anchor, links=None, side=None):
        """links=[(label,url)]:畫在『泡泡內文下方』的可點藍字(例:👉 點此下載 檔名)——
        使用者看到的那行字本身就是下載點,不是泡泡外另一顆。"""
        c = tk.Canvas(parent, bg=self._bg, highlightthickness=0, bd=0)
        self._bubble_bg = color
        pad = 11
        maxw = self._maxw()
        # A real text widget, not canvas text: canvas text cannot be selected with
        # the mouse, so the only way to take a sentence out of a reply was the
        # right-click menu, which copies the whole message. Read-only, no cursor,
        # no border - it looks the same and the words can be dragged over.
        wrap_px = maxw - 2 * pad
        tw, th = self._text_extent(text or " ", wrap_px)
        body = self._selectable_text(c, text or " ", fg, wrap_px)
        c.create_window(pad, pad, window=body, anchor="nw", width=tw, height=th)
        x2, y2 = pad + tw, pad + th
        y = y2 + (7 if links else 0)
        for label, url in (links or []):
            lid = c.create_text(pad, y, text=label, fill=CYAN, anchor="nw",
                                font=_mf(11, "bold underline"),
                                width=maxw - 2 * pad)
            lb = c.bbox(lid)
            c.tag_bind(lid, "<Button-1>", lambda e, u=url: _open_link(u))
            c.tag_bind(lid, "<Enter>", lambda e, cv=c: cv.configure(cursor="hand2"))
            c.tag_bind(lid, "<Leave>", lambda e, cv=c: cv.configure(cursor=""))
            y = lb[3] + 5
        # 右鍵→複製這則訊息文字(Canvas 畫的文字無法直接選取,用選單複製)
        if (text or "").strip():
            c.bind("<Button-3>", lambda e, t=text: self._copy_menu(e, t))
            body.bind("<Button-3>", lambda e, t=text: self._copy_menu(e, t))
        bbox = c.bbox("all")
        # The embedded text window is sized explicitly, so take the larger of it and
        # anything else drawn (link lines) rather than trusting bbox alone.
        by2 = max(y, bbox[3] if bbox else y)
        w, h = x2 + pad, by2 + pad
        c.configure(width=w, height=h)
        poly = c.create_polygon(_bubble_pts(1, 1, w - 1, h - 1, 15, anchor),
                                smooth=True, fill=color, outline=_edge_for(color))
        c.tag_lower(poly)
        if side:
            c.pack(side=side, anchor="s", padx=6)
        else:
            c.pack(anchor=anchor, padx=8)

    def _bubble_rich(self, parent, lines, color, anchor, links=None, side=None):
        """官網風格結構化卡片。lines=[(kind,text)]:
        title=粗體標題行、text=一般段落、check=綠勾項目(整理/結果清單)、bullet=青點項目。
        下載連結畫在卡片內(可點藍字)。整張卡是一顆圓角泡泡,與官網一致。"""
        c = tk.Canvas(parent, bg=self._bg, highlightthickness=0, bd=0)
        pad = 13
        maxw = self._maxw()
        wrap_px = maxw - 2 * pad
        items = [(kind, str(txt or "").strip()) for kind, txt in lines if str(txt or "").strip()]
        copy_parts = [txt for _kind, txt in items]
        # ONE text widget for the whole card. Each line used to be its own widget, so a
        # mouse drag stopped at the end of the first and the rest had to be selected
        # again (owner, 2026-11-09: 「使用者圈選只能圈選到一半文字，下方文字要重新選」).
        # Titles, marks and hanging indents are tags inside it now.
        normal = _mf(10, "normal")
        bold = _mf(11, "bold")
        indent = {"check": 22, "bullet": 20}
        width = height = 0
        for i, (kind, txt) in enumerate(items):
            ind = indent.get(kind, 0)
            tw, th = self._text_extent(txt, wrap_px - ind, bold if kind == "title" else normal)
            width = max(width, tw + ind)
            height += th + ((9 if kind == "title" else 5) if i < len(items) - 1 else 0)
        self._bubble_bg = color
        body = tk.Text(c, wrap="char", bd=0, highlightthickness=0, font=normal, fg=BOT_INK, bg=color,
                       cursor="xterm", padx=0, pady=0, spacing1=0, spacing3=2,
                       insertwidth=0, takefocus=0)
        body.tag_configure("title", font=bold)
        body.tag_configure("check_mark", foreground="#3FD08B", font=_mf(10, "bold"))
        body.tag_configure("bullet_mark", foreground=CYAN, font=bold)
        for kind, ind in indent.items():
            body.tag_configure(kind, lmargin1=0, lmargin2=ind, tabs=(ind,))
        for i, (kind, txt) in enumerate(items):
            gap = f"gap{i}"
            body.tag_configure(gap, spacing3=2 + ((9 if kind == "title" else 5) if i < len(items) - 1 else 0))
            if kind in indent:
                mark = "✓" if kind == "check" else "•"
                body.insert("end", mark, (kind, f"{kind}_mark", gap))
                body.insert("end", "\t" + txt, (kind, gap))
            else:
                body.insert("end", txt, (kind if kind == "title" else "text", gap))
            if i < len(items) - 1:
                body.insert("end", "\n", (gap,))
        body.configure(state="disabled")
        body.bind("<Control-c>", lambda e: None)
        c.create_window(pad, pad, window=body, anchor="nw", width=max(24, width), height=max(1, height))
        bodies = [body]
        y = pad + height + 5
        if links:
            y += 3
        for label, url in (links or []):
            lid = c.create_text(pad, y, text=label, fill=CYAN, anchor="nw",
                                font=_mf(11, "bold underline"),
                                width=maxw - 2 * pad)
            c.tag_bind(lid, "<Button-1>", lambda e, u=url: _open_link(u))
            c.tag_bind(lid, "<Enter>", lambda e, cv=c: cv.configure(cursor="hand2"))
            c.tag_bind(lid, "<Leave>", lambda e, cv=c: cv.configure(cursor=""))
            y = c.bbox(lid)[3] + 5
        full = "\n".join(copy_parts)
        if full.strip():
            c.bind("<Button-3>", lambda e, t=full: self._copy_menu(e, t))
            for body in bodies:
                body.bind("<Button-3>", lambda e, t=full: self._copy_menu(e, t))
        bx1, by1, bx2, by2 = c.bbox("all")
        w, h = bx2 + pad, by2 + pad
        c.configure(width=w, height=h)
        poly = c.create_polygon(_bubble_pts(1, 1, w - 1, h - 1, 15, anchor),
                                smooth=True, fill=color, outline=_edge_for(color))
        c.tag_lower(poly)
        if side:
            c.pack(side=side, anchor="s", padx=6)
        else:
            c.pack(anchor=anchor, padx=8)

    def _chip(self, parent, label, url, anchor):
        c = tk.Canvas(parent, bg=self._bg, highlightthickness=0, bd=0, cursor="hand2")
        pad = 10
        maxw = self._maxw()
        big = "點此下載" in (label or "")     # 下載 chip 放大:它就是使用者要點的那行字
        tid = c.create_text(pad, 5, text=label, fill=CYAN, anchor="nw",
                            font=_mf(11 if big else 10, "bold" if big else "normal"),
                            width=maxw - 2 * pad)
        x1, y1, x2, y2 = c.bbox(tid)
        w, h = min(maxw, x2 + pad), y2 + 6
        c.configure(width=w, height=h)
        # The chip was navy (#12233C) - left from the dark theme - with blue text on
        # it: on the light panel the links under a reply could hardly be read.
        poly = c.create_polygon(_round_rect_pts(1, 1, w - 1, h - 1, 9),
                                smooth=True, fill=CHIP_BG, outline=CHIP_BG)
        c.tag_lower(poly)
        c.bind("<Button-1>", lambda e, u=url: _open_link(u))
        c.pack(anchor=anchor, padx=8, pady=(2, 0))

    def set_thinking(self, text):
        """Update the 「thinking」 line in place.

        It used to destroy the row and build a new one on every progress event, so
        the line vanished and reappeared several times during one answer - which
        reads as the app hanging, not as progress.
        """
        label = getattr(self, "_thinking_label", None)
        if self._thinking is not None and label is not None:
            try:
                label.configure(text=text)
                self._to_bottom()
                return
            except Exception:  # noqa: BLE001 - a destroyed widget falls through
                pass
        self._drop_thinking()
        self._thinking = self.add(text, "sys")
        self._thinking_label = self._last_sys_label

    def set_streaming(self, text):
        """The reply as the model writes it, in a reply bubble that grows in place.

        Typed questions showed 「思考中…」 and then the whole answer at once; the server
        was streaming the text the whole time and the panel never asked for it. The
        final structured reply replaces this bubble (clear_thinking)."""
        text = (text or "").strip()
        if not text:
            return
        label = getattr(self, "_stream_label", None)
        if label is not None:
            try:
                label.configure(text=text, wraplength=self._maxw() - 22)
                self._to_bottom()
                return
            except Exception:  # noqa: BLE001 - a destroyed widget falls through
                pass
        self._drop_thinking()
        row = tk.Frame(self.inner, bg=self._bg)
        row.pack(fill="x", padx=6, pady=3)
        label = tk.Label(row, text=text, bg=BOT_BUBBLE, fg=BOT_INK, justify="left",
                         wraplength=self._maxw() - 22, padx=11, pady=9,
                         font=_mf(11))
        label.pack(anchor="w")
        self._stream_row, self._stream_label = row, label
        self._to_bottom()

    def _drop_thinking(self):
        if self._thinking is not None:
            try:
                self._thinking.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._thinking = None

    def _drop_stream(self):
        row = getattr(self, "_stream_row", None)
        if row is not None:
            try:
                row.destroy()
            except Exception:  # noqa: BLE001
                pass
        self._stream_row = self._stream_label = None

    def clear_thinking(self):
        """Remove the progress line and any live reply bubble: the real reply follows."""
        self._drop_thinking()
        self._drop_stream()


class ChatPanel(tk.Toplevel):
    def __init__(self, master: "Orb"):
        super().__init__(master)
        _apply_window_icon(self)
        self.orb = master
        self.conv_id = "orb"
        self._has_convo = False
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        # No outline: the rounded region cut a 1px border into pieces. The shadow
        # window underneath (panel_shadow) draws the edge and the smooth corners.
        self.config(bg=P_BG, highlightthickness=0)
        self.W, self.H = 350, 520

        bar = tk.Frame(self, bg=P_BG, height=48)
        bar.pack(fill="x")
        _orb_avatar(bar, 24, bg=P_BG).pack(side="left", padx=(14, 8), pady=12)
        self.title_lbl = tk.Label(bar, text=self.orb.name, bg=P_BG, fg=CYAN,
                                  font=("Microsoft JhengHei", 12, "bold"))
        self.title_lbl.pack(side="left", padx=(0, 2))
        _icon_button(bar, "edit", self.rename, bg=P_BG, fg=SUB,
                     hover_fg=CYAN).pack(side="left")
        # 登入狀態指示只顯示是否可用，不顯示 email、姓名或使用者稱呼。
        self.login_lbl = Pill(bar, parent_bg=P_BG)
        self.login_lbl.config(text="未登入", fg="#A32D2D", fill="#FCEBEB")
        self.login_lbl.pack(side="left", padx=(6, 0))
        self.login_lbl.bind("<Button-1>", lambda e: self.orb._auth_gate())
        self.login_lbl.configure(cursor="hand2")
        self.voice_status_lbl = tk.Label(bar, text="", bg=P_BG, fg=SUB,
                                         font=("Microsoft JhengHei", 9))
        self.voice_status_lbl.pack(side="left", padx=(8, 0))
        _icon_button(bar, "close", self.hide, bg=P_BG, fg=SUB,
                     hover_fg=INK).pack(side="right", padx=(0, 10))
        # Full screen, at the owner's request: the 350x520 panel is cramped for
        # reading a long reply or working through a table.
        self._maximised = False
        self.maximise_btn = _icon_button(bar, "maximise", self.toggle_maximise,
                                         bg=P_BG, fg=SUB, hover_fg=CYAN)
        self.maximise_btn.pack(side="right")
        self.voice_btn = _icon_button(bar, "voice_on" if self.orb.voice else "voice_off",
                                      self.toggle_voice, bg=P_BG,
                                      fg=(CYAN if self.orb.voice else SUB), hover_fg=CYAN)
        self.voice_btn.pack(side="right")
        _icon_button(bar, "warn", self.orb.open_problem_report, bg=P_BG, fg=SUB,
                     hover_fg="#BA7517").pack(side="right")
        _icon_button(bar, "feedback", self.orb.open_feedback, bg=P_BG, fg=SUB,
                     hover_fg=CYAN).pack(side="right")
        tk.Frame(self, bg=DIVIDER, height=1).pack(fill="x", padx=14)

        # 底部輸入列先用 side="bottom" 固定 → 輸入框/送出/上傳一定看得到(不被訊息區擠掉)
        # 全部圓角:＋ 圓鈕、輸入框圓角膠囊、送出 圓角藍鈕(不再死板方塊)
        row = tk.Frame(self, bg=P_BG)
        row.pack(side="bottom", fill="x", padx=10, pady=10)
        RoundedButton(row, "＋", self.upload, bg=P_BAR, fg=CYAN, hover="#E3ECF8",
                      font=("Microsoft JhengHei", 15), width=40, height=40,
                      parent_bg=P_BG, radius=12).pack(side="left", padx=(0, 8))
        RoundedButton(row, "送出", self.send, bg="#1E6FE0", fg="white", hover="#1659B8",
                      font=("Microsoft JhengHei", 10, "bold"), width=64, height=40,
                      parent_bg=P_BG, radius=12).pack(side="right", padx=(8, 0))
        # The field is a rounded shape drawn on a Canvas with the Entry PLACED on
        # it (a child widget, not a canvas window item, whose caret got clipped).
        # Same radius as the two buttons beside it; no outline, the fill turns a
        # little bluer while it has focus.
        # caret 恆亮(insertofftime=0)確保一定被繪製;閃爍由我們『自己控制』——因為無邊框視窗
        # 會被 Tk 判為非作用中而抑制原生閃爍,所以用計時器把 caret 顏色在 亮青↔背景色 之間切換。
        pad = tk.Canvas(row, height=40, bg=P_BG, highlightthickness=0, bd=0, cursor="xterm")
        pad.pack(side="left", fill="x", expand=True)
        self._field = pad
        self._field_fill = P_BAR
        pad.bind("<Configure>", lambda e: self._draw_field())
        self.entry = _GrowingBox(pad, on_lines=self._field_lines, bg=P_BAR, fg=INK,
                                 font=_mf(12), insertbackground="#1E6FE0",
                                 insertwidth=2, insertontime=600, insertofftime=0)
        self.entry.place(x=12, y=8, relwidth=1.0, width=-24, height=24)
        # Shift+Enter starts a new line; Enter alone sends.
        self.entry.bind("<Shift-Return>", lambda e: None)
        # 注音輸入時:第一下 Enter 是輸入法選字,第二下才送出。曾改成一下就送,
        # 但半句話選完字就被送出、很容易誤觸(owner 2026-10-15),改回兩下。
        self.entry.bind("<Return>", lambda e: (self.send(), "break")[1])
        _edit_menu(self.entry)
        self.entry.bind("<Button-1>", lambda e: self._focus_entry())
        pad.bind("<Button-1>", lambda e: self._focus_entry())
        self._entry_focused = False
        self.entry.bind("<FocusIn>", lambda e: self._set_entry_focus(True))
        self.entry.bind("<FocusOut>", lambda e: self._set_entry_focus(False))
        self._caret_on = True
        self._blink_caret()

        # 圈選問: the circled screen area waits here until the next question.
        self._pending = []
        self._pending_row = tk.Frame(self, bg=P_BG)

        # 訊息區:Canvas 圓角泡泡(你的=藍泡泡靠右、小言=深色泡泡靠左、系統=低調文字)
        self.msgs = BubbleChat(self, P_BG)
        self.msgs.pack(side="top", fill="both", expand=True)
        self._install_resize_grips()
        self._add("sys", f"嗨，我是{self.orb.name}。跟我說一聲，我幫你做。")
        self.withdraw()
        # Files dragged from Explorer onto the panel are attached like the ＋ button's
        # (owner, 2026-11-09: 「把檔案拉到對話框就可以上傳」).
        from app.orb import file_drop

        self.after(400, lambda: file_drop.enable(self, self.attach_files))
        self.shadow = panel_shadow.PanelShadow(self, master, fill=P_BG)

    def add_capture(self, path, thumb):
        """A circled area was uploaded; show it above the input until it is sent."""
        self._pending.append({"name": os.path.basename(path), "path": path, "kind": "capture"})
        self._render_pending(thumb)

    _IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff")
    MAX_ATTACH = 10

    def attach_files(self, paths):
        """Files dropped on the panel or picked with ＋: uploaded, then held above the input
        and sent WITH the next message (names and paths in the attachment note). The ＋
        button used to upload and only say 「已上傳」: the next message did not carry the
        file, so 「幫我打特色」 was written about the street talked of before (2026-11-09)."""
        paths = [p for p in (paths or []) if p]
        folders = [p for p in paths if os.path.isdir(p)]
        files = [p for p in paths if os.path.isfile(p)][: self.MAX_ATTACH]
        if folders:
            self._add("sys", "資料夾不能直接附上，請把裡面的檔案拉進來，或直接跟我說資料夾在哪裡。")
        if not files:
            return
        try:
            self.show()
        except Exception:  # noqa: BLE001
            pass
        names = "、".join(os.path.basename(p) for p in files)
        self._add("sys", f"上傳中：{names}…")

        def work():
            done, failed = [], []
            for path in files:
                try:
                    r = _upload_file(path, self.conv_id)
                except Exception:  # noqa: BLE001
                    r = {"ok": False}
                if r.get("ok") and r.get("path"):
                    kind = "image" if str(r["path"]).lower().endswith(self._IMAGE_SUFFIXES) else "file"
                    done.append({"name": r.get("name") or os.path.basename(path), "path": r["path"],
                                 "kind": kind})
                else:
                    failed.append(f"{os.path.basename(path)}（{r.get('error') or '請確認小言已啟動'}）")
            self.after(0, lambda: self._attached(done, failed))

        threading.Thread(target=work, daemon=True).start()

    def _attached(self, done, failed):
        self._pending.extend(done)
        if done:
            self._render_pending()
            self._add("sys", "已附上：" + "、".join(d["name"] for d in done)
                      + "。直接說要我做什麼（例如：幫我整理重點、幫我寫物件特色），會跟著這句一起交給我。")
        if failed:
            self._add("sys", "上傳失敗：" + "、".join(failed))

    def _render_pending(self, thumb=None):
        row = self._pending_row
        for child in row.winfo_children():
            child.destroy()
        if not self._pending:
            row.pack_forget()
            return
        if thumb is not None:
            from PIL import ImageTk
            self._pending_thumb = ImageTk.PhotoImage(thumb)
        box = tk.Frame(row, bg=P_BAR)
        box.pack(side="left", padx=12, pady=(0, 2))
        if getattr(self, "_pending_thumb", None) is not None:
            tk.Label(box, image=self._pending_thumb, bg=P_BAR).pack(side="left", padx=(6, 6), pady=6)
        captures = [p for p in self._pending if p.get("kind") == "capture"]
        if len(captures) == len(self._pending):
            label = "已圈選畫面" if len(captures) == 1 else f"已圈選 {len(captures)} 塊畫面"
        else:
            shown = "、".join(p["name"] for p in self._pending if p.get("kind") != "capture")
            shown = shown if len(shown) <= 24 else shown[:23] + "…"
            label = f"已附上 {len(self._pending)} 個：{shown}"
        tk.Label(box, text=label + "，直接問我", bg=P_BAR, fg=INK,
                 font=("Microsoft JhengHei", 9)).pack(side="left")
        _icon_button(box, "close", self.clear_captures, bg=P_BAR, fg=SUB,
                     hover_fg=INK).pack(side="left", padx=(4, 4))
        row.pack(side="bottom", fill="x", before=self.msgs)

    def clear_captures(self):
        self._pending = []
        self._pending_thumb = None
        self._render_pending()

    def _show_pending_images(self):
        for item in list(self._pending):
            photo = _thumbnail(item.get("path")) if item.get("kind") != "file" else None
            if photo is not None:
                self.msgs.add_image(photo, "you")
            elif item.get("kind") == "file":
                self.msgs.add("附件：" + item["name"], "sys")

    def take_attachment_note(self):
        """The same note the web composer appends, so the agent reads what was attached."""
        if not self._pending:
            return ""
        lines = [f"- {item['name']}（{'檔案' if item.get('kind') == 'file' else '圖片'}，路徑：{item['path']}）"
                 for item in self._pending]
        only_captures = all(item.get("kind") == "capture" for item in self._pending)
        self.clear_captures()
        if only_captures:
            return ("\n\n（我圈選了以下畫面，請你用工具讀取這張圖片來回答：\n"
                    + "\n".join(lines) + "）")
        return ("\n\n（我上傳了以下檔案，請你用工具讀取它們來回答：\n"
                + "\n".join(lines) + "）")

    _FIELD_LINE_PX = 22          # fallback; the real line height comes from the box's font

    def _line_px(self):
        """One line of the box, measured: it depends on the display's scaling (the fixed
        22 px cut the fourth line in half on the owner's screen)."""
        try:
            return int(tkfont.Font(font=self.entry.cget("font")).metrics("linespace")) or                 self._FIELD_LINE_PX
        except Exception:  # noqa: BLE001
            return self._FIELD_LINE_PX

    def _field_lines(self, lines):
        """The box grew or shrank: the rounded field and the box follow (one line = 40 px)."""
        n = max(1, int(lines))
        box = max(24, n * self._line_px() + 4)
        try:
            self._field.configure(height=max(40, box + 16))
            self.entry.place_configure(height=box)
        except tk.TclError:
            return
        self._draw_field()

    def _draw_field(self):
        c = getattr(self, "_field", None)
        if c is None:
            return
        try:
            w = c.winfo_width()
            h = max(40, int(c.cget("height") or 40))
            c.delete("all")
            c.create_polygon(_round_rect_pts(0, 0, w, h, 12), smooth=True,
                             fill=self._field_fill, outline=self._field_fill)
        except tk.TclError:
            pass

    def _set_entry_focus(self, focused):
        self._entry_focused = focused
        self._field_fill = "#E8F0FC" if focused else P_BAR
        try:
            self.entry.configure(bg=self._field_fill)
        except tk.TclError:
            pass
        self._draw_field()

    def _add(self, tag, text):
        """把一則訊息加成圓角泡泡。bot 文字裡的網址自動轉成可點 chip。"""
        if tag in ("you", "bot"):
            self._has_convo = True
        if tag == "bot":
            self.msgs.add(text, "bot", chips=_links_of(text), name=self.orb.name)
        elif tag == "you":
            self.msgs.add(text, "you")
        else:
            self.msgs.add(text, "sys")

    def clear_onboarding_if_no_conversation(self):
        """After login succeeds, remove pre-login/onboarding system notices.

        System-only notices such as "not logged in" should not remain on screen
        as if they were still true.  Real user/bot conversation is preserved.
        """
        if self._has_convo:
            return
        try:
            self.msgs.clear()
            self._add("sys", f"嗨，我是{self.orb.name}。跟我說一聲，我幫你做。")
        except Exception:  # noqa: BLE001
            pass

    def load_history(self):
        """重啟後把之前的對話載回畫面(記憶感)。背景抓、主執行緒渲染,只做一次。"""
        if getattr(self, "_history_loaded", False):
            return
        self._history_loaded = True

        def work():
            # The brain may still be starting (the orb comes up first after a restart):
            # ask again for up to two minutes instead of showing an empty panel for good.
            msgs = None
            for wait in (0, 2, 3, 5, 5, 10, 10, 15, 15, 20, 20, 20):
                if wait:
                    time.sleep(wait)
                msgs = _get_history(self.conv_id)
                if msgs is not None:
                    break
            self.after(0, lambda: self._render_history(msgs or []))

        threading.Thread(target=work, daemon=True).start()

    def _render_history(self, msgs):
        if not msgs:
            return
        # The history arrives up to two minutes after start; a conversation begun in
        # the meantime is the one on screen, and clearing the panel for the old one
        # wiped the message just typed and its thinking bubble.
        if self._has_convo:
            return
        self.msgs.begin_batch()
        try:
            self._fill_history(msgs)
        finally:
            self.msgs.end_batch()

    def _fill_history(self, msgs):
        try:
            self.msgs.clear()                          # 清掉歡迎語,換成之前的對話
            self._has_convo = True
            self.msgs.add("— 以前的對話 —", "sys")
            for m in msgs:
                content = (m.get("content") or "").strip()
                if not content:
                    continue
                at = m.get("created_at") or None
                if m.get("role") == "user":
                    from app.agent import attachments as _attachments
                    said, files = _attachments.split(content)
                    self.msgs.add(said or "（附件）", "you", at=at)
                    for f in files:
                        photo = _thumbnail(f["path"]) if f["kind"] == "image" else None
                        if photo is not None:
                            self.msgs.add_image(photo, "you")
                        elif f["kind"] != "image":
                            self.msgs.add("附件：" + f["name"], "sys")
                else:
                    # 歷史訊息也還原產出檔案的下載點(真機 bug:重載後下載點消失);
                    # 下載連結畫進泡泡內文(可點藍字),與即時回覆一致
                    art_chips = _artifact_chips(m.get("artifacts") or [])
                    dl_links = [cu for cu in art_chips if "點此下載" in cu[0]]
                    other_art = [cu for cu in art_chips if cu not in dl_links]
                    content = _scrub_download_promise(content, bool(dl_links))
                    chips = _links_of(content) + other_art
                    self.msgs.add(content, "bot", chips=chips, name=self.orb.name,
                                  links=dl_links, at=at)
        except Exception:  # noqa: BLE001
            pass

    def apply_fresh_start(self, reply):
        """「把我們的對話清空」: the reply's meta says the conversation was started fresh
        (conversation_start_fresh) - the panel empties before the reply is shown; after an
        undo the panel is filled again from the history the server now gives back."""
        meta = (reply or {}).get("meta") if isinstance(reply, dict) else None
        action = str((meta or {}).get("start_fresh") or "")
        if action == "clear":
            try:
                self.msgs.clear()
                self._has_convo = False
            except Exception:  # noqa: BLE001
                pass
        elif action == "undo":
            def work():
                msgs = _get_history(self.conv_id)
                if msgs:
                    self.after(0, lambda: self._refill_history(msgs))

            threading.Thread(target=work, daemon=True).start()

    def _refill_history(self, msgs):
        self.msgs.begin_batch()
        try:
            self._fill_history(msgs)
        finally:
            self.msgs.end_batch()

    def refresh_name(self):
        """改名後:標題 + 歡迎語都連動(還沒對話才重寫歡迎語,有對話則保留歷史)。"""
        try:
            self.title_lbl.config(text=self.orb.name)
        except Exception:  # noqa: BLE001
            pass
        if not self._has_convo:
            try:
                self.msgs.clear()
                self._add("sys", f"嗨，我是{self.orb.name}。跟我說一聲，我幫你做。")
            except Exception:  # noqa: BLE001
                pass

    def render_blocks(self, reply):
        """把 /api/chat 的 content_blocks 收成一顆官網風格結構化卡片:
        heading→粗體標題、list/清單項→綠勾、段落→一般文字、來源/檔案→chip、下載→卡內藍字。"""
        blocks = reply.get("blocks") or []
        arts = reply.get("artifacts") or []
        if not blocks and not arts:
            self._add("bot", reply.get("display", ""))
            return
        self._has_convo = True
        lines, chips = blocks_to_lines(blocks, reply.get("display", ""))
        flat = "\n".join(v for _k, v in lines)
        art_chips = _artifact_chips(arts)
        dl_links = [cu for cu in art_chips if "點此下載" in cu[0]]   # 畫進卡片內的可點藍字
        other_art = [cu for cu in art_chips if cu not in dl_links]
        if dl_links:                                               # 去掉「我會給你下載」的空話
            lines = [(k, _scrub_download_promise(v, True)) for k, v in lines]
            lines = [(k, v) for k, v in lines if str(v).strip()]
        chips = _links_of(flat) + chips + other_art
        st = reply.get("status")
        if st:
            lines.append(("text", st))
        if not lines:
            lines = [("text", "（完成）")]
        self.msgs.add("", "bot", chips=chips, rich=lines, links=dl_links)

    def toggle_maximise(self):
        """Fill the screen, or go back to the small panel."""
        if self._maximised:
            self._maximised = False
            self.maximise_btn.configure(text=_icon("maximise")[0])
            self.W = getattr(self, "_small_w", self.W)
            self.H = getattr(self, "_small_h", self.H)
            geo = getattr(self, "_restore_geo", None)
            if geo:
                self.geometry(geo)
            else:
                self.geometry(f"{self.W}x{self.H}")
            self._reflow()
            return
        self._restore_geo = self.geometry()
        self._maximised = True
        self.maximise_btn.configure(text=_icon("restore")[0])
        # Fit the monitor this panel is actually on, minus that monitor's taskbar,
        # rather than a fixed guess about the primary screen.
        x, y, w, h = _work_area(self)
        # _maxw clamps bubble width to ChatPanel.W, so the panel's idea of its own
        # width has to follow, or a maximised panel keeps a 350px column.
        self._small_w, self._small_h = self.W, self.H
        self.W, self.H = w, h
        self.geometry(f"{w}x{h}+{x}+{y}")
        self._reflow()
        self._keep_orb_reachable()

    MIN_W, MIN_H = 300, 360

    def _install_resize_grips(self):
        """Let the user drag the panel to whatever size suits them.

        A borderless window gets no native resize border, so the owner could only
        take the one fixed full-screen size or the one fixed small size.  These are
        thin transparent-looking strips over the right edge, the bottom edge and the
        corner; dragging any of them resizes the panel and leaves it at that size.
        """
        edges = (("e", {"relx": 1.0, "x": -5, "y": 46, "width": 6,
                        "relheight": 1.0, "height": -46}, "sb_h_double_arrow"),
                 ("s", {"rely": 1.0, "y": -5, "height": 6,
                        "relwidth": 1.0, "width": -6}, "sb_v_double_arrow"),
                 ("se", {"relx": 1.0, "rely": 1.0, "x": -12, "y": -12,
                         "width": 12, "height": 12}, "size_nw_se"))
        self._grips = []
        for side, place, cursor in edges:
            g = tk.Frame(self, bg=P_BG, cursor=cursor)
            g.place(**place)
            g.bind("<Button-1>", lambda e, s=side: self._resize_start(e, s))
            g.bind("<B1-Motion>", self._resize_drag)
            g.bind("<ButtonRelease-1>", self._resize_end)
            self._grips.append(g)

    def _resize_start(self, event, side):
        self._rz = {"side": side,
                    "x": event.x_root, "y": event.y_root,
                    "w": self.winfo_width(), "h": self.winfo_height()}

    def _resize_drag(self, event):
        rz = getattr(self, "_rz", None)
        if not rz:
            return
        w, h = rz["w"], rz["h"]
        if "e" in rz["side"]:
            w = max(self.MIN_W, rz["w"] + event.x_root - rz["x"])
        if "s" in rz["side"]:
            h = max(self.MIN_H, rz["h"] + event.y_root - rz["y"])
        if (w, h) == (self.winfo_width(), self.winfo_height()):
            return
        # A size the user chose by hand is their size: stop calling it maximised so
        # the restore button does not snap it back to a geometry they left behind.
        if self._maximised:
            self._maximised = False
            self.maximise_btn.configure(text=_icon("maximise")[0])
        self.W, self.H = w, h
        self.geometry(f"{w}x{h}")
        self.update_idletasks()
        _round_corners(self, panel_shadow.REGION_DIAMETER)

    def _resize_end(self, _event=None):
        if getattr(self, "_rz", None) is None:
            return
        self._rz = None
        ChatPanel._clear_of_the_orb(self)
        self._restore_geo = self.geometry()
        self._reflow()
        ChatPanel._keep_orb_reachable(self)

    def _reflow(self):
        """Re-apply the window shape and re-wrap the bubbles after a size change.

        The panel is clipped to a rounded rectangle with SetWindowRgn, and that
        region is in pixels: resizing without rebuilding it leaves Windows cutting
        the window to its OLD rectangle, so maximising appeared to do nothing and
        the panel could not be restored either.
        """
        try:
            self.update_idletasks()
            _round_corners(self, panel_shadow.REGION_DIAMETER)
            self.msgs.relayout()
        except Exception:  # noqa: BLE001
            pass

    def rename(self):
        """命名對話框 — 非模態、掛在「球本體」上(面板收起時也不會卡死),不用 grab_set/wait_window。"""
        dlg = tk.Toplevel(self.orb)
        dlg.overrideredirect(True)
        dlg.attributes("-topmost", True)
        dlg.config(bg=P_LINE)
        W, H = 348, 326
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        x = min(max(self.orb._x + self.orb._size // 2 - W // 2, 12), sw - W - 12)
        y = min(max(self.orb._y - H - 12, 12), sh - H - 12)
        dlg.geometry(f"{W}x{H}+{x}+{y}")
        dlg.after(30, lambda: _round_corners(dlg, 18))
        dlg.focus_force()     # 圓角
        inner = tk.Frame(dlg, bg=P_BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        bar = tk.Frame(inner, bg=P_BAR, height=42)
        bar.pack(fill="x")
        _orb_avatar(bar, 22).pack(side="left", padx=(14, 7), pady=10)
        tk.Label(bar, text="命名與稱呼", bg=P_BAR, fg=CYAN,
                 font=("Microsoft JhengHei", 12, "bold")).pack(side="left", pady=9)
        _make_draggable(dlg, bar)
        def _close_market():
            self._skill_market_dialog = None
            dlg.destroy()

        tk.Button(bar, text="✕", bg=P_BAR, fg=SUB, bd=0, activebackground=P_LINE,
                  activeforeground="white", font=("Segoe UI", 11), cursor="hand2",
                  command=_close_market).pack(side="right", padx=10)
        dlg.bind("<Escape>", lambda e: _close_market())
        dlg.protocol("WM_DELETE_WINDOW", _close_market)
        # 小言的名字
        tk.Label(inner, text="小言的名字（例如 小安）", bg=P_BG, fg=SUB,
                 font=("Microsoft JhengHei", 10), wraplength=W - 36,
                 justify="left").pack(anchor="w", padx=18, pady=(14, 5))
        ent = tk.Entry(inner, bg=P_BAR, fg=INK, bd=0, relief="flat",
                       font=("Microsoft JhengHei", 13), insertbackground=CYAN,
                       highlightthickness=1, highlightbackground=P_LINE, highlightcolor=CYAN)
        ent.pack(fill="x", padx=18, ipady=6, ipadx=8)
        ent.insert(0, self.orb.name)
        # 小言怎麼稱呼你
        tk.Label(inner, text="小言怎麼稱呼你（例如 老闆、店長；空白＝不稱呼）", bg=P_BG, fg=SUB,
                 font=("Microsoft JhengHei", 10), wraplength=W - 36,
                 justify="left").pack(anchor="w", padx=18, pady=(14, 5))
        ent2 = tk.Entry(inner, bg=P_BAR, fg=INK, bd=0, relief="flat",
                        font=("Microsoft JhengHei", 13), insertbackground=CYAN,
                        highlightthickness=1, highlightbackground=P_LINE, highlightcolor=CYAN)
        ent2.pack(fill="x", padx=18, ipady=6, ipadx=8)
        ent2.insert(0, self.orb._user_title or "")

        def apply():
            n = ent.get().strip()
            if n:
                self.orb.set_name(n[:16])
                self.refresh_name()
            self.orb.set_user_title(ent2.get().strip()[:40])   # 空白=不稱呼,也能存
            dlg.destroy()

        ent.bind("<Return>", lambda e: ent2.focus_set())
        ent2.bind("<Return>", lambda e: apply())
        ent.bind("<Escape>", lambda e: dlg.destroy())
        ent2.bind("<Escape>", lambda e: dlg.destroy())
        row = tk.Frame(inner, bg=P_BG)
        row.pack(fill="x", padx=18, pady=16)
        tk.Button(row, text="取消", command=dlg.destroy, bg=P_BAR, fg=SUB, bd=0,
                  activebackground=P_LINE, activeforeground="white", cursor="hand2",
                  font=("Microsoft JhengHei", 10)).pack(side="right", padx=(8, 0), ipadx=12, ipady=5)
        tk.Button(row, text="確定", command=apply, bg="#1E6FE0", fg="white", bd=0,
                  activebackground="#1659B8", activeforeground="white", cursor="hand2",
                  font=("Microsoft JhengHei", 10, "bold")).pack(side="right", ipadx=16, ipady=5)
        dlg.after(60, lambda: (dlg.lift(), ent.focus_force(), ent.select_range(0, "end")))

    def toggle_voice(self):
        self.orb.voice = not self.orb.voice
        voice_out.set_enabled(self.orb.voice)
        _post_voice_reply(self.orb.voice)
        self.voice_btn.config(text=_icon("voice_on" if self.orb.voice else "voice_off")[0],
                              fg=CYAN if self.orb.voice else SUB)
        if self.orb.voice:
            self.orb._voice_status("語音回覆開啟")
        else:
            self.orb._voice_status("語音回覆關閉")
        self.orb._save_state()

    def upload(self):
        from tkinter import filedialog
        paths = filedialog.askopenfilenames(parent=self,
                                            title="選擇要給小言的檔案（也可以直接把檔案拉進對話框）")
        if paths:
            self.attach_files(list(paths))

    def send(self):
        text = self.entry.get().strip()
        if not text:
            return
        try:
            self.orb._mark_notices_read()       # typing in the panel: what it shows was seen
        except Exception:  # noqa: BLE001
            pass
        if not self.orb._authed:            # 還沒準備好 → 擋下,照實說差哪一步
            self.entry.delete(0, "end")
            if not getattr(self.orb, "_login_prompted", False):
                self.orb._login_prompted = True
                self._add("sys", self.orb.missing_step_text())
            self.orb._auth_gate()
            return
        self.entry.delete(0, "end")
        voice = getattr(self.orb, "_native_voice", None)
        try:
            if voice is not None and voice.standby_cannot_hear_name():
                # Resting with no recogniser on this computer, the name cannot wake
                # 小言 (nothing is uploaded while resting); the status says typing
                # does, so it does.
                voice.leave_standby()
        except Exception:  # noqa: BLE001
            pass
        if _is_voice_diagnostic_bundle_question(text):
            self._add("you", text)
            self.orb._answer_off_tk_thread(self.orb.voice_diagnostic_bundle_text,
                                           speak=bool(self.orb.voice), capture_mode="typed")
            return
        if _is_runtime_diagnostic_bundle_question(text):
            self._add("you", text)
            self.orb._answer_off_tk_thread(self.orb.runtime_diagnostic_bundle_text,
                                           speak=bool(self.orb.voice), capture_mode="typed")
            return
        if _is_mic_status_question(text):
            self._add("you", text)
            msg = self.orb.mic_status_text()
            self._add("bot", msg)
            if self.orb.voice:
                _speak_with_latency(msg, capture_mode="typed")
            return
        local_reply = _local_voice_reply(text, self.orb.name)
        if local_reply:
            self._add("you", text)
            self._add("bot", local_reply)
            _record_exchange(self.conv_id, ("user", text), ("assistant", local_reply))
            if self.orb.voice:
                _speak_with_latency(local_reply, capture_mode="typed")
            return
        if self.orb._busy:                  # 任務進行中 → 走中斷通道,不排隊、不再開一輪(§1/§2)
            self._add("you", text)
            # No acknowledgement and no new turn yet: that would give up the running
            # request's answer before the server has said whether this sentence
            # stops it. _after_interrupt decides, and a follow-up turn acknowledges.
            self.orb.interrupt_task(text, "text")
            return
        self._send_text(text)

    def add_thinking(self, text):
        """加『思考中…』佔位(泡泡區的獨立一則,回覆到了就整則移除,不會吃到真訊息)。"""
        self.msgs.set_thinking(text)

    def show_stream(self, text):
        """The reply as it is being written (replaced by the final reply)."""
        self.msgs.set_streaming(text)

    def clear_thinking(self):
        self.msgs.clear_thinking()

    def _send_text(self, text, *, display=True):
        if display:
            self._add("you", text)
        self._show_pending_images()
        note = self.take_attachment_note()
        seq = self.orb.begin_command_feedback(text, source="text")
        self.orb._request_inflight_seq = seq
        self.add_thinking(_thinking_text(self.orb.name, text))
        self.orb.set_busy(True)

        def work():
            def on_progress(message: str) -> None:
                self.after(
                    0,
                    lambda m=message: (
                        self.add_thinking(m)
                        if self.orb.is_latest_voice_turn(seq)
                        else None
                    ),
                )

            def on_stream_text(streamed: str) -> None:
                self.after(
                    0,
                    lambda t=streamed: (
                        self.show_stream(t)
                        if self.orb.is_latest_voice_turn(seq)
                        else None
                    ),
                )

            turn_key = uuid.uuid4().hex

            def on_speak_preview(sentence: str) -> None:
                if self.orb.voice and self.orb.is_latest_voice_turn(seq) and not self.orb._interrupted:
                    _speak_early(sentence, turn_key, capture_mode="typed")

            reply = _post_chat_stream(
                text + note,
                self.conv_id,
                client_mode="fast",
                on_progress=on_progress,
                on_stream_text=on_stream_text,
                on_speak_preview=on_speak_preview,
            )
            self.after(0, lambda: self._reply(reply, seq))

        threading.Thread(target=work, daemon=True).start()

    def _reply(self, reply, seq=None):
        """Show the answer; its request row is forgotten only after that (a failure to show
        hands it to the poller, which shows it plainly)."""
        try:
            ChatPanel._reply_now(self, reply, seq)
        except Exception:
            _release_request(reply)
            raise
        note_request_handled(reply)

    def _reply_now(self, reply, seq=None):
        latest = self.orb.is_latest_voice_turn(seq)
        owns_request = Orb.finish_request_turn(self.orb, seq)
        if not latest or not owns_request:
            if owns_request:
                self.clear_thinking()
                if self.orb._interrupted:
                    self.orb._interrupted = False
                    self.orb._run_pending_followup()
            return
        if latest:
            self.clear_thinking()
            status = str((reply or {}).get("status") or "").lower() if isinstance(reply, dict) else ""
            self.orb._voice_status(_voice_status_for("failed" if status == "failed" else "done"))
        if self.orb._interrupted:           # 已被插話停掉:別再渲染舊回覆(免得又出現一次「停下來」)
            self.orb._interrupted = False
            self.orb._run_pending_followup()
            return
        if latest:
            self.apply_fresh_start(reply)
        self.render_blocks(reply)
        if latest:
            Orb._apply_product_update_action(self.orb, reply)
            Orb._apply_voice_control_action(self.orb, reply)
        if self.orb.voice and latest:
            early = bool((reply or {}).get("spoken_preview")) if isinstance(reply, dict) else False
            spoken = _remaining_spoken_text(reply) if early else _spoken_reply_text(reply)
            if spoken:
                _speak_with_latency(
                    spoken,
                    capture_mode="typed",
                    request_id=(reply or {}).get("request_id", ""),
                    reply_id=(reply or {}).get("reply_id", ""),
                    after_current=early,
                )
        if latest:
            self.orb._run_pending_followup()

    def place_near_orb(self):
        # A maximised panel stays where it is: this runs on every show() and would
        # otherwise pull it back beside the ball at the next open.
        if getattr(self, "_maximised", False):
            self._reflow()
            self._keep_orb_reachable()
            return
        sz = self.orb._size
        ox, oy = self.orb._x, self.orb._y
        # On the orb's own monitor (and above its taskbar), not the primary one.
        work = _monitor_rect(self, ox + sz / 2, oy + sz / 2, work=True)
        x, y = _panel_spot((ox, oy, sz), work, self.W, self.H)
        self.geometry(f"{self.W}x{self.H}+{x}+{y}")
        self._keep_orb_reachable()

    def _clear_of_the_orb(self):
        """A panel enlarged by hand grew over the ball, which then sat under the messages
        (owner, 2026-11-10: 「我把文字框放大 會遮擋到小言球」). At its new size it goes back
        beside the ball; a panel that is not over the ball stays where it was put."""
        try:
            sz, ox, oy = self.orb._size, self.orb._x, self.orb._y
            x, y, w, h = self.winfo_x(), self.winfo_y(), self.winfo_width(), self.winfo_height()
        except Exception:  # noqa: BLE001 - a test double without a real window
            return
        if min(x + w, ox + sz) <= max(x, ox) or min(y + h, oy + sz) <= max(y, oy):
            return
        self.place_near_orb()

    def _keep_orb_reachable(self):
        """The ball stays above its own panel, so it can always be dragged.

        On a laptop a full-size, maximised or hand-enlarged panel can still cover the
        ball, and the panel was raised last: the ball could not be grabbed (owner,
        2026-10-15)."""
        try:
            self.orb.lift()
        except Exception:  # noqa: BLE001 - hidden in the tray, or a test double
            pass

    def _blink_caret(self):
        """自己控制 caret 閃爍:聚焦時每 ~0.5 秒把 caret 顏色在 亮青↔背景色 之間切換,
        看起來就是會閃的游標(繞過無邊框視窗被 Tk 抑制的原生閃爍);沒聚焦就藏起來。"""
        try:
            if getattr(self, "_entry_focused", False):
                self._caret_on = not self._caret_on
                self.entry.config(insertbackground=("#1E6FE0" if self._caret_on
                                                     else self._field_fill))
            else:
                self.entry.config(insertbackground=self._field_fill)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.after(530, self._blink_caret)
        except Exception:  # noqa: BLE001
            pass

    def _make_activatable(self):
        """把面板本身的頂層視窗改成可啟動(清掉繼承自浮球的 NO_ACTIVATE/tool-window),
        否則它拿不到 OS 鍵盤焦點 → 游標不顯示。只需做一次,但重複做也安全。"""
        try:
            if hostos.is_mac():
                return
            hwnd = layered.root_hwnd(self)
            if hwnd:
                layered.make_activatable(hwnd)
        except Exception:  # noqa: BLE001
            pass

    def _focus_entry(self):
        """搶到 OS 前景焦點再把游標放進輸入框。浮球是不搶焦點的 layered 小工具,面板要先
        被設成可啟動視窗(_make_activatable)+ AttachThreadInput 搶前景,游標才會顯示、能打字。"""
        try:
            self._make_activatable()       # 讓面板『可以』被點選聚焦(清 NO_ACTIVATE),但不主動搶
            # 完全被動:只放 Tk 層級的焦點到輸入框(focus_set 溫和,不像 focus_force / AttachThreadInput
            # 會奪取 OS 前景)。這樣小言絕不會把焦點從你正在打字的視窗搶走 —— 開著小言也能正常打字。
            # 代價:游標偶爾要點一下輸入框才出現,但不干擾你在別處打字,值得。
            self.entry.focus_set()
            self.entry.icursor("end")
        except Exception:  # noqa: BLE001
            pass

    def show(self):
        # The owner opened the panel: the notices in it were seen (an explicit event).
        try:
            self.orb._mark_notices_read()
        except Exception:  # noqa: BLE001
            pass
        self.place_near_orb()
        self.deiconify()
        self.lift()
        self._keep_orb_reachable()
        # 顯示後隔一拍搶焦點(等視窗實體化),游標才會在輸入框閃爍
        self.after(60, self._focus_entry)
        self.after(30, lambda: _round_corners(self, panel_shadow.REGION_DIAMETER))   # 圓角(等視窗實體化後套用)

    def show_without_focus(self):
        """Open next to the ball, in front, without taking the keyboard: what the owner is
        typing elsewhere stays there (a reminder must not land their keys in 小言's box)."""
        before = _foreground_window()
        self.place_near_orb()
        self.deiconify()
        self.lift()
        self._keep_orb_reachable()
        self.after(30, lambda: _round_corners(self, panel_shadow.REGION_DIAMETER))
        try:
            self.update_idletasks()
        except Exception:  # noqa: BLE001
            pass
        if before and _foreground_window() != before:
            _give_foreground_back(before)

    def hide(self):
        self.withdraw()

    def toggle(self):
        self.hide() if self.state() != "withdrawn" else self.show()

    def set_login_status(self, logged_in, who=""):
        """在標題列顯示登入狀態；不把 email、姓名或使用者稱呼露出來。"""
        try:
            if logged_in:
                self.login_lbl.config(text="已登入", fg="#0F6E56", fill="#E1F5EE")
            else:
                self.login_lbl.config(text="未登入・點此登入", fg="#A32D2D", fill="#FCEBEB")
        except Exception:  # noqa: BLE001
            pass

    def set_voice_status(self, label):
        """Show voice readiness without replacing the orb name in the title."""
        try:
            text = (label or "").strip()
            if text:
                self.voice_status_lbl.config(text=text[:18], fg=CYAN)
            else:
                self.voice_status_lbl.config(text="", fg=SUB)
        except Exception:  # noqa: BLE001
            pass


class _HudFrameWorker:
    """Draws HUD frames off the Tk thread. Only the newest request is drawn and
    only the newest result is kept; a LiveOrb is only ever used from here."""

    def __init__(self):
        self._lock = threading.Lock()
        self._job = None
        self._result = None
        self._wake = threading.Event()
        threading.Thread(target=self._run, name="orb-hud-frames", daemon=True).start()

    def submit(self, live, pose, level, state, ripples):
        with self._lock:
            self._job = (live, pose.copy(), level, state, tuple(ripples))
        self._wake.set()

    def take(self):
        with self._lock:
            result, self._result = self._result, None
        return result

    def _run(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            with self._lock:
                job, self._job = self._job, None
            if job is None:
                continue
            live, pose, level, state, ripples = job
            try:
                bgra = layered.premultiplied_bgra(live.frame(pose, level, state, ripples))
            except Exception:  # noqa: BLE001 - a bad frame must not end the animation
                continue
            with self._lock:
                self._result = (live, bgra)


class Orb(tk.Tk):
    def __init__(self):
        super().__init__()
        self._previous_crash = problem_reporting.begin_run()
        self._problem_prompted = set()
        self._update_prompted_version = ""
        self._update_checking = False
        self._update_next_allowed_at = 0.0
        self._update_events = queue.Queue()
        self._update_dialog = None
        self._update_download_active = False
        self._update_auto_install_requested = False
        _apply_window_icon(self)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.geometry(f"{ORB}x{ORB}+0+0")
        self.update_idletasks()
        # 渲染後端:Windows 用 Win32 layered window;macOS 用透明 Tk + PIL 影像。
        self._mac = hostos.is_mac()
        self._mac_render = None
        if self._mac:
            from app.orb import mac_render
            self.hwnd = 0
            self._mac_render = mac_render.MacOrbRender(self)
            self._photos = None            # 脈動幀(ImageTk),主執行緒建立
            self._rest_photo = None
        else:
            self.hwnd = layered.root_hwnd(self)
            layered.make_layered(self.hwnd)

        st = self._load_state()
        self._tint = render.set_tint(st.get("tint"))    # before any frame is drawn
        self._text_size = set_text_size(st.get("text_size"))   # before any message is drawn
        self.name = st["name"]
        self.voice = st["voice"]
        voice_out.set_enabled(self.voice)
        _post_voice_reply(self.voice)
        _connect_voice_to_server()
        self._voice_standby = st["voice_standby"]
        # First run asks once whether to record a voiceprint; skipping is remembered.
        self._voiceprint_offered = bool(st.get("voiceprint_offered", False))
        self._voiceprint_setup = None
        self._remote_control = st["remote_control"]   # 手機遙控中繼(登入官網後在背景輪詢)
        self._relay = None
        self._native_voice = None
        self._voice_active = False
        self._voice_level = 0.0
        self._voice_level_until = 0.0
        self._vthink = None
        self._authed = False         # 登入+可用(方案/試用)+已設金鑰 → 才啟用對話/語音
        self._onboard = None
        self._key_notice_shown = False
        self._login_prompted = False
        self._voice_status_label = ""
        self._user_title = ""        # 小言怎麼稱呼你(由 _fetch_server_name 載入)
        self._mode = "normal"
        self._busy = False
        self._interrupted = False     # 進行中的任務被插話停掉 → 舊回覆別再渲染
        self._pending_followup = None  # 更正/重定向:等舊任務停了再跑這句
        self._voice_turn_seq = 0       # newer commands invalidate older spoken replies
        self._request_inflight_seq = 0  # only the owning request may complete/render
        self._voice_latency_turns = {}
        self._last_voice_input_key = ""
        self._last_voice_input_at = 0.0
        self._sys_state = "idle"
        self._idx = 0
        self._acc = 0.0
        self._bgra = None
        self._rest_bgra = None
        self._rest_dirty = True
        # The HUD orb (Windows): drawn live while something happens, a prerendered
        # rest loop otherwise. Speech level comes from the speakers' peak meter.
        self._live = None
        self._idle_bgra = []
        self._pose = render.Pose()
        self._orb_state = render.IDLE
        self._returning = True          # ease onto the rest loop once it exists
        self._return_index = None
        self._level = render.Smoother()
        self._ripples = render.Ripples()
        self._anim_last = time.monotonic()
        self._out_level = output_meter.OutputLevel()
        self._hud_worker = _HudFrameWorker()
        self._hidden = False
        self._size_name = "small"
        self._size = ORB
        self._press = None
        self._moved = False
        self._place(st["x"], st["y"])
        self._dock_side = None           # "left" / "right" while tucked into a screen edge
        self._dock_out = True            # currently slid out (fully visible)
        self._dock_hover = False
        self._dock_hide_at = 0.0
        self._dock_anim = None
        if st.get("docked") and not self._mac:
            self.after(400, lambda side=st["docked"]: self.dock(side))
        self.bind("<Enter>", self._dock_enter, add="+")
        self.bind("<Leave>", self._dock_leave, add="+")

        # 待命幀(靜止)立即顯示;活躍脈動幀在背景執行緒預渲染
        if self._mac:
            self._rest_photo = self._mac_render.to_photo(render.render_rest(self._size))
            self._mac_render.show(self._rest_photo)
        else:
            self._live = render.LiveOrb(self._size, self._live_ss(self._size))
            self._rest_bgra = layered.premultiplied_bgra(self._live.frame(self._pose))
            self._out_level.watch(voice_out.echo_guard_active)
        threading.Thread(target=self._prerender, daemon=True).start()

        self.bind("<ButtonPress-1>", self._press_)
        self.bind("<B1-Motion>", self._drag_)
        self.bind("<ButtonRelease-1>", self._release_)
        self.bind("<Button-3>", self._menu)
        if self._mac_render:               # Label 蓋住視窗,把同樣的事件也綁到它上面
            self._mac_render.bind_drag({
                "<ButtonPress-1>": self._press_, "<B1-Motion>": self._drag_,
                "<ButtonRelease-1>": self._release_, "<Button-3>": self._menu})

        first_run = not os.path.exists(_STATE_FILE)
        self.panel = ChatPanel(self)
        if self._voice_standby:
            self._voice_status("語音待啟動")
        else:
            self._voice_status("語音常駐關閉")
        self.set_mode(st["mode"], save=False)
        # Loaded BEFORE the first save: saved first, they were written out empty at every
        # start, and a ball ended before its next save lost them.
        self._seen_notifications = set(st.get("seen_notifications") or [])
        # Shown in the panel and not yet opened by the owner - kept across a restart of the
        # ball (integrated acceptance, 2026-12-08: a notice shown by the ball before it
        # restarted was never marked read, the new ball had nothing to mark).
        self._shown_unread_notifications: set = set(st.get("shown_unread_notifications") or [])
        self._save_state()
        self._animate()
        self._unacked_notifications: set = set()     # shown, the receipt not yet taken by the server
        self._lost_poll_n = 0
        self._instance_ipc_stop = threading.Event()
        self._instance_ipc_sock = None
        self._backend_reconcile_requested = False
        self.after(1500, self._poll_status)
        self.after(1800, self._fetch_server_name)   # adopt the name the agent persona uses
        self.after(2200, self._prewarm_voice_output)
        self.after(2500, self._prime_notifications)
        self.after(5200, self._offer_previous_problem)
        self.after(30000, self._check_pending_problem_reports)
        self.after(30000, self._voice_watchdog)     # 放整晚後語音死掉 → 自動重啟
        # Startup checks are silent when already current; only a real update
        # should interrupt the user. The tray's explicit action uses force=True.
        self.after(4500, self._check_update)
        self.after(30 * 60 * 1000, self._schedule_update_check)
        self.after(100, self._poll_update_events)
        self._start_tray()
        # Windows asking the ball to close (Alt+F4, another program) ends it the one way,
        # with its reason written down - Tk's default destroyed the window silently.
        self.protocol("WM_DELETE_WINDOW", lambda: self._quit("window_closed"))
        # 開機授權關卡:強制登入(沒買會員=免費會員,推廣期免費到官網給的 free_until)+ 自備 Gemini 金鑰(BYOK)。
        # 過關才啟用語音;沒過關 _on_voice_text/send 也會先擋。
        self.after(700, self._auth_gate)

    def _prewarm_voice_output(self):
        """Warm common TTS replies in the background so first acknowledgements speak faster."""
        if not self.voice:
            return
        threading.Thread(target=voice_out.prewarm_common_phrases,
                         args=(self._voice_prewarm_phrases(),), daemon=True).start()

    def report_callback_exception(self, exc_type, exc_value, exc_traceback):
        """Record a privacy-safe callback failure before Tk handles it."""
        problem_reporting.record_crash(exc_value)
        exit_log.error("tk callback", exc_type, exc_value, exc_traceback)
        super().report_callback_exception(exc_type, exc_value, exc_traceback)

    def _voice_prewarm_phrases(self):
        title = (self._user_title or "").strip()
        if not title:
            return ()
        return (
            _with_user_title(title, "收到，我來處理。"),
            _with_user_title(title, "收到，我現在查資料，結果會放在畫面上。"),
            _with_user_title(title, "收到，我現在查天氣，結果會放在畫面上。"),
            _with_user_title(title, "收到，我現在幫您截圖。"),
            _with_user_title(title, "收到，我先停止目前動作。"),
            _with_user_title(title, "收到，我現在整理檔案，完成後放在對話裡。"),
            _with_user_title(title, "收到，我現在操作電腦，需要確認會先問你。"),
            _with_user_title(title, "好的，我現在幫您打開YouTube。"),
            _with_user_title(title, "好的，我現在幫您播放音樂。"),
        )

    # ── 授權關卡:強制登入(免費會員,推廣期免費) + 自備 Gemini 金鑰(BYOK) ──
    def _auth_gate(self):
        """開機檢查:登入 + 方案可用 + 已設金鑰。登入一次就一直用(有 token 即放行,網路不通離線寬限)。"""
        def work():
            r = auth.fetch_me()
            if r.get("ok"):
                me = r["user"]
                logged_in, can_use = True, bool(me.get("can_use", True))
            elif r.get("offline"):          # 有 token 但連不到官網 → 放行,不強迫重登
                me, logged_in, can_use = r.get("user") or {}, True, True
            else:                            # 沒 token / token 失效 → 要登入
                me, logged_in, can_use = {}, False, False
            has_key = auth.has_key()
            self.after(0, lambda: self._auth_result(logged_in, can_use, has_key, me))
        threading.Thread(target=work, daemon=True).start()

    def missing_step_text(self) -> str:
        """What is still missing before 小言 can answer, in one sentence. A member who was
        logged in but had no key was told 「需要先登入」 (2026-10-22)."""
        logged_in, can_use, has_key = getattr(self, "_gate_state", (False, False, False))
        if not logged_in:
            return f"需要先登入才能使用小言。我幫你開登入視窗——登入會員帳號後就能開始（{FREE_PERIOD_NOTE}）。"
        if not can_use:
            return "你的帳號目前的方案不能使用小言，詳情在剛打開的視窗裡。"
        if not has_key:
            return "還差最後一步：貼上 AI 金鑰就能開始。設定視窗已經幫你打開，裡面有教你怎麼拿。"
        return "小言正在準備，請等幾秒再說一次。"

    def _auth_result(self, logged_in, can_use, has_key, me):
        self._gate_state = (bool(logged_in), bool(can_use), bool(has_key))
        if logged_in and can_use and has_key:
            self._on_authed(me)
        else:
            try:
                self.panel.set_login_status(bool(logged_in),
                                            (me or {}).get("email", "") if logged_in else "")
            except Exception:  # noqa: BLE001
                pass
            if not logged_in and not getattr(self, "_login_prompted", False):
                self._login_prompted = True
                try:
                    self.panel._add("sys", "目前尚未登入，無法使用小言。請先登入會員帳號"
                                           f"（{FREE_PERIOD_NOTE}）。登入視窗已幫你開啟。")
                except Exception:  # noqa: BLE001
                    pass
            self._show_onboarding(logged_in, can_use, has_key, me)

    def _on_authed(self, me=None):
        """過關:啟用對話/語音;收掉 onboarding;試用快到期就提醒。

        強制登入(會員制):沒有有效登入 token 一律不放行——這是唯一設 _authed=True 的地方,
        在此把關,任何路徑都無法用「只有金鑰、沒登入」解鎖。"""
        if not auth.stored_token():
            self._authed = False
            try:
                self.panel.set_login_status(False)
            except Exception:  # noqa: BLE001
                pass
            return
        self._authed = True
        self._login_prompted = False
        try:
            who = (me or {}).get("email") or (me or {}).get("name") or ""
            self.panel.set_login_status(True, who)
            self.panel.clear_onboarding_if_no_conversation()
        except Exception:  # noqa: BLE001
            pass
        if self._onboard is not None:
            try:
                self._onboard.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._onboard = None
        # 會員/試用狀態提醒(沒付費要提醒付費;到期日以官網為準)
        try:
            self._membership_notice(me or {})
        except Exception:  # noqa: BLE001
            pass
        if not self._key_notice_shown:
            self._key_notice_shown = True
            try:
                self.panel._add("sys", "準備好了，直接打字或用說的就行。")
            except Exception:  # noqa: BLE001
                pass
        if self._voice_standby:
            self._start_native_voice()
        else:
            self._voice_status("語音常駐關閉")
        self.after(3000, self._offer_voiceprint_setup)
        self._start_relay()                       # 手機遙控中繼:登入後在背景輪詢官網佇列
        try:
            self.panel.load_history()             # 重啟後把之前的對話載回畫面(記憶感)
        except Exception:  # noqa: BLE001
            pass
        self.after(4000, self._check_update)      # 進來後查一次有沒有新版(問過再更新)

    def _start_relay(self):
        """啟動手機遙控中繼(在球程序內背景輪詢)。登入官網 + 開啟遙控才跑;失敗安靜退避。
        遠端指令走本機大腦 source=remote → 高風險(發布/刪除/付款)一律被擋(router 閘)。"""
        if not self._remote_control:
            return
        try:
            if self._relay is None:
                from app.orb.relay_client import RelayClient
                self._relay = RelayClient(
                    site=auth.SITE, brain=BACKEND,
                    get_token=auth.stored_token,
                    enabled=lambda: bool(self._remote_control and self._authed))
            self._relay.start()
        except Exception:  # noqa: BLE001 — 中繼起不來不影響球本體
            pass

    def _membership_notice(self, me):
        """在對話區顯示會員/試用狀態:試用剩幾天、到期日、需付費提醒(沒付費會提醒)。"""
        if not me:
            return
        exp = _member_expiry(me)
        if me.get("is_trial") and me.get("free_until"):
            # 推廣期(2026-10-15):免費用到 free_until 當天,隔天起收費。
            left = me.get("trial_days_left")
            until = _zh_date(me["free_until"])
            if isinstance(left, int) and left <= 7:
                self.panel._add("sys", f"免費使用到 {until} 為止（還剩 {left} 天），之後需付費才能繼續使用。"
                                       "在球上按右鍵→「會員／方案」可前往付款升級。")
            else:
                self.panel._add("sys", f"推廣期間免費使用至 {until}。")
        elif me.get("is_trial"):
            left = me.get("trial_days_left")
            if isinstance(left, int):
                if left <= 7:
                    self.panel._add("sys", f"免費試用還剩 {left} 天，到期後需付費才能繼續使用。"
                                           "在球上按右鍵→「會員／方案」可前往付款升級。")
                else:
                    self.panel._add("sys", f"免費試用還有 {left} 天。")
        elif exp:
            self.panel._add("sys", f"會員有效至 {exp}。續費前記得處理,以免中斷。")

    def _show_onboarding(self, logged_in, can_use, has_key, me):
        if self._onboard is not None:
            return
        self._onboard = Onboarding(self, logged_in, can_use, has_key, me)

    @staticmethod
    def _ver_tuple(v: str) -> tuple:
        """'0.0.2' → (0,0,2);非數字段忽略。用來判斷『真的比較新』。"""
        out = []
        for seg in (v or "").strip().split("."):
            digits = "".join(ch for ch in seg if ch.isdigit())
            out.append(int(digits) if digits else 0)
        return tuple(out or [0])

    def _schedule_update_check(self):
        self._check_update()
        self.after(30 * 60 * 1000, self._schedule_update_check)

    def _post_update_event(self, kind: str, **payload) -> None:
        """Move update results from worker threads to Tk's main thread."""
        self._update_events.put((kind, payload))

    def _poll_update_events(self) -> None:
        try:
            while True:
                kind, payload = self._update_events.get_nowait()
                if kind == "check_done":
                    self._handle_update_check_result(**payload)
                elif kind == "progress":
                    message = str(payload.get("message") or "").strip()
                    if message:
                        self.panel._add("sys", message)
                elif kind == "download_done":
                    self._handle_update_download_result(payload.get("result") or {})
        except queue.Empty:
            pass
        finally:
            try:
                self.after(100, self._poll_update_events)
            except tk.TclError:
                pass

    def _handle_update_check_result(self, *, force: bool, info: dict, plan: dict) -> None:
        from app import RELEASE_VERSION

        self._update_checking = False
        latest = str(plan.get("version") or info.get("version") or "").strip()
        if plan.get("can_install") and latest:
            if self._update_auto_install_requested:
                self._update_auto_install_requested = False
                self._start_update_download(info, latest)
                return
            if force or latest != self._update_prompted_version:
                try:
                    self.panel._add("sys", f"有新版 {latest}（你現在是 {RELEASE_VERSION}）。按「立即更新」我就自己裝好。")
                except Exception:  # noqa: BLE001
                    pass
                self._prompt_update(latest, info)
            return
        self._update_auto_install_requested = False
        if not force:
            return
        if plan.get("stage") == "already_current":
            # 「最新版本 0.1.30」 on its own reads as 「it just told me the version」.
            # Say that a check happened, and against what.
            self.panel._add(
                "sys",
                f"已經向官網確認過了：你現在的 {RELEASE_VERSION} 就是最新版，沒有新的可以裝。")
            return
        reason = updater.friendly_update_error(plan.get("reason") or "update_feed_unavailable")
        self.panel._add("sys", f"目前無法完成更新檢查：{reason}。請稍後再試。")

    def _request_product_update(self, *, auto_install: bool) -> None:
        self._update_auto_install_requested = bool(auto_install)
        self._check_update(force=True)

    def _apply_product_update_action(self, reply: dict | None) -> None:
        """Execute a router-approved update action after pending-action checks."""
        if not isinstance(reply, dict):
            return
        meta = reply.get("meta") or {}
        action = str(meta.get("product_update_action") or "")
        if action not in {"check", "install"}:
            return
        if str(reply.get("status") or "") == "等待確認":
            return
        self._request_product_update(auto_install=(action == "install"))

    def _set_voice_standby_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._voice_standby = enabled
        self._save_state()
        if enabled:
            self._voice_status("語音啟動中…")
            self._start_native_voice(by_owner=True)
            # Voice off at the first login meant nothing could hear a voiceprint;
            # the one-time offer comes the first time listening is switched on.
            self.after(3000, self._offer_voiceprint_setup)
            return
        if self._native_voice is not None:
            self._native_voice.stop()
        self._voice_active = False
        self._voice_level = 0.0
        self._voice_status("語音常駐關閉")

    def _apply_voice_control_action(self, reply: dict | None) -> None:
        if not isinstance(reply, dict):
            return
        meta = reply.get("meta") or {}
        spoken = str(meta.get("voice_output_action") or "")
        if spoken in ("mute", "unmute"):
            want = spoken == "unmute"
            if bool(self.voice) != want:
                self.panel.toggle_voice()        # same path as the speaker button
            return
        action = str(meta.get("voice_input_action") or "")
        if action == "disable":
            self._set_voice_standby_enabled(False)
            return
        if action == "enable":
            self._set_voice_standby_enabled(True)
            return
        if bool(meta.get("enter_standby")) and self._native_voice is not None:
            self._native_voice.enter_standby(announce=False)

    def _check_update(self, *, force: bool = False):
        """Check the official release feed without blocking the orb UI."""
        if self._update_checking:
            if force:
                try:
                    self.panel._add("sys", "小言仍在檢查更新，請稍等一下。")
                except Exception:  # noqa: BLE001
                    pass
            return
        now = time.time()
        if not force and now < self._update_next_allowed_at:
            return
        self._update_checking = True
        self._update_next_allowed_at = now + 60
        if force:
            try:
                self.panel._add("sys", "正在檢查小言更新...")
            except Exception:  # noqa: BLE001
                pass

        def work():
            try:
                from app import RELEASE_VERSION
                info = auth.latest_version()
                plan = updater.update_plan(info, current_version=RELEASE_VERSION) if info else {}
                self._post_update_event("check_done", force=force, info=info or {}, plan=plan)
            except Exception as exc:  # noqa: BLE001
                self._post_update_event(
                    "check_done",
                    force=force,
                    info={},
                    plan={"ok": False, "reason": f"check_failed:{type(exc).__name__}"},
                )

        threading.Thread(target=work, daemon=True).start()

    def _prompt_update(self, latest, info):
        """小言風格更新視窗(深藍主題+小言球),不用系統原生對話框。問過再裝,絕不自動改檔。"""
        from app import RELEASE_VERSION
        try:
            if self._update_dialog is not None and self._update_dialog.winfo_exists():
                self._update_dialog.deiconify()
                self._update_dialog.lift()
                self._update_dialog.focus_force()
                return
            plan = updater.update_plan(info, current_version=RELEASE_VERSION)
            dlg = tk.Toplevel(self)
            self._update_dialog = dlg
            self._update_prompted_version = latest
            dlg.overrideredirect(True)
            dlg.attributes("-topmost", True)
            dlg.config(bg=P_LINE)
            # The height is computed from the content further down. It used to be
            # fixed at 230, and a release note of ordinary length wrapped the message
            # past it -- pack gives the last-packed child whatever is left, so the
            # button row came out 1px tall and unmapped. The user saw an update
            # window with nothing to press and reported that 檢查更新 never downloads.
            W = 360
            sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
            dlg.geometry(f"{W}x230+{(sw - W) // 2}+{(sh - 230) // 2 - 40}")
            inner = tk.Frame(dlg, bg=P_BG)
            inner.pack(fill="both", expand=True, padx=1, pady=1)
            # 標題列:小言球(同款藍青光暈) + 標題
            bar = tk.Frame(inner, bg=P_BAR)
            bar.pack(fill="x")
            _make_draggable(dlg, bar)
            ball = tk.Canvas(bar, width=26, height=26, bg=P_BAR, highlightthickness=0)
            ball.create_oval(3, 3, 23, 23, fill="#123A66", outline="#2E5C86")
            ball.create_oval(6, 6, 20, 20, fill="#1E6FE0", outline="")
            ball.create_oval(9, 8, 15, 13, fill="#7FD8FF", outline="")   # 高光
            ball.pack(side="left", padx=(10, 6), pady=6)
            tk.Label(bar, text="小言有新版", bg=P_BAR, fg=CYAN,
                     font=("Microsoft JhengHei", 11, "bold")).pack(side="left", pady=6)
            def _close():
                self._update_dialog = None
                dlg.destroy()

            tk.Button(bar, text="✕", command=_close, bg=P_BAR, fg=SUB, bd=0,
                      activebackground=P_BAR, activeforeground=INK,
                      font=("Microsoft JhengHei", 10)).pack(side="right", padx=8)
            notes = (plan.get("notes") or info.get("notes") or "").strip()
            msg = f"新版本 {latest}（你目前是 {RELEASE_VERSION}）。"
            if plan.get("sha256"):
                msg += "\n下載後會驗證 SHA256。"
            if plan.get("signature_enforced"):
                msg += "\n更新 manifest 已簽章驗證。"
            elif plan.get("can_install"):
                msg += "\n目前是 SHA256 驗證更新。"
            if notes:
                msg += "\n\n" + notes[:120]
            # Buttons are packed BEFORE the message on purpose: pack hands out space
            # in packing order, so whatever is packed last is what disappears when the
            # window is short. The row the whole dialog exists for must never be that.
            btns = tk.Frame(inner, bg=P_BG)
            btns.pack(side="bottom", fill="x", padx=16, pady=14)
            body = tk.Label(inner, text=msg, bg=P_BG, fg=INK, justify="left",
                            wraplength=W - 48, font=("Microsoft JhengHei", 10))
            body.pack(anchor="w", padx=18, pady=(14, 6), fill="both", expand=True)

            def _go():
                plan_now = updater.update_plan(info, current_version=RELEASE_VERSION)
                if not plan_now.get("can_install"):
                    self.panel._add("sys", "更新資訊已變更，我會重新檢查一次。")
                    _close()
                    self._check_update(force=True)
                    return
                _close()
                self._start_update_download(info, latest)
            tk.Button(btns, text="立即更新", command=_go, bg="#1E6FE0", fg="#FFFFFF",
                      bd=0, padx=16, pady=6, activebackground="#2B7DF0",
                      activeforeground="#FFFFFF", cursor="hand2",
                      font=("Microsoft JhengHei", 10, "bold")).pack(side="right")
            # 「稍後再說」 was navy left over from the dark theme, beside a blue
            # 「立即更新」 on a white panel. The quiet choice is white with a hairline;
            # the blue is 小言's own (#1E6FE0), and only the action it suggests wears it.
            tk.Button(btns, text="稍後再說", command=_close, bg=P_BG, fg=SUB,
                      bd=0, padx=14, pady=6, activebackground=P_BAR,
                      activeforeground=INK, cursor="hand2",
                      highlightthickness=1, highlightbackground=P_LINE,
                      highlightcolor=P_LINE,
                      font=("Microsoft JhengHei", 10)).pack(side="right", padx=(0, 10))
            # Now that the real text and the real buttons exist, make the window the
            # size they actually need, capped to this monitor so a long note can never
            # push the buttons off the screen instead of off the window.
            dlg.update_idletasks()
            wanted = bar.winfo_reqheight() + body.winfo_reqheight() + btns.winfo_reqheight() + 44
            height = max(200, min(wanted, int(sh * 0.8)))
            dlg.geometry(f"{W}x{height}+{(sw - W) // 2}+{(sh - height) // 2 - 40}")
        except Exception as exc:  # noqa: BLE001 — 更新提示壞了不影響球本體
            self._update_dialog = None
            try:
                self.panel._add("sys", f"更新視窗無法開啟：{type(exc).__name__}。請再按一次檢查更新。")
            except Exception:  # noqa: BLE001
                pass

    def _start_update_download(self, info: dict, latest: str) -> None:
        """Use one updater path for both the dialog and explicit user commands."""
        # The progress lines below go into the chat panel. With the panel closed,
        # 「立即更新」 seemed to do nothing and a user on 0.1.5x pressed it again and again
        # (2026-10-27): the panel opens with them, without taking the keyboard.
        self._call_the_owner()
        if self._update_download_active:
            self.panel._add("sys", "小言更新檔正在下載，請稍等。")
            return
        self._update_download_active = True
        self.panel._add("sys", f"正在下載小言 {latest} 更新檔...")

        def progress(message):
            self._post_update_event("progress", message=message)

        def work():
            # Always answer. An exception here used to end the thread without a
            # result, so the download stayed "active" and every later try said
            # 「正在下載，請稍等」 until 小言 was restarted.
            result = {"ok": False, "reason": "unexpected_error"}
            try:
                result = updater.download_and_launch(info, _UPDATE_DIR, progress=progress)
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "reason": f"unexpected_error:{type(exc).__name__}"}
            finally:
                self._post_update_event("download_done", result=result)

        threading.Thread(target=work, daemon=True).start()

    def _handle_update_download_result(self, result: dict) -> None:
        self._update_download_active = False
        result = result if isinstance(result, dict) else {}
        if result.get("ok") and result.get("launched"):
            problem_reporting.mark_clean_shutdown()
            # The install runs silently and restarts the new build itself, so say
            # that. The old wording promised a window that no longer opens for anyone.
            self.panel._add(
                "sys",
                "下載完成並驗證過了，正在安裝。我會先關起來，"
                "裝好之後自己回來，你不用做任何事。更新後第一次開啟要準備新套件，"
                "可能要幾分鐘，畫面上會有「正在準備」的視窗，請不要再開一次小言。",
            )
            self.after(500, lambda: self._quit("update"))
            return
        reason = updater.friendly_update_error(result.get("reason") or "unknown_error")
        self.panel._add("sys", f"更新沒有完成：{reason}。請按右鍵 → 檢查更新後重試。")

    # ── 本機原生語音:球自己聽你說、轉中文、回話,完全不開瀏覽器 ──
    def _start_native_voice(self, by_owner: bool = False, after=None):
        """`by_owner`: the owner switched listening on. `after`: the listener this one
        replaces inside the same program (the watchdog)."""
        if not self._authed:            # 沒登入/沒金鑰 → 不啟動語音
            self._voice_status("語音待登入")
            return
        if not voice_native.NativeVoice.available():
            self._voice_status("語音引擎未安裝")
            return
        if self._native_voice is None:
            self._native_voice = voice_native.NativeVoice(
                model_dir=_MODEL_DIR, ca_cert=_CA_CERT,
                # Two arguments: voice_native passes the utterance id only to a
                # callback that takes it, and without it the orb could only tell two
                # spoken 「停」 apart by their words - so the second one was dropped.
                on_text=lambda t, uid="": self.after(0, lambda: self._on_voice_text(t, uid)),
                get_name=lambda: self.name,
                on_status=lambda s: self.after(0, lambda: self._voice_status(s)),
                on_active=lambda b: self.after(0, lambda: self._set_voice_active(b)),
                on_level=lambda level: self.after(0, lambda: self._set_voice_level(level)),
                on_partial=lambda text: self.after(0, lambda: self._on_voice_partial(text)),
                on_uncertain=lambda text, conf, reason: self.after(
                    0, lambda: self._on_voice_uncertain(text, conf, reason)),
                on_standby=lambda entering: self.after(0, lambda: self._on_voice_standby(entering)),
                media_playing=self._out_level.external_sound_recent,
                # A command calls the name - unless the voiceprint is sure it is the
                # owner. There is no menu switch: the two that used to be here (name
                # always / never for the owner) contradicted the voiceprint.
                require_wake=lambda: True)
            # Is 小言 working on something? Then 「算了」 / 「不用了」 stop it, whoever else is
            # in the room (voice_native._never_in_doubt). Reading a bool across threads.
            # Not while the only thing 「running」 is the server reading whom a sentence
            # was for: a 「不用了，謝謝」 said to the caller two seconds later would be a
            # real cancel, answered aloud.
            self._native_voice.task_running = lambda: (
                bool(getattr(self, "_busy", False)) and not getattr(self, "_reading_whom", False))
            if after is not None:
                self._native_voice.carry_on_from(after)
        self._native_voice.start(by_owner=by_owner)

    def _set_voice_active(self, b):
        if bool(b) != bool(getattr(self, "_voice_active_reported", False)):
            self._voice_active_reported = bool(b)
            _post_voice_activity("recording", bool(b))
        self._voice_active = bool(b)
        if not self._voice_active:
            self._voice_level = 0.0
        self._rest_dirty = True

    def _set_voice_level(self, level):
        self._voice_level = max(0.0, min(1.0, float(level or 0.0)))
        if self._voice_level > 0.03:
            self._voice_level_until = time.time() + 0.35
            self._voice_active = True
            self._rest_dirty = True

    def _on_voice_partial(self, text):
        """Show honest provisional status without inventing transcript text."""
        if self._busy:
            return
        try:
            if text:
                self.panel.add_thinking(text)
            else:
                self.panel.clear_thinking()
        except Exception:  # noqa: BLE001
            pass

    def _on_voice_uncertain(self, text, confidence, reason):
        """Show a low-confidence transcript without executing it."""
        shown = (text or "").strip()
        if not shown:
            return
        self.panel._add("sys", f"我聽到的是「{shown}」。如果正確，請說「確認」；不正確請再說一次。")
        if self.voice:
            _speak_with_latency("我不太確定。請確認我聽到的是：" + shown,
                                capture_mode="physical_mic")

    def _on_voice_standby(self, entering):
        """待機狀態變化 → 在面板顯示,讓使用者看得到小言收到了(語音沒回應時的可見確認)。"""
        try:
            from app.agent import quick_line
            if entering:
                self._set_aside_running_request()
                self.panel._add("you", "待機")
                line = getattr(self._native_voice, "last_standby_line", "") \
                    or quick_line.local_line(quick_line.STANDBY)
                self.panel._add("bot", line)
                _record_exchange(self.panel.conv_id, ("user", "待機"), ("assistant", line))
            else:
                line = quick_line.local_line(quick_line.WAKE)
                self.panel._add("bot", line)
                _record_exchange(self.panel.conv_id, ("assistant", line))
        except Exception:  # noqa: BLE001
            pass

    def _set_aside_running_request(self):
        """「我叫他待機 然後他下面去查 民生路?」: standby came in while the previous
        request (「帶路」) was still running, and its answer arrived under 「好，先休息
        一下」. Standby stops that request, and a late reply is neither shown nor spoken."""
        seq = int(getattr(self, "_request_inflight_seq", 0) or 0)
        if not seq and not getattr(self, "_busy", False):
            return
        self._request_inflight_seq = 0
        self._voice_turn_seq += 1
        self._pending_followup = None
        self._interrupted = False
        self.set_busy(False)
        _TTS_SCHEDULER.cancel_for_new_input()
        try:
            self.panel.clear_thinking()
        except Exception:  # noqa: BLE001
            pass
        conv_id = self.panel.conv_id
        threading.Thread(target=lambda: _post_interrupt(conv_id, "停", "voice"),
                         daemon=True).start()

    def _on_voice_text(self, text, utterance_id=""):
        text_shown_at = time.perf_counter()
        # A native recognizer restart or a late cloud/local callback can deliver
        # the same finalized utterance twice.  Guard before adding the user
        # bubble so one spoken turn creates exactly one visible message and one
        # Agent request, even across callback re-entry.
        seen_ids = getattr(self, "_seen_voice_utterance_ids", None)
        if seen_ids is None:
            seen_ids = set()
            self._seen_voice_utterance_ids = seen_ids
        if utterance_id:
            if utterance_id in seen_ids:
                return
            seen_ids.add(utterance_id)
            if len(seen_ids) > 512:
                seen_ids.clear()
                seen_ids.add(utterance_id)
        voice_key = re.sub(r"[\s，。！？、,.!?;；:：]+", "", text or "").casefold()
        voice_now = time.monotonic()
        if (not utterance_id and voice_key
                and voice_key == getattr(self, "_last_voice_input_key", "")
                and voice_now - float(getattr(self, "_last_voice_input_at", 0.0)) < 8.0):
            try:
                if self._native_voice is not None:
                    self._native_voice._log(
                        "orb callback dedup skipped chars=%d" % len(text or "")
                    )
            except Exception:  # noqa: BLE001
                pass
            return
        self._last_voice_input_key = voice_key
        self._last_voice_input_at = voice_now
        _TTS_SCHEDULER.cancel_for_new_input()
        try:
            self.panel.clear_thinking()
        except Exception:  # noqa: BLE001
            pass
        if _is_voice_diagnostic_bundle_question(text):
            self.panel._add("you", text)
            self._answer_off_tk_thread(self.voice_diagnostic_bundle_text, speak=True,
                                       capture_mode="physical_mic", started_at=text_shown_at)
            return
        if _is_runtime_diagnostic_bundle_question(text):
            self.panel._add("you", text)
            self._answer_off_tk_thread(self.runtime_diagnostic_bundle_text, speak=True,
                                       capture_mode="physical_mic", started_at=text_shown_at)
            return
        if _is_mic_status_question(text):
            self.panel._add("you", text)
            msg = self.mic_status_text()
            self.panel._add("bot", msg)
            _speak_with_latency(msg, started_at=text_shown_at,
                                capture_mode="physical_mic")
            return
        # The owner's voice with other people talking and no name said: this may have been
        # said to them (a phone call on the speaker was answered sentence by sentence,
        # 2026-11-10). The server reads it before answering; until it has, nothing is said
        # aloud - not even 「收到」.
        heard_how = ""
        try:
            if self._native_voice is not None:
                heard_how = self._native_voice.heard_how(text)
        except Exception:  # noqa: BLE001 - how it was heard is a hint, never a requirement
            heard_how = ""
        if self._busy and self._continues_last_voice_command(text):
            # The same sentence, after a pause: 「亞美民生路」「大樓死叫登陸」 arrived
            # as separate commands, each one stopping the one before. Send the
            # whole sentence instead, replacing the half that is still running.
            self.panel._add("you", text)
            try:
                if self._native_voice is not None:
                    self._native_voice.note_sent_too_soon()
            except Exception:  # noqa: BLE001 - learning the pace never costs the sentence
                pass
            combined = self._last_voice_command[0] + text
            self._last_voice_command = (combined, time.monotonic(), self._last_voice_command[2])
            self.interrupt_task(combined, "voice", **({"heard": heard_how} if heard_how else {}))
            return
        if self._busy:                                    # 任務進行中的口說插話 → 走中斷通道(說「停」立即停)
            self.panel._add("you", text)
            # A spoken interruption takes audio priority immediately. The running
            # request's answer is NOT given up here: only the server knows whether
            # this sentence stops it (see _after_interrupt), and ordinary chat does not.
            # A sentence that may have been said to someone else does not even stop the
            # speech: the server reads it first, and the task goes on if it was theirs.
            if not heard_how:
                voice_out.stop()
            # Wait for the interrupt classifier before acknowledging. VAD
            # fragments are not independent tasks and 停/取消 must not first
            # receive a misleading 「收到，我來處理」.
            self.interrupt_task(text, "voice", **({"heard": heard_how} if heard_how else {}))
            return
        self.panel._add("you", text)
        # 「喂你好」 and 「好，謝謝」 begin and end a phone call: heard among other people's
        # talk they are not answered here but read by the server like any such sentence.
        # 「有聽到嗎」 is always answered - it is asked to find out whether 小言 hears.
        # 「喂」「喂你好」 with no name is the phone being picked up: not answered here
        # (「我在，請說」 was said into the call); the server leaves it unanswered.
        phone_opening = False
        try:
            from app.agent import addressed as _addressed

            phone_opening = bool(self._native_voice is not None
                                 and self._native_voice.heard_without_name(text)
                                 and _addressed.answers_the_phone(text))
        except Exception:  # noqa: BLE001
            phone_opening = False
        local_reply = ("" if phone_opening or (heard_how and not hearing_check_intent.is_hearing_check(text))
                       else _local_voice_reply(text, self.name))
        if local_reply:
            self.panel._add("bot", local_reply)
            _record_exchange(self.panel.conv_id, ("user", text), ("assistant", local_reply))
            if self.voice:
                _speak_with_latency(local_reply, started_at=text_shown_at,
                                    capture_mode="physical_mic")
            self._voice_active = False
            return
        # No name and nobody else heard (a call taken on the handset sounds like this): the
        # note only rides the request; nothing else changes here.
        heard_note = heard_how
        try:
            if not heard_note and self._native_voice is not None \
                    and self._native_voice.heard_without_name(text):
                heard_note = "no_name"
        except Exception:  # noqa: BLE001
            heard_note = heard_how
        seq = self.begin_command_feedback(text, source="voice", started_at=text_shown_at,
                                          quiet=bool(heard_how))
        sent_at = time.time()
        self._reading_whom = bool(heard_how)
        self._request_inflight_seq = seq
        self._last_voice_command = (text, time.monotonic(), seq)
        self._voice_latency_turns[seq] = text_shown_at
        self.panel.add_thinking(_thinking_text(self.name, text))     # 查資料要等,給進度提示(不然以為沒反應)
        self.set_busy(True)
        self.panel._show_pending_images()
        note = self.panel.take_attachment_note()

        def work():
            def on_progress(message: str) -> None:
                self.after(
                    0,
                    lambda m=message: (
                        self.panel.add_thinking(m)
                        if self.is_latest_voice_turn(seq)
                        else None
                    ),
                )

            def on_stream_text(streamed: str) -> None:
                # The reply as it is written; the final structured response replaces it.
                if streamed and streamed.strip():
                    self.after(0, lambda t=streamed: (
                        self.panel.show_stream(t) if self.is_latest_voice_turn(seq) else None))

            turn_key = f"voice-{utterance_id}" if utterance_id else uuid.uuid4().hex

            def on_speak_preview(sentence: str) -> None:
                if self.voice and self.is_latest_voice_turn(seq) and not self._interrupted:
                    _speak_early(sentence, turn_key, capture_mode="physical_mic")

            reply = _post_chat_stream(
                text + note,
                "orb",
                client_mode="voice_direct",
                on_progress=on_progress,
                on_stream_text=on_stream_text,
                on_speak_preview=on_speak_preview,
                request_id=(f"voice-{utterance_id}" if utterance_id else ""),
                **({"heard": heard_note} if heard_note else {}),
            )  # 與打字共用同一個對話
            if heard_note and isinstance(reply, dict):
                reply["heard_text"], reply["heard_at"] = text, sent_at
                if not ((reply.get("meta") or {}).get("not_for_me") or _is_quiet_line(reply.get("display"))):
                    try:                       # it was meant for 小言: the long quiet starts over
                        self._native_voice.note_talked_to()
                    except Exception:  # noqa: BLE001
                        pass
            self._reading_whom = False
            self.after(0, lambda: self._voice_reply(reply, seq))

        threading.Thread(target=work, daemon=True).start()

    def _voice_reply(self, reply, seq=None):
        try:
            Orb._voice_reply_now(self, reply, seq)
        except Exception:
            _release_request(reply)
            raise
        note_request_handled(reply)

    def _voice_reply_now(self, reply, seq=None):
        response_at = time.perf_counter()
        text_shown_at = self._voice_latency_turns.pop(seq, None)
        latency_metrics.record_response(
            text_to_response_ms=(
                max(0.0, response_at - text_shown_at) * 1000
                if text_shown_at is not None else None
            ),
            success=(
                str((reply or {}).get("status") or "").lower() != "failed"
                if isinstance(reply, dict) else bool(reply)
            ),
            capture_mode="physical_mic",
            request_to_first_token_ms=(reply or {}).get("first_token_ms") if isinstance(reply, dict) else None,
            request_to_first_sentence_ms=(reply or {}).get("first_sentence_ms") if isinstance(reply, dict) else None,
            request_id=(reply or {}).get("request_id", "") if isinstance(reply, dict) else "",
        )
        latest = self.is_latest_voice_turn(seq)
        owns_request = Orb.finish_request_turn(self, seq)
        self._voice_active = False
        if not latest or not owns_request:
            if owns_request:
                self.panel.clear_thinking()
                if self._interrupted:
                    self._interrupted = False
                    self._run_pending_followup()
            return
        if latest:
            self.panel.clear_thinking()
        if self._interrupted:                            # 已被插話停掉:別再渲染/唸舊回覆
            self._interrupted = False
            self._run_pending_followup()
            return
        if isinstance(reply, dict) and ((reply.get("meta") or {}).get("not_for_me")
                                        or _is_quiet_line(reply.get("display"))):
            # The sentence was said to someone else in the room. Told by its words too: a
            # result replayed after a restart arrives without its meta.
            Orb._left_alone(self, reply.get("display"), reply.get("heard_text"),
                            sent_at=float(reply.get("heard_at") or 0.0),
                            unsure=bool((reply.get("meta") or {}).get("unsure")))
            self._voice_status(_voice_status_for("done"))
            self._run_pending_followup()
            return
        if latest:
            self.panel.apply_fresh_start(reply)
        self.panel.render_blocks(reply)
        if latest:
            Orb._apply_product_update_action(self, reply)
            Orb._apply_voice_control_action(self, reply)
            spoken = _remaining_spoken_text(reply)
            status = str((reply or {}).get("status") or "").lower() if isinstance(reply, dict) else ""
            self._voice_status(_voice_status_for("failed" if status == "failed" else "done"))
            if spoken:
                _speak_with_latency(spoken, started_at=response_at,
                                    capture_mode="physical_mic",
                                    request_id=(reply or {}).get("request_id", ""),
                                    reply_id=(reply or {}).get("reply_id", ""),
                                    after_current=bool((reply or {}).get("spoken_preview")))
            elif not str((reply or {}).get("spoken_preview") or "").strip():
                latency_metrics.record_response(
                    success=False,
                    capture_mode="physical_mic",
                    reason="empty_spoken_reply",
                )
            self._run_pending_followup()

    def _voice_status(self, label):
        # 標題只顯示名字；聆聽/處理/錯誤用低干擾狀態文字，避免語音失敗時靜默。
        self._voice_status_label = (label or "").strip()
        try:
            self.panel.title_lbl.config(text=self.name)
            self.panel.set_voice_status(label)
        except Exception:  # noqa: BLE001
            pass

    def _toggle_voice_standby(self):
        self._set_voice_standby_enabled(not self._voice_standby)

    # ── 聲紋 ──
    VOICEPRINT_LINES = ("今天天氣怎麼樣，出門要不要帶傘",
                        "幫我打開 YouTube，播放輕鬆的音樂",
                        "請把這份報告整理成簡報，明天早上給我")

    def start_voiceprint(self, first_run: bool = False):
        """Open the voiceprint card (record, or re-record over the old one)."""
        card = self._voiceprint_setup
        if card is not None:
            try:
                card.lift()
                card.focus_force()
                return
            except tk.TclError:
                self._voiceprint_setup = None
        self._voiceprint_setup = VoiceprintSetup(self, first_run=first_run)

    def _offer_voiceprint_setup(self):
        """「錄聲紋也要加到第一次安裝，有的使用者不錄，要可以跳過」: ask once after the
        first login. Skipped or done, the answer is remembered; the menu still has it."""
        if self._voiceprint_offered or not self._authed or not _voice_listening(self):
            return
        try:
            from app.voice import voiceprint

            if voiceprint.env_disabled() or not voiceprint.engine_available():
                return
            if voiceprint.enrolled():
                self._mark_voiceprint_offered()
                return
        except Exception:  # noqa: BLE001
            return
        if self._onboard is not None or getattr(self, "_update_dialog", None) is not None:
            self.after(20000, self._offer_voiceprint_setup)   # not on top of another window
            return
        self.start_voiceprint(first_run=True)

    def _mark_voiceprint_offered(self):
        if not self._voiceprint_offered:
            self._voiceprint_offered = True
            self._save_state()

    def _voiceprint_done(self, result):
        reason = str((result or {}).get("reason") or "")
        if result.get("ok"):
            line = ("記住你的聲音了。之後你直接說就好，不用每句都叫我名字；其他人或電視的聲音我都當背景。"
                    "如果我常聽不到你，可以在選單重新錄製或暫時關閉聲紋。")
        elif reason == "voice_stopped":
            line = "語音常駐關掉了，聲紋沒錄完。開啟語音常駐後，從選單「錄製我的聲紋」再錄一次就好。"
        elif reason == "clips_disagree":
            line = ("錄到的三句聽起來不像同一個人（可能收到電視或旁人的聲音），所以沒有記。"
                    "在安靜一點的地方，從選單「錄製我的聲紋」再錄一次。")
        else:
            line = "這次收到的聲音不夠清楚，沒能記好。可以在安靜一點的地方，從選單「錄製我的聲紋」再錄一次。"
        self.panel._add("bot", line)
        _record_exchange(self.panel.conv_id, ("assistant", line))

    def _forget_voiceprint(self):
        from app.voice import voiceprint

        voiceprint.forget()
        self.panel._add("sys", "你的聲紋已刪除。")

    def _toggle_remote_control(self):
        self._remote_control = not self._remote_control
        self._save_state()
        if self._remote_control:
            self._start_relay()            # enabled() 立即回 True,輪詢恢復
        # 關閉時不必停執行緒:enabled() 會回 False,迴圈自然閒置(下次開啟即恢復)

    @staticmethod
    def _live_ss(size):
        # The large orb at 2x cost ~43 ms a frame; at 1x it is ~14 ms and still sharp.
        return 2 if size <= 200 else 1

    # Rest loop frames: 180 over 12 s (15 a second) at the small size (~20 MB). The
    # large orb is drawn live instead of holding ~90 MB of frames.
    _IDLE_FRAMES = 180

    def _prerender(self):
        size, tint = self._size, render.current_tint()
        if not self._mac:
            idle = []
            if size <= 200:
                hud = render.LiveOrb(size, self._live_ss(size))   # own instance: this thread
                idle = [layered.premultiplied_bgra(f) for f in hud.idle_cycle(self._IDLE_FRAMES)]

            def apply_idle():
                if size == self._size and tint == render.current_tint():   # not a colour since changed
                    self._idle_bgra = idle
                    self._rest_dirty = True
            self.after(0, apply_idle)
            # The startup window plays this ball's rest loop (owner, 2026-11-20); it is
            # drawn again only when the ball's colour or look changed.
            from app.orb import launcher_picture
            launcher_picture.refresh_quietly()
            return
        frames = render.render_cycle(size, n=40)      # PIL 影像(背景執行緒安全)
        rest_img = render.render_rest(size)
        if self._mac:
            # Tk 影像必須在主執行緒建立;把 PIL 幀丟回主執行緒轉 PhotoImage。
            def apply_mac():
                if size == self._size and tint == render.current_tint():
                    self._photos = [self._mac_render.to_photo(f) for f in frames]
                    self._rest_photo = self._mac_render.to_photo(rest_img)
                    self._rest_dirty = True
            self.after(0, apply_mac)
            return
        bgra = [layered.premultiplied_bgra(f) for f in frames]
        rest = layered.premultiplied_bgra(rest_img)

        def apply():
            if size == self._size and tint == render.current_tint():                 # size may have changed meanwhile
                self._bgra = bgra
                self._rest_bgra = rest
                self._rest_dirty = True
        self.after(0, apply)

    # ── animation: 待命靜止 / 對話或喚醒才脈動 ──
    def _animate(self):
        interval = 150
        try:
            if not self._hidden:
                level_active = time.time() < getattr(self, "_voice_level_until", 0.0)
                try:
                    tts_active = voice_out.is_speaking()
                except Exception:  # noqa: BLE001
                    tts_active = False
                active = (self._busy or self._voice_active or level_active or tts_active
                          or self._sys_state in ("working", "listening"))
                voice_level = max(
                    float(getattr(self, "_voice_level", 0.0) or 0.0),
                    0.25 if tts_active else 0.0,
                    0.15 if level_active else 0.0,
                )
                sz = self._size
                if self._mac:
                    frames = self._photos
                    if active and frames:
                        self._acc += 2.0 if (self._busy or self._sys_state == "working") else (1.0 + voice_level * 2.2)
                        self._idx = int(self._acc) % len(frames)
                        self._mac_render.show(frames[self._idx])
                        self._rest_dirty = True
                        interval = 45
                    elif self._rest_dirty and self._rest_photo:
                        self._mac_render.show(self._rest_photo)
                        self._rest_dirty = False
                else:
                    thinking = self._busy or self._sys_state == "working"
                    listening = (self._voice_active or level_active
                                 or self._sys_state == "listening")
                    interval = self._animate_hud(sz, thinking, tts_active, listening)
        except Exception:  # noqa: BLE001 — a paint hiccup must NEVER kill the loop / freeze the orb
            pass
        finally:
            try:
                self.after(interval, self._animate)
            except Exception:  # noqa: BLE001 — window gone
                pass

    def _animate_hud(self, sz, thinking, speaking, listening):
        """Advance the HUD one tick; returns the delay to the next tick (ms).

        Frames are drawn by a background worker (drawing one takes ~12 ms, and on
        the Tk thread that made the motion stutter against everything else the
        window does); this thread only paints the newest finished frame.
        """
        now = time.monotonic()
        dt = min(0.25, max(0.0, now - self._anim_last))
        self._anim_last = now
        if speaking:
            state = render.SPEAK
            # The real loudness of what the speakers play; without a meter a
            # modest steady level, never an invented rhythm.
            raw = self._out_level.level if self._out_level.available else 0.35
        elif thinking:
            state, raw = render.THINK, 0.2
        elif listening:
            state, raw = render.LISTEN, float(self._voice_level or 0.0)
        else:
            state, raw = render.IDLE, 0.0
        level = self._level.update(raw)
        ripples = self._ripples.update(now, level if state in (render.SPEAK, render.LISTEN) else 0.0)
        self._dock_tick(state != render.IDLE)
        live = self._live
        if live is None:
            return 150
        alpha = _ALPHA[self._mode]
        idle = self._idle_bgra
        drawing_live = (state != render.IDLE or self._returning or bool(ripples)
                        or level > 0.02 or not idle)
        if drawing_live:
            finished = self._hud_worker.take()
            if finished is not None and finished[0] is live:
                layered.paint(self.hwnd, finished[1], sz, sz, alpha)
            if state != render.IDLE:
                self._returning = True
                self._return_index = None
                self._pose.advance(dt, state, level)
            elif idle:
                # Ease back onto the rest loop so nothing jumps, then hand over.
                n = len(idle)
                if self._return_index is None:
                    self._return_index = render.nearest_idle_index(self._pose, n)
                gap = render.approach(self._pose, render.idle_pose(self._return_index / n),
                                      min(1.0, dt * 3.0))
                if gap < 0.01 and not ripples and level <= 0.02:
                    self._returning = False
                    self._idle_origin = (self._return_index, now)
                    self._return_index = None
                    self._rest_dirty = True
            else:
                self._pose.advance(dt, render.IDLE)     # large orb / loop not ready yet
            self._hud_worker.submit(live, self._pose, level,
                                    state if state != render.IDLE else render.IDLE, ripples)
            self._orb_state = state
            return 33 if (state != render.IDLE or idle) else 80
        # On the rest loop: the frame follows the clock, 15 frames a second.
        first, since = getattr(self, "_idle_origin", (0, now))
        n = len(idle)
        idx = (first + int((now - since) / (IDLE_PERIOD_S / n))) % n
        if idx != self._idx or self._rest_dirty:
            self._idx = idx
            self._pose = render.idle_pose(idx / n)
            layered.paint(self.hwnd, idle[idx], sz, sz, alpha)
            self._rest_dirty = False
        return 33

    def set_busy(self, b):
        self._busy = b

    def mic_status_text(self) -> str:
        """Human-readable local microphone status for the desktop orb."""
        if not self._authed:
            return self.missing_step_text().split("。")[0] + "，所以語音還不會啟動。"
        if not voice_native.NativeVoice.available():
            return "語音引擎還沒安裝完成。請重新安裝最新版小言，或執行「安裝語音引擎」。"
        if not self._voice_standby:
            return "語音常駐目前是關閉的。請在小言球按右鍵，把「語音常駐」打開。"
        if self._native_voice is None:
            return "語音正在啟動中，請等幾秒；如果一直沒有反應，我會自動重新連線。"
        try:
            h = self._native_voice.health()
        except Exception:  # noqa: BLE001
            h = {}
        diag_summary = voice_diagnostics.summarize_native_health(h)
        diag_line = voice_diagnostics.one_line(diag_summary)
        label = self._voice_status_label or ""
        if not h.get("alive"):
            return "麥克風收聽執行緒沒有在運作，我正在嘗試重新啟動語音。"
        if h.get("stale"):
            return "麥克風連線看起來卡住了，我會重新啟動語音收聽。"
        last_submit = h.get("last_submit_age_s")
        rms = float(h.get("last_rms") or 0.0)
        threshold = float(h.get("threshold") or 0.0)
        cal = h.get("calibration") or {}
        confidence = h.get("last_confidence")
        cloud_reason = h.get("last_cloud_reason") or ""
        stt_source = h.get("last_stt_source") or ""
        race_summary = _voice_race_summary(h.get("last_stt_race") or {})
        if last_submit is not None and last_submit < 20:
            extra = ""
            if confidence is not None:
                extra += f" 上次辨識信心約 {int(float(confidence) * 100)}%。"
            if stt_source:
                extra += f" STT 來源：{stt_source}。"
            return "我剛剛有聽到聲音，正在或剛完成語音辨識。" + extra + race_summary + " " + diag_line
        if cal.get("status") == "mic_too_quiet":
            return "麥克風有開，但說話音量偏低。請把 Windows 輸入音量調高，或靠近筆電麥克風再試一次。"
        if cal.get("status") == "noisy_environment":
            return "麥克風有開，但底噪偏高。請降低背景聲，或確認沒有把喇叭/系統聲音收進麥克風。"
        if threshold and rms < threshold * 0.55:
            return (f"麥克風已開啟，狀態是「{label or '聆聽中'}」，但目前音量低於辨識門檻。"
                    "請確認 Windows 的輸入裝置選到筆電麥克風，並把麥克風音量調高。")
        diag = ""
        if cloud_reason and cloud_reason not in ("ok",):
            diag = f" 雲端辨識狀態：{cloud_reason}。"
        return f"麥克風已開啟，狀態是「{label or '聆聽中'}」。你可以直接叫我的名字再說指令。{diag}{race_summary}"

    def voice_diagnostic_bundle_text(self) -> str:
        if self._native_voice is None:
            return "語音尚未啟動，還沒有可輸出的語音診斷包。"
        try:
            h = self._native_voice.health()
            log_path = getattr(self._native_voice, "_log_path", "")
            res = voice_diagnostics.write_report(h, log_path=log_path)
        except Exception as e:  # noqa: BLE001
            return f"語音診斷包建立失敗：{type(e).__name__}。"
        path = res.get("path") or ""
        line = voice_diagnostics.one_line(res.get("summary") or {})
        return f"{line}\n\n已建立語音診斷包：{path}"

    def _answer_off_tk_thread(self, make_text, *, speak: bool, capture_mode: str,
                              started_at=None) -> None:
        """Build a reply that reads files and asks services (a diagnostic bundle) on a
        worker thread, then show and say it on the Tk thread. Built on the Tk thread,
        it froze the orb - the window, the voice status, a spoken 「停」 - meanwhile."""
        def work():
            try:
                msg = make_text()
            except Exception as exc:  # noqa: BLE001
                msg = f"診斷包建立失敗：{type(exc).__name__}。"

            def show():
                try:
                    self.panel._add("bot", msg)
                except Exception:  # noqa: BLE001
                    return
                if speak:
                    _speak_with_latency(msg, started_at=started_at, capture_mode=capture_mode)

            self._on_tk_thread(show)

        threading.Thread(target=work, name="orb-diagnostic-bundle", daemon=True).start()

    def runtime_diagnostic_bundle_text(self) -> str:
        try:
            res = diagnostic_bundle.write_bundle()
        except Exception as e:  # noqa: BLE001
            return f"小言診斷包建立失敗：{type(e).__name__}。"
        path = res.get("path") or ""
        issues = res.get("issues") or []
        if issues:
            return f"已建立小言診斷包：{path}\n\n目前偵測到需要注意的項目：{', '.join(issues)}。"
        return f"已建立小言診斷包：{path}\n\n目前診斷沒有看到明顯異常。"

    def begin_command_feedback(self, text, source="text", started_at=None, quiet=False):
        """Stop older speech and acknowledge the newest user command.

        This makes Xiaoyan behave like an assistant taking a new priority: the
        previous spoken reply is cut off, the user sees an immediate receipt in
        chat, and only this turn is allowed to speak the final response.
        `quiet`: no receipt, seen or heard (the sentence may not be for 小言 at all).
        """
        self._voice_turn_seq += 1
        seq = self._voice_turn_seq
        _TTS_SCHEDULER.cancel_for_new_input()
        self._voice_status(_voice_status_for("received", text))
        ack = "" if quiet else _voice_ack_text(text, self._user_title, self.name)
        if ack:
            try:
                self.panel._add("sys", ack)
            except Exception:  # noqa: BLE001
                pass
            _speak_with_latency(
                ack,
                started_at=started_at,
                capture_mode="physical_mic" if source == "voice" else "typed",
            )
        self._voice_status(_voice_status_for("executing", text))
        return seq

    def is_latest_voice_turn(self, seq) -> bool:
        return seq is None or int(seq) == int(self._voice_turn_seq)

    def finish_request_turn(self, seq) -> bool:
        """Claim completion for exactly one in-flight request.

        An older worker may release its own busy state after a takeover, but it
        must never render over, speak over, or clear a newer request.
        """
        current = int(getattr(self, "_request_inflight_seq", seq or 0) or 0)
        if seq is not None and current != int(seq):
            return False
        self._request_inflight_seq = 0
        self.set_busy(False)
        return True

    def interrupt_task(self, text, modality="text", heard=""):
        """任務進行中被插話:送高優先中斷通道,不排隊。停/取消立即生效;
        更正/重定向則停舊任務、記下這句,等它停了再跑一輪(目標保留、免重打)。"""

        def work():
            r = _post_interrupt("orb", text, modality, **({"heard": heard} if heard else {}))
            self.after(0, lambda: self._after_interrupt(r, text))

        threading.Thread(target=work, daemon=True).start()

    def _left_alone(self, line, heard_text, *, sent_at=0.0, unsure=False):
        """A sentence the server read as said to someone else: one grey line, nothing
        spoken (it would be said into their conversation), and while that conversation
        goes on the owner's voice needs the name. `unsure` (a bare 「好」 小言 could not
        place): the line only - the owner's next words are not held to the name."""
        self.panel._add("sys", str(line or "").strip() or "（這句聽起來不是在跟我說，我沒有回應。）")
        if unsure:
            return
        try:
            if self._native_voice is not None:
                self._native_voice.note_not_for_me(str(heard_text or ""), sent_at)
        except Exception:  # noqa: BLE001
            pass

    def _after_interrupt(self, r, text):
        if not r or not r.get("ok"):
            self.panel._add("sys", "沒送到中斷通道；要停可以直接說「停」。")
            return
        if r.get("not_for_me"):
            # Said to someone else while a task runs: the task goes on untouched.
            Orb._left_alone(self, r.get("reply"), text, unsure=bool(r.get("unsure")))
            return
        if r.get("absorbed"):
            # 「發布」 while the post it names is being made: the running request goes on
            # and its answer still comes; nothing is queued after it.
            self.panel._add("sys", r.get("reply") or "好，正在處理。")
            return
        if r.get("needs_followup_turn") or r.get("handled"):
            # The running request is being stopped: its late answer is neither shown
            # nor spoken, and older queued speech is dropped now.
            self._voice_turn_seq = int(getattr(self, "_voice_turn_seq", 0) or 0) + 1
            # Its half-written text goes too: it stayed on screen as if it were the
            # answer - 「文章已經成功在 Threads 發布上線了！」 over an unpressed button
            # (2026-11-05).
            try:
                self.panel.msgs._drop_stream()
            except Exception:  # noqa: BLE001 - a missing bubble is nothing to drop
                pass
        if r.get("needs_followup_turn"):
            # 更正/重定向:停舊任務 → 等它收尾後用這句重新跑一輪
            self._interrupted = True
            self._pending_followup = text
            if not self._busy:
                self._interrupted = False
                self._run_pending_followup()
            else:
                self._watch_stuck_request()
            self.panel._add("sys", r.get("reply") or "好，我改用你說的重新處理。")
        elif r.get("handled"):
            # 停止/取消/先不要發:翻了 cancel token,進行中的請求會自己收尾
            self._interrupted = bool(self._busy)
            if self._busy:
                self._watch_stuck_request()
            self.panel._add("sys", r.get("reply") or "好，我正在停下來。")
        elif r.get("task_running") and self._busy:
            # Chatter the server did not take as an interrupt (「好」「謝謝」): nothing
            # is stopping, and the running task's answer still comes. This sentence
            # is answered after it, instead of being lost - or of being told that
            # something 「仍在停止中」 when nothing was.
            self._pending_followup = text
            self.panel._add("sys", r.get("reply") or "目前這件事還在進行；你這句我等它做完再接著回。")
        else:
            # 舊任務其實已結束(忙碌旗標過期):就當一般一句話送出。The sentence is
            # already on screen (send / _on_voice_text added it): no second bubble.
            self.panel._send_text(text, display=False)

    VOICE_CONTINUE_S = 4.0
    _STOP_WORDS_RE = re.compile(r"^(?:停|停止|取消|算了|不要|先不要|等一下|等等|暫停|不用了|好了)")

    def _continues_last_voice_command(self, text):
        """A fragment said within a few seconds of a voice command still running."""
        last = getattr(self, "_last_voice_command", None)
        if not last or not text or self._STOP_WORDS_RE.match(text.strip()):
            return False
        _prev, at, seq = last
        return (time.monotonic() - at <= self.VOICE_CONTINUE_S
                and int(getattr(self, "_request_inflight_seq", 0) or 0) == int(seq))

    STUCK_AFTER_STOP_S = 8.0

    def _watch_stuck_request(self):
        """A stopped request that never comes back must not hold the orb.

        「先停一下吧」 was acknowledged, but the old request (a disk search) never
        returned, so the orb stayed busy and every later command - 「幫我開啟
        YouTube播放音樂」 twice - only got 「我先停下剛剛那件」 and nothing ran.
        """
        seq = int(getattr(self, "_request_inflight_seq", 0) or 0)
        if not seq:
            return
        self.after(int(self.STUCK_AFTER_STOP_S * 1000), lambda: self._abandon_stuck_request(seq))

    def _abandon_stuck_request(self, seq):
        if not self._busy or int(getattr(self, "_request_inflight_seq", 0) or 0) != seq:
            return                         # it finished (or a newer request owns the orb)
        # Invalidate the old request: its late reply is neither shown nor spoken.
        self._request_inflight_seq = 0
        self._voice_turn_seq += 1
        self.set_busy(False)
        self._interrupted = False
        try:
            self.panel.clear_thinking()
        except Exception:  # noqa: BLE001
            pass
        if self._pending_followup:
            self.panel._add("sys", "上一件事停不下來，我先放下它，改做你剛說的。")
            self._run_pending_followup()

    def _run_pending_followup(self):
        t = self._pending_followup
        if t:
            self._pending_followup = None
            # The interrupt path already rendered the user's message. Reusing
            # the same bubble avoids showing one spoken sentence twice.
            self.after(
                300,
                lambda: (
                    self.panel._send_text(t, display=False)
                    if not getattr(self, "_busy", False)
                    else None
                ),
            )

    def _poll_status(self):
        def work():
            st = "idle"
            try:
                with urllib.request.urlopen(BACKEND + "/api/runtime/status", timeout=2) as r:
                    payload = json.loads(r.read().decode())
                    s = str(payload.get("service_state", "")).lower()
                if s in ("busy", "working", "listening"):
                    st = "working"
            except Exception:  # noqa: BLE001
                st = "idle"
            self.after(0, lambda: setattr(self, "_sys_state", st))
        threading.Thread(target=work, daemon=True).start()
        self.after(2000, self._poll_status)

    def _prime_notifications(self):
        def work():
            notices = _get_unread_notifications()
            # Old notices are not replayed at start, but one from the last few minutes
            # is shown: a reminder that fired while the orb restarted was marked seen
            # and never appeared.
            ids = {n.get("id") for n in notices or [] if n.get("id") and not _recent_notice(n)
                   and (n.get("kind") or "") not in _ALWAYS_DELIVERED}
            if ids:
                self._seen_notifications.update(ids)
            self.after(5000, self._poll_notifications)
        threading.Thread(target=work, daemon=True).start()

    def _poll_notifications(self):
        unacked = list(getattr(self, "_unacked_notifications", set()))
        self._lost_poll_n = getattr(self, "_lost_poll_n", 0) + 1
        ask_lost = self._lost_poll_n % 2 == 1       # about every 16 s

        def work():
            for nid in unacked:                     # a receipt that did not get through
                if _ack_notification(nid):
                    self.after(0, lambda n=nid: self._unacked_notifications.discard(n))
            notices = _get_unread_notifications()
            if notices:
                self.after(0, lambda: self._show_notifications(notices))
            if ask_lost:
                ready = fetch_lost_replies()
                if ready:
                    self.after(0, lambda: self._show_lost_replies(ready))
        threading.Thread(target=work, daemon=True).start()
        self.after(8000, self._poll_notifications)

    def _ack_later(self, nid):
        _ack_in_background(self, nid)

    def _mark_notices_read(self):
        """The owner opened the panel (or typed in it): what it showed was seen. A mark the
        server did not take is kept and sent again the next time the owner opens it."""
        ids = list(getattr(self, "_shown_unread_notifications", set()))
        if not ids:
            return
        self._shown_unread_notifications.clear()
        self._save_state()

        def work():
            failed = [i for i in ids if not _read_notification(i)]
            if failed:
                def keep():
                    self._shown_unread_notifications.update(failed)
                    self._save_state()
                self.after(0, keep)
        threading.Thread(target=work, daemon=True).start()

    def _show_lost_replies(self, ready):
        for item in ready:
            text = str(item.get("text") or "").strip()
            if text:
                if item.get("lost"):
                    self.panel._add("sys", text)
                else:
                    self.panel._add("bot", "剛剛那個工作的結果：\n" + text)
                self._call_the_owner()
            # Shown (or nothing to show): only now is its request row forgotten.
            finish_lost_replies([item.get("request_id")])

    def _show_notifications(self, notices):
        for n in sorted(notices or [], key=lambda x: x.get("id") or 0):
            nid = n.get("id")
            if not nid or nid in self._seen_notifications:
                continue
            self._seen_notifications.add(nid)
            self._trim_seen_notifications()
            self._save_state()
            title = (n.get("title") or "").strip()
            body = (n.get("body") or "").strip()
            text = "\n".join(p for p in (title, body) if p).strip()
            if not text:
                # Acknowledged off the Tk thread, like the ones that are shown.
                _ack_in_background(self, nid)
                continue
            kind = n.get("kind") or "info"
            if kind in ("routine_done", "task_done"):
                self.panel._add("bot", text)
            else:
                self.panel._add("sys", text)
            if kind in _CALLS_THE_OWNER or kind in _ALWAYS_DELIVERED:
                self._call_the_owner()
            shown = getattr(self, "_shown_unread_notifications", None)
            if shown is not None:
                shown.add(nid)
                self._save_state()
            _ack_in_background(self, nid)

    def _call_the_owner(self):
        """A reminder was only written into the panel: with the panel closed and voice
        replies off it reached nobody (live test on 0.1.88, 2026-11-09). 小言 opens its own
        panel with the reminder in it (owner: 「希望用小言自己提醒」, not a Windows
        notification) and never takes the keyboard from the window the owner is typing in."""
        try:
            closed = self.panel.state() == "withdrawn"
        except Exception:  # noqa: BLE001
            return
        if closed:
            self.panel.show_without_focus()

    def _voice_watchdog(self):
        """看門狗:語音常駐開著、也登入了,但收聽執行緒卻死了(極端情況)→ 重啟它。
        內層迴圈已能自我復原;這是最後一道保險,確保放整晚後一定叫得動。"""
        try:
            if (self._authed and self._voice_standby and self._native_voice is not None
                    and not self._native_voice.is_alive()):
                old = self._native_voice
                try:
                    old.stop()
                except Exception:  # noqa: BLE001
                    pass
                self._native_voice = None
                self._start_native_voice(after=old)
            elif self._authed and self._voice_standby and self._native_voice is not None:
                try:
                    h = self._native_voice.health()
                except Exception:  # noqa: BLE001
                    h = {}
                if h.get("stale"):
                    try:
                        self._native_voice._log("watchdog restart stale health=%r" % (h,))
                        self._native_voice.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    old = self._native_voice
                    self._native_voice = None
                    self._voice_status("語音重新連線中…")
                    self._start_native_voice(after=old)
        except Exception:  # noqa: BLE001
            pass
        self.after(30000, self._voice_watchdog)   # 每 30 秒巡一次

    # ── modes ──
    def set_mode(self, mode, save=True):
        self._mode = mode if mode in _ALPHA else "normal"
        if self._mac:
            # Windows 的 alpha 是逐幀畫進 layered window;Mac 用視窗層級 -alpha。
            # 穿透模式 macOS Tk 無法真正點穿,以更淡的 alpha 誠實呈現(不宣稱能點穿)。
            self._mac_render.set_alpha(_ALPHA[self._mode])
        else:
            layered.set_clickthrough(self.hwnd, self._mode == "through")
        self._rest_dirty = True
        if save:
            self._save_state()

    def _let_clicks_through(self):
        """From the ball's own menu: once clicks go through it, the ball cannot be
        right-clicked to come back, so the way back is said (2026-10-22)."""
        self.set_mode("through")
        try:
            self.panel._add("sys", "對話球現在不擋滑鼠了，所以點不到它。要恢復：按螢幕右下角工具列的"
                                   "小言圖示 →「一般模式」。")
            self.panel.show()
        except Exception:  # noqa: BLE001 - the mode is set either way
            pass

    # ── 小言球顏色 (a user, 2026-11-02: 「希望可以改變小言球的顏色」) ──
    def set_tint(self, value):
        """Colour the ball (a name from render.TINTS or "#rrggbb"), redraw it and remember."""
        self._tint = render.set_tint(value)
        self._save_state()
        self._redraw_frames()

    def set_text_size(self, points):
        """How large the conversation's words are: remembered, and every message already
        on the panel is drawn again at the new size."""
        self._text_size = set_text_size(points)
        self._save_state()
        panel = getattr(self, "panel", None)
        if panel is None:
            return
        try:
            panel.entry.configure(font=_mf(12))
            panel.msgs.relayout(force=True)
        except Exception:  # noqa: BLE001 - the panel is closed or half-built: the next open draws it
            pass

    def pick_tint(self):
        from tkinter import colorchooser

        start = self._tint if self._tint.startswith("#") else "#3fa2f5"
        try:
            _rgb, chosen = colorchooser.askcolor(color=start, title="選小言球的顏色", parent=self)
        except Exception:  # noqa: BLE001 - no picker: nothing changes
            chosen = None
        if chosen:
            self.set_tint(str(chosen).lower())

    def _redraw_frames(self):
        """New frames for the current size and colour: the rest frame now, the rest loop in a thread."""
        if self._mac:
            self._photos = None
            self._rest_photo = self._mac_render.to_photo(render.render_rest(self._size))
            self._mac_render.show(self._rest_photo)
        else:
            self._bgra = None
            self._idle_bgra = []
            self._live = render.LiveOrb(self._size, self._live_ss(self._size))
            self._rest_bgra = layered.premultiplied_bgra(self._live.frame(self._pose))
        self._rest_dirty = True
        threading.Thread(target=self._prerender, daemon=True).start()

    # ── 大小:小(角落) ↔ 大(置中放大) ──
    def resize(self, name):
        self._dock_side = None
        self._size_name = "large" if name == "large" else "small"
        self._size = SIZE_LARGE if self._size_name == "large" else ORB
        left, top, right, bottom = self._monitor()
        if self._size_name == "large":
            self._place((left + right - self._size) // 2, (top + bottom - self._size) // 2)   # 置中
        else:
            self._place(min(self._x, right - self._size - 12), min(self._y, bottom - self._size - 52))
        # 立即用新尺寸的待命幀,活躍幀在執行緒重渲染
        self._redraw_frames()
        if self.panel.state() != "withdrawn":
            self.panel.place_near_orb()

    # ── 隱藏到工具列(系統匣) / 從工具列叫回 ──
    def hide_to_tray(self):
        self._hidden = True
        self.panel.hide()
        self.withdraw()

    def show_from_tray(self):
        self._hidden = False
        self.deiconify()
        self.lift()
        self._rest_dirty = True
        try:
            if self.panel.state() == "withdrawn":
                self.panel.show()
        except Exception:  # noqa: BLE001
            pass
        self.after(800, self._check_update)

    def start_instance_ipc(self, sock):
        """Listen for second-launch requests and bring this orb back instead.

        The 8806 socket is both the single-instance lock and a tiny localhost
        control channel. It must accept connections; otherwise repeated shortcut
        launches fill the listen backlog and later checks can falsely spawn a
        second orb that competes for mic/TTS/backend state.
        """
        self._instance_ipc_sock = sock
        if sock is None:
            return
        try:
            sock.settimeout(0.5)
        except Exception:  # noqa: BLE001
            pass

        def loop():
            while not self._instance_ipc_stop.is_set():
                try:
                    conn, _addr = sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                except Exception:  # noqa: BLE001
                    continue
                try:
                    data = conn.recv(64)
                    if not data or data.strip().lower().startswith(b"show"):
                        self.after(0, self.show_from_tray)
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass

        threading.Thread(target=loop, name="orb-single-instance-ipc", daemon=True).start()

    # ── name (single source of truth = server setting `assistant_nickname`,
    #    which the agent persona uses; the web settings page edits the same key) ──
    def set_name(self, n):
        self.name = n
        self._save_state()

        def push():
            try:
                body = json.dumps({"name": n}).encode()
                urllib.request.urlopen(urllib.request.Request(
                    BACKEND + "/api/settings/assistant-name", data=body,
                    headers={"Content-Type": "application/json"}), timeout=5)
            except Exception:  # noqa: BLE001 — name still works locally if server is down
                pass

        threading.Thread(target=push, daemon=True).start()

    def _fetch_server_name(self):
        def work():
            try:
                with urllib.request.urlopen(BACKEND + "/api/settings", timeout=5) as r:
                    d = json.loads(r.read().decode("utf-8"))
                self._user_title = (d.get("user_title") or "")[:40]   # 小言怎麼稱呼你
                nm = d.get("assistant_nickname")
                if nm and nm != self.name:
                    self.after(0, lambda: self._apply_name(nm))
                if self._user_title:
                    self._prewarm_voice_output()
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def _apply_name(self, nm):
        self.name = nm[:16]
        self._save_state()
        try:
            self.panel.refresh_name()
        except Exception:  # noqa: BLE001
            pass

    def set_user_title(self, title):
        """小言怎麼稱呼你(小明/老闆/空白=不稱呼)。存到後端 user_title,persona 會一字不差照用。"""
        self._user_title = (title or "").strip()[:40]
        self._prewarm_voice_output()

        def push():
            try:
                body = json.dumps({"title": self._user_title}).encode()
                urllib.request.urlopen(urllib.request.Request(
                    BACKEND + "/api/settings/user-title", data=body,
                    headers={"Content-Type": "application/json"}), timeout=5)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=push, daemon=True).start()

    def logout(self):
        """登出:官網 revoke token + 清本機 + 停語音,重跑授權關卡。"""
        threading.Thread(target=auth.logout, daemon=True).start()
        self._authed = False
        self._login_prompted = False
        try:
            self.panel.set_login_status(False)
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._native_voice:
                self._native_voice.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.panel._add("sys", "已登出。")
        except Exception:  # noqa: BLE001
            pass
        self.after(300, self._auth_gate)

    def change_key(self):
        """更換自備的 Gemini 金鑰:必須先登入,已登入才開金鑰輸入;沒登入→導到登入畫面。"""
        def work():
            r = auth.fetch_me()
            if r.get("ok"):
                li, cu, me = True, bool(r["user"].get("can_use", True)), r["user"]
            elif r.get("offline"):        # 有 token 但連不到官網 → 離線放行
                li, cu, me = True, True, r.get("user") or {}
            else:                          # 沒 token / 失效 → 先登入
                li, cu, me = False, False, {}
            self.after(0, lambda: self._show_onboarding(li, cu, False, me))
        threading.Thread(target=work, daemon=True).start()

    def open_member(self):
        """會員/方案:去官網會員頁。"""
        try:
            webbrowser.open(auth.SITE + "/member")
        except Exception:  # noqa: BLE001
            pass

    def open_settings(self):
        # 8800 已無網頁(Phase3 併入官網);設定=官網會員頁。
        try:
            webbrowser.open(auth.SITE + "/member")
        except Exception:  # noqa: BLE001
            pass

    def open_admin(self):
        """客服/管理員/超管:去官網後台(客服對話+用戶管理);已同機登入即免再登。"""
        try:
            webbrowser.open(auth.SITE + "/admin")
        except Exception:  # noqa: BLE001
            pass

    def open_skill_market(self):
        """技能市集:列出官網上別人分享的技能,一鍵下載安裝到本機。

        右鍵選單每按一次就開一個新視窗,可以無限疊上去。同一個東西只該有一個視窗:
        已經開著就把它拿到前面來。(更新視窗早就是這樣做的,這裡漏了。)
        """
        existing = getattr(self, "_skill_market_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.deiconify()
                existing.lift()
                existing.focus_force()
                return
        except tk.TclError:
            pass
        dlg = tk.Toplevel(self)
        self._skill_market_dialog = dlg
        dlg.overrideredirect(True)
        dlg.attributes("-topmost", True)
        dlg.config(bg=P_LINE)
        W, H = 380, 460
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        x = min(max(self._x + self._size // 2 - W // 2, 12), sw - W - 12)
        y = min(max(self._y - H - 12, 12), sh - H - 12)
        dlg.geometry(f"{W}x{H}+{x}+{y}")
        dlg.after(30, lambda: _round_corners(dlg, 18))
        inner = tk.Frame(dlg, bg=P_BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        bar = tk.Frame(inner, bg=P_BAR, height=42)
        bar.pack(fill="x")
        _orb_avatar(bar, 22).pack(side="left", padx=(14, 7), pady=10)
        tk.Label(bar, text="技能市集", bg=P_BAR, fg=CYAN,
                 font=("Microsoft JhengHei", 12, "bold")).pack(side="left", pady=9)
        _make_draggable(dlg, bar)
        tk.Button(bar, text="✕", bg=P_BAR, fg=SUB, bd=0, activebackground=P_LINE,
                  activeforeground="white", font=("Segoe UI", 11), cursor="hand2",
                  command=dlg.destroy).pack(side="right", padx=10)
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        hint = tk.Label(inner, text="正在載入…", bg=P_BG, fg=SUB,
                        font=("Microsoft JhengHei", 10))
        hint.pack(anchor="w", padx=18, pady=(10, 4))
        # 可捲動的技能清單
        wrap = tk.Frame(inner, bg=P_BG)
        wrap.pack(fill="both", expand=True, padx=8, pady=(0, 10))
        cv = tk.Canvas(wrap, bg=P_BG, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        col = tk.Frame(cv, bg=P_BG)
        cv.create_window((0, 0), window=col, anchor="nw", width=W - 40)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        col.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))

        def _wheel(event):
            cv.yview_scroll(int(-event.delta / 120), "units")
            return "break"

        # Bound on the window, not with bind_all. bind_all writes into one slot the whole
        # application shares, and the chat panel calls unbind_all("<MouseWheel>") every
        # time the pointer leaves it -- which deleted this binding, so the list stopped
        # scrolling as soon as the mouse had been over the chat panel once.
        # A toplevel is in the bindtags of everything inside it, so this one binding
        # catches the wheel over the cards themselves, which is where the pointer
        # actually is. Enter/Leave on the canvas would not: moving onto a card fires
        # Leave on the canvas underneath it.
        dlg.bind("<MouseWheel>", _wheel)

        def later(fn):
            """On the Tk thread, and only while the market is still open: a reply that
            arrived after the owner closed it raised TclError on a destroyed widget."""
            def run():
                try:
                    if dlg.winfo_exists():
                        fn()
                except tk.TclError:
                    pass
            self._on_tk_thread(run)

        def brain_get(path):
            with urllib.request.urlopen(BACKEND + path, timeout=12) as r:
                return json.loads(r.read().decode("utf-8"))

        def brain_post(path, payload):
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(BACKEND + path, data=body,
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))

        def install_from_file():
            """Install a .zip downloaded from the website.

            The site offers 「下載技能檔」 and the local API has accepted a zip for a
            while, but nothing in any UI reached it -- so a downloaded skill file was
            a dead end. This is the other half of that download.
            """
            from tkinter import filedialog

            path = filedialog.askopenfilename(
                parent=dlg, title="選擇技能檔",
                filetypes=[("小言技能檔", "*.zip"), ("所有檔案", "*.*")])
            if not path:
                return
            hint.config(text="正在讀取 " + os.path.basename(path) + " …")

            def confirm_then_install(preview):
                """The importer refuses without consent; this is where consent is given.

                Posting owner_confirmed straight away would walk past the one gate
                that exists to show the owner what a downloaded skill may touch.
                """
                skill = preview.get("skill") or {}
                name = str(skill.get("name") or "這個技能")
                perms = [str(x) for x in (skill.get("permissions") or [])]
                body = "要安裝「" + name + "」嗎？"
                if skill.get("description"):
                    body += chr(10) + str(skill["description"])[:120]
                body += chr(10) * 2 + (
                    "它會用到：" + "、".join(perms[:6]) if perms
                    else "它沒有宣告任何額外權限。")
                from tkinter import messagebox

                if not messagebox.askyesno("安裝技能", body, parent=dlg):
                    hint.config(text="沒有安裝。")
                    return
                hint.config(text="正在安裝 " + name + " …")

                def work_install():
                    try:
                        result = _post_skill_zip(BACKEND + "/api/skills/install-zip", path,
                                                 owner_confirmed=True)
                        ok = bool(result.get("ok"))
                        reason = str(result.get("reason") or result.get("error") or "")
                    except Exception as exc:  # noqa: BLE001
                        ok, reason = False, type(exc).__name__
                    later(lambda: hint.config(
                        text=("已安裝「" + name + "」，直接叫它就會用。") if ok
                        else _skill_market_error_text(reason)))

                threading.Thread(target=work_install, daemon=True).start()

            def work():
                try:
                    preview = _post_skill_zip(BACKEND + "/api/skills/install-zip", path,
                                              owner_confirmed=False)
                except Exception as exc:  # noqa: BLE001
                    preview = {"ok": False, "reason": type(exc).__name__}

                def done():
                    reason = str(preview.get("reason") or "")
                    # The importer answers a preview request with ok=False plus the
                    # skill it read. That is the thing to show, not an error.
                    if reason == "owner_confirmation_required" and preview.get("skill"):
                        confirm_then_install(preview)
                        return
                    if preview.get("ok"):
                        hint.config(text="技能檔安裝好了。")
                        return
                    hint.config(text=_skill_market_error_text(reason))

                later(done)

            threading.Thread(target=work, daemon=True).start()

        tk.Button(inner, text="從檔案安裝…", command=install_from_file, bd=0, cursor="hand2",
                  bg=P_LINE, fg=CYAN, activebackground=CYAN, activeforeground=P_BG,
                  font=("Microsoft JhengHei", 9), padx=10,
                  ).pack(anchor="w", padx=18, pady=(0, 6))

        def install(sid, name, btn):
            btn.config(text="安裝中…", state="disabled")

            def work():
                reason = ""
                try:
                    res = brain_post("/api/skills/market-install", {"id": sid})
                    ok = bool(res.get("ok"))
                    reason = str(res.get("reason") or res.get("error") or "")
                except Exception:  # noqa: BLE001
                    ok = False
                    reason = "market_unreachable"

                def done():
                    btn.config(
                        text=("已安裝 ✓" if ok else "重試"),
                        state=("disabled" if ok else "normal"),
                        fg=(CYAN if ok else INK))
                    if not ok:
                        hint.config(text=_skill_market_error_text(reason))

                later(done)

            threading.Thread(target=work, daemon=True).start()

        def render(skills):
            for w in col.winfo_children():
                w.destroy()
            if not skills:
                hint.config(text="目前市集還沒有技能。到對話裡教小言一個,它會問你要不要分享到這裡。")
                return
            hint.config(text=f"共 {len(skills)} 個技能 · 點「安裝」下載到本機")
            for s in skills:
                card = tk.Frame(col, bg=P_BAR, highlightthickness=1, highlightbackground=P_LINE)
                card.pack(fill="x", pady=5, padx=4)
                top = tk.Frame(card, bg=P_BAR)
                top.pack(fill="x", padx=12, pady=(10, 2))
                tk.Label(top, text=s.get("name") or "（未命名）", bg=P_BAR, fg=INK,
                         font=("Microsoft JhengHei", 12, "bold")).pack(side="left")
                btn = tk.Button(top, text="安裝", bd=0, cursor="hand2", bg=P_LINE, fg=CYAN,
                                activebackground=CYAN, activeforeground=P_BG,
                                font=("Microsoft JhengHei", 10, "bold"), padx=12)
                btn.pack(side="right")
                btn.config(command=lambda sid=s.get("id"), nm=s.get("name"), b=btn: install(sid, nm, b))
                desc = (s.get("description") or "").strip() or "（沒有說明）"
                tk.Label(card, text=desc, bg=P_BAR, fg=SUB, justify="left", anchor="w",
                         wraplength=W - 80, font=("Microsoft JhengHei", 9)).pack(
                    fill="x", padx=12, pady=(0, 6))
                taken = int(s.get("downloads") or 0)
                tk.Label(card, text=(f"by {s.get('author_name') or '匿名'}　·　"
                                     + (f"↓ {taken}" if taken else "還沒有人下載")),
                         bg=P_BAR, fg=SUB, font=("Microsoft JhengHei", 8)).pack(
                    anchor="w", padx=12, pady=(0, 10))

        def load():
            try:
                d = brain_get("/api/skills/market")
                skills = d.get("skills") or []
                err = None if d.get("ok") else d.get("reason")
            except Exception as e:  # noqa: BLE001
                skills, err = [], type(e).__name__
            if err and not skills:
                later(lambda: hint.config(text=_skill_market_error_text(err)))
                return
            later(lambda: render(skills))

        threading.Thread(target=load, daemon=True).start()

    def open_my_skills(self):
        """「我的技能／工作流」: what 小言 has learned to do on THIS computer.

        Everything here already existed behind the API and could only be reached by
        talking: a taught skill, and now a flow 小言 drafted itself. A thing that runs
        on the owner's computer, on a schedule, that they cannot look at, is not
        something they can be asked to trust - and the teaching reply pointed at a
        「設定 → 我的技能」 page that never existed.
        """
        existing = getattr(self, "_my_skills_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.deiconify()
                existing.lift()
                existing.focus_force()
                return
        except tk.TclError:
            pass
        dlg = tk.Toplevel(self)
        self._my_skills_dialog = dlg
        dlg.overrideredirect(True)
        dlg.attributes("-topmost", True)
        dlg.config(bg=P_LINE)
        W, H = 400, 500
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
        x = min(max(self._x + self._size // 2 - W // 2, 12), sw - W - 12)
        y = min(max(self._y - H - 12, 12), sh - H - 12)
        dlg.geometry(f"{W}x{H}+{x}+{y}")
        dlg.after(30, lambda: _round_corners(dlg, 18))
        inner = tk.Frame(dlg, bg=P_BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        bar = tk.Frame(inner, bg=P_BAR, height=42)
        bar.pack(fill="x")
        _orb_avatar(bar, 22).pack(side="left", padx=(14, 7), pady=10)
        tk.Label(bar, text="我的技能／工作流", bg=P_BAR, fg=CYAN,
                 font=("Microsoft JhengHei", 12, "bold")).pack(side="left", pady=9)
        _make_draggable(dlg, bar)
        tk.Button(bar, text="✕", bg=P_BAR, fg=SUB, bd=0, activebackground=P_LINE,
                  activeforeground="white", font=("Segoe UI", 11), cursor="hand2",
                  command=dlg.destroy).pack(side="right", padx=10)
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        hint = tk.Label(inner, text="正在讀取…", bg=P_BG, fg=SUB, wraplength=W - 40,
                        justify="left", font=("Microsoft JhengHei", 9))
        hint.pack(anchor="w", padx=18, pady=(10, 4))
        wrap = tk.Frame(inner, bg=P_BG)
        wrap.pack(fill="both", expand=True, padx=8, pady=(0, 10))
        cv = tk.Canvas(wrap, bg=P_BG, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=cv.yview)
        col = tk.Frame(cv, bg=P_BG)
        cv.create_window((0, 0), window=col, anchor="nw", width=W - 40)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        col.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        dlg.bind("<MouseWheel>", lambda e: (cv.yview_scroll(int(-e.delta / 120), "units"), "break")[1])

        def get(path_):
            with urllib.request.urlopen(BACKEND + path_, timeout=12) as r:
                return json.loads(r.read().decode("utf-8"))

        def post(path_, payload, timeout=30):
            body = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(BACKEND + path_, data=body,
                                         headers={"Content-Type": "application/json"},
                                         method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))

        def delete(path_):
            req = urllib.request.Request(BACKEND + path_, method="DELETE")
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))

        def ask(title, body):
            from tkinter import messagebox

            return bool(messagebox.askyesno(title, body, parent=dlg))

        def alive():
            try:
                return bool(dlg.winfo_exists())
            except tk.TclError:
                return False

        def report(text):
            """Say what happened and refresh - without blocking the orb on HTTP.

            `self.after` runs on the Tk main thread, so calling load() there froze
            the whole orb for as long as the backend took to answer (up to 24 s with
            the backend stopped).
            """
            def show():
                if not alive():
                    return
                try:
                    hint.config(text=text)
                except tk.TclError:
                    return
                threading.Thread(target=load, daemon=True).start()

            self.after(0, show)

        def run_flow(name, btn):
            if not ask("跑一次流程", f"現在就跑「{name}」嗎？{chr(10)}"
                                     "每一步都會照平常的規矩做，需要確認的步驟還是會問你。"):
                return
            btn.config(text="跑…", state="disabled")

            def work():
                try:
                    res = post("/api/flows/run", {"name": name}, timeout=600)
                    done = len(res.get("completed_steps") or [])
                    total = res.get("total_steps") or 0
                    if res.get("ok"):
                        text = f"「{name}」跑完了，{total} 步都完成。"
                    elif res.get("outcome") == "waiting":
                        text = (f"「{name}」做到第 {done + 1} 步就停下來等你點頭。"
                                "那一步要確認，在對話裡說「跑{0}流程」我才問得到你。".format(name))
                    else:
                        text = f"「{name}」做到第 {done} 步（共 {total} 步）就停了。"
                except Exception as exc:  # noqa: BLE001
                    text = f"沒能跑「{name}」（{type(exc).__name__}）。"
                report(text)

            threading.Thread(target=work, daemon=True).start()

        def delete_flow(name):
            if not ask("刪掉流程", f"要刪掉「{name}」流程嗎？這個動作沒辦法復原。"):
                return

            def work():
                try:
                    post("/api/flows/delete", {"name": name, "owner_confirmed": True})
                    text = f"「{name}」流程刪掉了。"
                except Exception as exc:  # noqa: BLE001
                    text = f"沒能刪掉「{name}」（{type(exc).__name__}）。"
                report(text)

            threading.Thread(target=work, daemon=True).start()

        def toggle_skill(sid, name, enabled):
            def work():
                try:
                    post(f"/api/skills/{urllib.parse.quote(sid, safe='')}/enabled", {"enabled": enabled})
                    text = f"「{name}」{'開啟' if enabled else '關閉'}了。"
                except Exception as exc:  # noqa: BLE001
                    text = f"沒能改「{name}」（{type(exc).__name__}）。"
                report(text)

            threading.Thread(target=work, daemon=True).start()

        def delete_skill(sid, name):
            if not ask("刪掉技能", f"要刪掉「{name}」嗎？這個動作沒辦法復原。"):
                return

            def work():
                try:
                    delete(f"/api/skills/{urllib.parse.quote(sid, safe='')}?owner_confirmed=true")
                    text = f"「{name}」刪掉了。"
                except Exception as exc:  # noqa: BLE001
                    text = f"沒能刪掉「{name}」（{type(exc).__name__}）。"
                report(text)

            threading.Thread(target=work, daemon=True).start()

        def _card(title, subtitle):
            card = tk.Frame(col, bg=P_BAR, highlightthickness=1, highlightbackground=P_LINE)
            card.pack(fill="x", pady=5, padx=4)
            top = tk.Frame(card, bg=P_BAR)
            top.pack(fill="x", padx=12, pady=(10, 2))
            tk.Label(top, text=title, bg=P_BAR, fg=INK,
                     font=("Microsoft JhengHei", 11, "bold")).pack(side="left")
            if subtitle:
                tk.Label(top, text=subtitle, bg=P_BAR, fg=SUB,
                         font=("Microsoft JhengHei", 8)).pack(side="left", padx=(8, 0))
            return card, top

        def _mini(parent, text, cmd, danger=False):
            b = tk.Button(parent, text=text, bd=0, cursor="hand2", bg=P_LINE,
                          fg=("#C0504D" if danger else CYAN), activebackground=P_LINE,
                          font=("Microsoft JhengHei", 9), padx=8, command=cmd)
            b.pack(side="right", padx=(6, 0))
            return b

        def _when(iso):
            raw = str(iso or "")
            return raw.replace("T", " ")[:16] if raw else ""

        def render(flows, skills, problem=""):
            for w in col.winfo_children():
                w.destroy()
            if problem:
                hint.config(text=problem)
            else:
                hint.config(text=f"工作流 {len(flows)} 個 · 技能 {len(skills)} 個。"
                                 "工作流是照順序做的一串事；技能是它學會的一件事。")
            if not flows and not skills:
                tk.Label(col, text="還沒有任何工作流或技能。"
                                   f"{chr(10)}在對話裡說「建立一個流程叫週報，幫我整理每週的帶看紀錄」，"
                                   "它會先把步驟列給你看，你說可以才會存起來。",
                         bg=P_BG, fg=SUB, justify="left", wraplength=W - 60,
                         font=("Microsoft JhengHei", 9)).pack(anchor="w", padx=14, pady=10)
                return
            for f in flows:
                name = f.get("name") or "（未命名）"
                steps = f.get("steps") or []
                card, top = _card(name, f"{len(steps)} 步")
                _mini(top, "刪掉", lambda n=name: delete_flow(n), danger=True)
                run_btn = _mini(top, "跑一次", lambda: None)
                run_btn.config(command=lambda n=name, b=run_btn: run_flow(n, b))
                body = chr(10).join(f"{i}. {t}" for i, t in enumerate(steps, 1))
                tk.Label(card, text=body, bg=P_BAR, fg=INK, justify="left", anchor="w",
                         wraplength=W - 80, font=("Microsoft JhengHei", 9)).pack(
                    fill="x", padx=12, pady=(2, 4))
                ran = int(f.get("run_count") or 0)
                last = _when(f.get("last_run_at"))
                told = (f"跑過 {ran} 次 · 上次 {last}"
                        + (f" · {f.get('last_outcome')}" if f.get("last_outcome") else "")
                        ) if ran else "還沒跑過"
                tk.Label(card, text=told, bg=P_BAR, fg=SUB,
                         font=("Microsoft JhengHei", 8)).pack(anchor="w", padx=12, pady=(0, 10))
            for sk in skills:
                name = sk.get("name") or sk.get("id") or "（未命名）"
                sid = sk.get("id") or ""
                on = bool(sk.get("enabled", True))
                card, top = _card(name, "開啟中" if on else "已關閉")
                _mini(top, "刪掉", lambda i=sid, n=name: delete_skill(i, n), danger=True)
                _mini(top, "關閉" if on else "開啟",
                      lambda i=sid, n=name, e=on: toggle_skill(i, n, not e))
                desc = (sk.get("description") or "").strip() or "（沒有說明）"
                tk.Label(card, text=desc, bg=P_BAR, fg=SUB, justify="left", anchor="w",
                         wraplength=W - 80, font=("Microsoft JhengHei", 9)).pack(
                    fill="x", padx=12, pady=(0, 10))

        def load():
            flows, skills, problem = [], [], ""
            try:
                flows = (get("/api/flows") or {}).get("flows") or []
            except Exception as exc:  # noqa: BLE001
                problem = f"讀不到工作流（{type(exc).__name__}）。小言的大腦可能還沒啟動。"
            try:
                skills = (get("/api/skills") or {}).get("skills") or []
            except Exception as exc:  # noqa: BLE001
                problem = problem or f"讀不到技能（{type(exc).__name__}）。"

            def draw():
                if not alive():
                    return
                try:
                    render(flows, skills, problem)
                except tk.TclError:
                    pass          # the owner closed it while this was in flight

            self.after(0, draw)

        threading.Thread(target=load, daemon=True).start()

    # ── geometry / state ──
    def _place(self, x, y):
        # track the intended position; winfo_x/y is 0 until the window is mapped, so
        # _save_state must NOT read it (that clobbered the saved position to 0,0).
        # Held to the monitor its centre is over, so it can be dragged onto another one.
        left, top, right, bottom = _monitor_rect(self, x + self._size / 2, y + self._size / 2)
        max_x = max(left, right - self._size)
        max_y = max(top, bottom - self._size)
        self._x, self._y = min(max(int(x), left), max_x), min(max(int(y), top), max_y)
        self.geometry(f"{self._size}x{self._size}+{self._x}+{self._y}")

    def _monitor(self, *, work: bool = False) -> tuple[int, int, int, int]:
        """The monitor the orb is on now: (left, top, right, bottom)."""
        return _monitor_rect(self, self._x + self._size / 2, self._y + self._size / 2, work=work)

    def _load_state(self):
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        d = {"x": sw - ORB - 12, "y": sh - ORB - 52, "mode": "normal", "name": "小言",
             "voice": True, "voice_standby": True, "remote_control": True,
             "voiceprint_offered": False, "seen_notifications": [], "shown_unread_notifications": []}
        try:
            with open(_STATE_FILE, "r", encoding="utf-8") as f:
                s = json.load(f)
            # A spot on the second monitor is kept; if that monitor is gone, the
            # nearest one takes the orb back.
            x, y = int(s.get("x", d["x"])), int(s.get("y", d["y"]))
            left, top, right, bottom = _monitor_rect(self, x + ORB / 2, y + ORB / 2)
            d["x"] = min(max(x, left), right - ORB)
            d["y"] = min(max(y, top), bottom - ORB)
            if s.get("mode") in _ALPHA:
                d["mode"] = s["mode"]
            d["name"] = (s.get("name") or "小言")[:16]
            d["voice"] = bool(s.get("voice", True))
            d["voice_standby"] = bool(s.get("voice_standby", True))
            d["remote_control"] = bool(s.get("remote_control", True))
            d["voiceprint_offered"] = bool(s.get("voiceprint_offered", False))
            if render.tint_of(s.get("tint")) is not None:
                d["tint"] = s["tint"]
            d["text_size"] = s.get("text_size", 0)
            if s.get("docked") in ("left", "right"):
                d["docked"] = s["docked"]
            seen = s.get("seen_notifications") or []
            if isinstance(seen, list):
                d["seen_notifications"] = [x for x in seen[-200:] if isinstance(x, int)]
            unread = s.get("shown_unread_notifications") or []
            if isinstance(unread, list):
                d["shown_unread_notifications"] = [x for x in unread[-200:]
                                                   if isinstance(x, int) and not isinstance(x, bool)]
        except Exception:  # noqa: BLE001
            pass
        return d

    def _trim_seen_notifications(self):
        if len(self._seen_notifications) <= 200:
            return
        self._seen_notifications = set(sorted(self._seen_notifications)[-200:])

    def _save_state(self):
        try:
            os.makedirs(_DATA, exist_ok=True)
            with open(_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": self._x, "y": self._y, "mode": self._mode, "name": self.name,
                           "voice": self.voice, "voice_standby": self._voice_standby,
                           "remote_control": self._remote_control,
                           "voiceprint_offered": getattr(self, "_voiceprint_offered", False),
                           "tint": getattr(self, "_tint", render.DEFAULT_TINT),
                           "text_size": getattr(self, "_text_size", 0),
                           "docked": getattr(self, "_dock_side", None),
                           "seen_notifications": sorted(getattr(self, "_seen_notifications", set()))[-200:],
                           "shown_unread_notifications":
                               sorted(getattr(self, "_shown_unread_notifications", set()))[-200:]},
                          f, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass

    def _snap(self):
        left, top, right, bottom = self._monitor()
        sz = self._size
        x, y = self._x, self._y
        x = left + MARGIN if x < left + SNAP else (right - sz - MARGIN if x + sz > right - SNAP else x)
        y = top + MARGIN if y < top + SNAP else (bottom - sz - MARGIN if y + sz > bottom - SNAP else y)
        self._place(x, y)

    # ── drag vs click ──
    def _press_(self, e):
        self._press = (e.x_root, e.y_root, self._x, self._y)
        self._moved = False
        self._drag_path = [(e.x_root, e.y_root)]

    def _drag_(self, e):
        if not self._press:
            return
        dx, dy = e.x_root - self._press[0], e.y_root - self._press[1]
        if abs(dx) > 3 or abs(dy) > 3:
            self._moved = True
            self._dock_side = None
        self._drag_path.append((e.x_root, e.y_root))
        self._place(self._press[2] + dx, self._press[3] + dy)

    def _release_(self, e):
        path = getattr(self, "_drag_path", [])
        if self._moved and region_capture.is_closed_loop(path):
            # 圈選問: the orb went around something - put it back and take that area.
            start = self._press
            self._place(start[2], start[3])
            self._capture_loop(region_capture.bbox_of(path))
        elif self._moved and not self._mac and self._pushed_into_edge(e.x_root):
            self.dock(self._pushed_into_edge(e.x_root))
        elif self._moved:
            self._snap()
            self._save_state()
            if self.panel.state() != "withdrawn":
                self.panel.place_near_orb()
        else:
            self.panel.toggle()
        self._press = None
        self._drag_path = []

    # ── 收到螢幕邊緣 ──
    DOCK_HIDE_DELAY_S = 1.5

    def _pushed_into_edge(self, cursor_x):
        """Dropping the orb with the pointer against the left/right edge tucks it in."""
        # The outer edges of the whole desktop: at the edge between two monitors the
        # pointer simply carries on to the other one.
        left, _top, right, _bottom = _virtual_screen(self)
        if cursor_x <= left + 2:
            return "left"
        if cursor_x >= right - 3:
            return "right"
        return None

    def _dock_positions(self, side):
        """(shown_x, tucked_x): tucked leaves a strip of the ring on screen."""
        # The monitor it docked on, remembered: tucked, its centre is past that edge.
        left, _top, right, _bottom = getattr(self, "_dock_rect", None) or self._monitor()
        sz = self._size
        peek = max(18, int(sz * 0.2))
        if side == "left":
            return left + MARGIN, left - (sz - peek)
        return right - sz - MARGIN, right - peek

    def dock(self, side=None):
        if self._mac:
            return
        self._dock_rect = self._monitor()
        if side not in ("left", "right"):
            left, _top, right, _bottom = self._dock_rect
            v_left, _vt, v_right, _vb = _virtual_screen(self)
            # Tuck into an edge of the whole desktop, not the one shared with another monitor.
            outer = [s for s, edge, v in (("left", left, v_left), ("right", right, v_right))
                     if edge == v]
            nearest = "left" if self._x + self._size / 2 < (left + right) / 2 else "right"
            side = nearest if nearest in outer or not outer else outer[0]
        self._dock_side = side
        self._dock_out = True
        self._place(self._dock_positions(side)[0], self._y)
        self._save_state()
        self._dock_hide_at = time.monotonic() + self.DOCK_HIDE_DELAY_S
        if self.panel.state() != "withdrawn":
            self.panel.place_near_orb()

    def undock(self):
        if self._dock_side is None:
            return
        side = self._dock_side
        self._dock_side = None
        self._slide_to(self._dock_positions(side)[0])
        self._dock_out = True
        self._save_state()

    def _dock_enter(self, _e=None):
        self._dock_hover = True

    def _dock_leave(self, _e=None):
        self._dock_hover = False
        self._dock_hide_at = time.monotonic() + self.DOCK_HIDE_DELAY_S

    def _dock_tick(self, active):
        """Slide out while hovered, talking, thinking or with the panel open."""
        side = self._dock_side
        if side is None or self._press:
            return
        panel_open = self.panel.state() != "withdrawn"
        want_out = self._dock_hover or active or panel_open
        shown_x, tucked_x = self._dock_positions(side)
        if want_out:
            self._dock_hide_at = time.monotonic() + self.DOCK_HIDE_DELAY_S
            if not self._dock_out:
                self._dock_out = True
                self._slide_to(shown_x)
        elif self._dock_out and time.monotonic() >= self._dock_hide_at:
            self._dock_out = False
            self._slide_to(tucked_x)

    def _slide_to(self, target_x, steps=8):
        if self._dock_anim is not None:
            try:
                self.after_cancel(self._dock_anim)
            except Exception:  # noqa: BLE001
                pass
        start = self._x

        def step(i=1):
            t = i / steps
            ease = 1 - (1 - t) ** 3
            self._set_x(int(start + (target_x - start) * ease))
            if i < steps:
                self._dock_anim = self.after(16, lambda: step(i + 1))
            else:
                self._dock_anim = None
        step()

    def _set_x(self, x):
        """Like _place, but may leave the orb partly off screen (tucked)."""
        self._x = int(x)
        self.geometry(f"{self._size}x{self._size}+{self._x}+{self._y}")

    # ── 圈選問 ──
    def _capture_loop(self, bbox):
        panel_open = self.panel.state() != "withdrawn"
        self.withdraw()
        if panel_open:
            self.panel.hide()

        def grab():
            try:
                img = region_capture.capture(bbox, pad=region_capture.PAD)
            except Exception:  # noqa: BLE001
                img = None
            self.deiconify()
            self._rest_dirty = True
            if img is None:
                if panel_open:
                    self.panel.show()
                return
            self._region_taken(img)
        self.update_idletasks()
        self.after(180, grab)             # let the orb and panel actually leave the screen

    def start_region_ask(self):
        """Menu: freeze the screen and let the user box or circle an area."""
        if self._mac:
            return
        panel_open = self.panel.state() != "withdrawn"
        self.withdraw()
        self.panel.hide()

        def cancelled():
            self.deiconify()
            self._rest_dirty = True
            if panel_open:
                self.panel.show()

        def done(img):
            self.deiconify()
            self._rest_dirty = True
            self._region_taken(img)

        def open_selector():
            try:
                region_capture.RegionSelector(self, done, cancelled)
            except Exception:  # noqa: BLE001
                cancelled()
        self.after(180, open_selector)

    def _region_taken(self, img):
        """Save the crop, upload it like any attachment, and wait for the question."""
        import tempfile

        self.panel.show()
        self.panel._add("sys", "已圈選這塊畫面，直接問我它的事（例如：這是什麼、幫我翻譯）。")
        thumb = img.copy()
        thumb.thumbnail((56, 40))
        try:
            path = region_capture.save(img, Path(tempfile.gettempdir()) / "xiaoyan_captures")
        except Exception:  # noqa: BLE001
            self.panel._add("sys", "圈選的畫面沒能存下來，請再試一次。")
            return

        def work():
            try:
                r = _upload_file(str(path), self.panel.conv_id)
            except Exception:  # noqa: BLE001
                r = {"ok": False}
            finally:
                try:
                    path.unlink()
                except OSError:
                    pass
            if r.get("ok") and r.get("path"):
                self.after(0, lambda: self.panel.add_capture(r["path"], thumb))
            else:
                self.after(0, lambda: self.panel._add(
                    "sys", "圈選的畫面沒能交給小言（請確認小言已啟動），請再試一次。"))
        threading.Thread(target=work, daemon=True).start()

    def _menu(self, e):
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="檢查更新", command=lambda: self._check_update(force=True))
        m.add_separator()
        # 身分(同步自官網):是幕僚就顯示角色 + 給後台入口,系統自動判定不需另外登入
        if self._authed and auth.is_staff():
            who = auth.user_name() or auth.user_email()
            m.add_command(label=f"　{auth.role_label()}　{who}", state="disabled")
            m.add_command(label="客服後台", command=self.open_admin)
            m.add_separator()
        m.add_command(label="開啟對話", command=self.panel.show)
        if not self._mac:
            m.add_command(label="圈選畫面提問", command=self.start_region_ask)
        m.add_command(label=("語音常駐：開（點此關閉）" if self._voice_standby else "語音常駐：關（點此開啟）"),
                      command=self._toggle_voice_standby)
        try:
            from app.voice import voiceprint as _vp
            profile = _vp.load_profile()
        except Exception:  # noqa: BLE001
            profile = None
        if profile is None:
            m.add_command(label="錄製我的聲紋（只聽我的聲音）", command=self.start_voiceprint)
        else:
            # No on/off switch: once a voiceprint is recorded, checking the voice is
            # simply how listening works (the owner's ask). Re-record or delete it.
            m.add_command(label="重新錄製聲紋", command=self.start_voiceprint)
            m.add_command(label="刪除我的聲紋", command=self._forget_voiceprint)
        m.add_command(label=("手機遙控：開（點此關閉）" if self._remote_control else "手機遙控：關（點此開啟）"),
                      command=self._toggle_remote_control)
        m.add_command(label="我的技能／工作流", command=self.open_my_skills)
        m.add_command(label="技能市集", command=self.open_skill_market)
        m.add_command(label="會員／方案", command=self.open_member)
        m.add_command(label="更換 AI 金鑰／切換大腦", command=self.change_key)
        m.add_command(label="幫小言改名", command=self.panel.rename)
        colours = tk.Menu(m, tearoff=0)
        for name in render.TINTS:
            colours.add_command(label=("✓ " if name == self._tint else "　 ") + name,
                                command=lambda n=name: self.set_tint(n))
        colours.add_separator()
        colours.add_command(label=("✓ " if self._tint.startswith("#") else "　 ") + "自訂顏色…",
                            command=self.pick_tint)
        m.add_cascade(label="小言球顏色", menu=colours)
        sizes = tk.Menu(m, tearoff=0, **_MENU_LOOK)
        for label, points in TEXT_SIZES:
            sizes.add_command(label=("✓ " if points == getattr(self, "_text_size", 0) else "　 ") + label,
                              command=lambda p=points: self.set_text_size(p))
        m.add_cascade(label="對話文字大小", menu=sizes)
        m.add_command(label="意見回饋", command=self.open_feedback)
        m.add_command(label="回報問題", command=self.open_problem_report)
        m.add_separator()
        m.add_command(label="一般模式", command=lambda: self.set_mode("normal"))
        m.add_command(label="背景模式（淡化）", command=lambda: self.set_mode("ambient"))
        m.add_command(label="不擋滑鼠（可以點到後面的東西）", command=self._let_clicks_through)
        m.add_separator()
        if self._size_name == "large":
            m.add_command(label="縮小", command=lambda: self.resize("small"))
        else:
            m.add_command(label="放大（置中）", command=lambda: self.resize("large"))
        if not self._mac:
            if self._dock_side:
                m.add_command(label="從螢幕邊緣拿出來", command=self.undock)
            else:
                m.add_command(label="收到螢幕邊緣", command=self.dock)
        m.add_command(label="隱藏到工具列", command=self.hide_to_tray)
        m.add_separator()
        if self._authed:
            m.add_command(label="登出", command=self.logout)
        m.add_command(label="結束小言對話球", command=lambda: self._quit("ball_menu"))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            # 一定要釋放 grab,否則殘留的選單 grab 會讓之後的右鍵/點擊失效(就是「右鍵沒反應」)
            m.grab_release()
            self.after(200, m.destroy)            # 用完銷毀,避免選單物件累積

    # ── tray ──
    def _start_tray(self):
        self._tray = tray.Tray(
            tooltip=f"{self.name}對話球", icon_path=_ICON,
            on_open=lambda: self.after(0, lambda: (self.show_from_tray(), self.panel.show())),
            on_set_mode=lambda mode: self.after(0, lambda: self.set_mode(mode)),
            on_settings=lambda: self.after(0, self.open_settings),
            on_quit=lambda: self.after(0, lambda: self._quit("tray_menu")),
            get_mode=lambda: self._mode,
            on_show=lambda: self.after(0, self.show_from_tray),
            on_resize=lambda name: self.after(0, lambda: self.resize(name)))
        threading.Thread(target=self._tray.run, name="orb-tray", daemon=True).start()

    def _quit(self, reason: str = "unknown"):
        exit_log.exited(reason)
        self._save_state()
        problem_reporting.mark_clean_shutdown()
        try:
            if self._native_voice:
                self._native_voice.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._tray.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._instance_ipc_stop.set()
            if self._instance_ipc_sock is not None:
                self._instance_ipc_sock.close()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()

    def _problem_result(self, message: str) -> None:
        try:
            self.panel._add("sys", message)
        except Exception:  # noqa: BLE001
            pass

    def open_feedback(self):
        """意見回饋: one dialog at a time, brought forward when already open."""
        from app.orb.feedback_dialog import FeedbackDialog

        existing = getattr(self, "_feedback_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.lift()
                existing.focus_force()
                return
        except tk.TclError:
            pass
        self._feedback_dialog = FeedbackDialog(self)
        self._feedback_dialog.lift()

    def open_problem_report(self, *, crash: bool = False, queued_report=None):
        from app.orb.problem_report_dialog import ProblemReportDialog

        dialog = ProblemReportDialog(
            self, queued_report=queued_report, crash=crash, on_result=self._problem_result,
        )
        dialog.lift()

    def _offer_previous_problem(self) -> None:
        if not self._previous_crash:
            return
        from tkinter import messagebox

        self._previous_crash = False
        if messagebox.askyesno(
            "小言上次異常關閉",
            "上次小言沒有正常關閉。是否查看並傳送匿名診斷資料？\n\n"
            "不會包含對話、帳號、密碼、Token、Cookie 或文件內容。",
            parent=self,
        ):
            self.open_problem_report(crash=True)

    def _check_pending_problem_reports(self) -> None:
        """Every minute: is a queued report waiting, and is the site back?

        Asking the site runs on a worker thread - site_reachable() is a network call,
        and on the Tk thread it froze the orb for as long as the site took to answer."""
        prompted = set(self._problem_prompted)

        def work():
            candidate = None
            try:
                pending = problem_reporting.pending_reports()
                candidate = next(
                    (item for item in pending if item.get("report_id") not in prompted), None
                )
                if not (candidate and auth.stored_token() and problem_reporting.site_reachable()):
                    candidate = None
            except Exception:  # noqa: BLE001
                candidate = None
            self._on_tk_thread(lambda: self._offer_pending_problem_report(candidate))

        threading.Thread(target=work, name="orb-problem-report-check", daemon=True).start()

    def _offer_pending_problem_report(self, candidate) -> None:
        try:
            if candidate:
                report_id = str(candidate.get("report_id") or "")
                if report_id not in self._problem_prompted:
                    from tkinter import messagebox

                    self._problem_prompted.add(report_id)
                    if messagebox.askyesno(
                        "可以重新傳送問題回報",
                        "網路已恢復。是否重新查看並傳送先前未送出的匿名診斷資料？",
                        parent=self,
                    ):
                        self.open_problem_report(queued_report=candidate)
        finally:
            try:
                self.after(60000, self._check_pending_problem_reports)
            except Exception:  # noqa: BLE001
                pass

    def _on_tk_thread(self, fn) -> None:
        """Run fn on the Tk thread; nothing when the orb is already gone."""
        try:
            self.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass


_INSTANCE_LOCK = None


def _voice_listening(orb) -> bool:
    """Is the orb's microphone listener running - not merely created?

    Turning voice standby off, or logging out, stops the listener but keeps the
    object, so 「is not None」 said yes and a voiceprint recording then waited for
    clips nothing would ever hear."""
    voice = getattr(orb, "_native_voice", None)
    if voice is None:
        return False
    try:
        return bool(voice.is_alive())
    except Exception:  # noqa: BLE001
        return False


def _acquire_single_instance():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 8806))
        s.listen(16)
        return s
    except OSError:
        s.close()
        return None


def _notify_existing_instance(timeout: float = 0.35) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", 8806), timeout=timeout) as s:
            s.sendall(b"show\n")
        return True
    except OSError:
        return False


class _Card(tk.Toplevel):
    """A centred, borderless card window in the panel's look (Onboarding, 聲紋)."""

    _ERR = "#E06B6B"

    def __init__(self, orb, width=360, height=420):
        super().__init__(orb)
        _apply_window_icon(self)
        self.orb = orb
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.config(bg=P_LINE)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{width}x{height}+{(sw - width) // 2}+{(sh - height) // 2}")
        self.inner = tk.Frame(self, bg=P_BG)
        self.inner.pack(fill="both", expand=True, padx=1, pady=1)
        self.status = None
        self.bind("<Escape>", lambda e: self._close())
        self.after(30, lambda: _round_corners(self, panel_shadow.REGION_DIAMETER))   # 圓角

    def _close(self):
        self.destroy()

    def _clear(self):
        for w in self.inner.winfo_children():
            w.destroy()

    def _bar(self, title):
        bar = tk.Frame(self.inner, bg=P_BAR, height=44)
        bar.pack(fill="x")
        _orb_avatar(bar, 22).pack(side="left", padx=(15, 8), pady=11)
        tk.Label(bar, text=title, bg=P_BAR, fg=CYAN,
                 font=("Microsoft JhengHei", 13, "bold")).pack(side="left", pady=10)
        tk.Button(bar, text="✕", bg=P_BAR, fg=SUB, bd=0, activebackground=P_LINE,
                  activeforeground="white", font=("Segoe UI", 12), cursor="hand2",
                  command=self._close).pack(side="right", padx=12)
        _make_draggable(self, bar)

    def _label(self, text, fg=SUB, size=10, pady=(10, 0)):
        lb = tk.Label(self.inner, text=text, bg=P_BG, fg=fg, wraplength=320, justify="left",
                      font=("Microsoft JhengHei", size))
        lb.pack(anchor="w", padx=20, pady=pady)
        return lb

    def _btn(self, text, cmd, primary=True):
        tk.Button(self.inner, text=text, command=cmd, bd=0, cursor="hand2",
                  bg="#1E6FE0" if primary else P_BAR, fg="white" if primary else SUB,
                  activebackground="#1659B8", activeforeground="white",
                  font=("Microsoft JhengHei", 11, "bold" if primary else "normal")
                  ).pack(fill="x", padx=20, ipady=8, pady=(14, 0))

    def _status_line(self):
        self.status = tk.Label(self.inner, text="", bg=P_BG, fg=self._ERR, wraplength=320,
                               justify="left", font=("Microsoft JhengHei", 9))
        self.status.pack(anchor="w", padx=20, pady=(6, 0))

    def _set_status(self, text, err=True):
        if self.status:
            self.status.config(text=text, fg=self._ERR if err else SUB)

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _later(self, fn):
        """Run fn on the Tk thread, only if this card is still open."""
        self.orb.after(0, lambda: self._alive() and fn())



def _speech_seconds_needed(line: str) -> float:
    """The least VOICE a read line holds. Measured on read lines (Windows' voice): about
    0.10-0.12 s of voice a Chinese character or English syllable; 0.075 asks for two
    thirds of that, so a fast reader gets through and the half before the comma does not."""
    import re

    chars = len(re.findall(r"[一-鿿]", line or ""))
    words = len(re.findall(r"[A-Za-z]+", line or ""))
    return round(0.075 * (chars + 2 * words), 2)

class VoiceprintSetup(_Card):
    """錄聲紋:第一次安裝時問一次(可以跳過),之後從選單錄製或重新錄製。

    The card guides the three sentences itself (which one to read next, a tick
    for each one taken, 「太短了」 for a clip too short), so nobody has to watch
    the chat panel while reading."""

    def __init__(self, orb, first_run=False):
        super().__init__(orb, 360, 430)
        self.first_run = bool(first_run)
        self._recording = False
        self._rows = []
        self._intro()

    def _owner_name(self):
        return (getattr(self.orb, "name", "") or "小言").strip() or "小言"

    def _lines(self):
        return tuple(self.orb.VOICEPRINT_LINES)

    def _intro(self):
        from app.voice import voiceprint

        self._clear()
        name = self._owner_name()
        redo = voiceprint.enrolled()
        self._bar("重新錄製聲紋" if redo else f"讓{name}認得你的聲音")
        self._label(f"錄好聲紋後，只有你的聲音{name}才會回應；電視、旁人講話都當背景。",
                    fg=INK, size=11, pady=(16, 0))
        if redo:
            self._label("新錄的聲紋會取代舊的。")
        self._label("要唸三句話，大約 30 秒。請先暫停音樂或影片，在安靜一點的地方錄。")
        self._label("只會存成一組數字留在這台電腦，不存錄音、不上傳。")
        self._status_line()
        self._btn("開始錄製", self._begin)
        self._btn("先跳過" if self.first_run else "取消", self._close, primary=False)
        if self.first_run:
            self._label("之後想錄，在球上按右鍵 →「錄製我的聲紋」。", size=9, pady=(12, 0))

    def _begin(self):
        from app.voice import voiceprint

        if not _voice_listening(self.orb):
            self._set_status("要先開啟語音常駐我才聽得到你：在球上按右鍵 →「語音常駐」。")
            return
        if not voiceprint.engine_available():
            self._set_status("聲紋引擎還沒安裝，請更新小言或執行「安裝語音引擎」。")
            return
        if voiceprint.model_path() is not None:
            self._record()
            return
        self._set_status("第一次使用，先下載聲紋模型（約 28 MB）…", err=False)

        def progress(frac):
            self._later(lambda: self._set_status(
                f"下載聲紋模型中… {int(frac * 100)}%", err=False))

        def fetch():
            try:
                voiceprint.download_model(progress)
                self._later(self._record)
            except Exception as exc:  # noqa: BLE001
                reason = type(exc).__name__
                self._later(lambda: self._set_status(
                    f"聲紋模型下載失敗（{reason}），請確認網路後再按一次「開始錄製」。"))

        threading.Thread(target=fetch, daemon=True).start()

    def _record(self):
        voice = self.orb._native_voice
        if not _voice_listening(self.orb):
            self._intro()
            self._set_status("語音常駐已關閉，要先開啟才能錄。")
            return
        self._clear()
        self._bar("錄製聲紋")
        self._label("請用平常說話的音量，一句一句唸（不用叫我的名字）：",
                    fg=INK, size=11, pady=(16, 4))
        self._rows = []
        for i, line in enumerate(self._lines(), 1):
            self._rows.append(self._label(f"{i}. {line}", size=11, pady=(8, 0)))
        self._status_line()
        self._btn("取消", self._close, primary=False)
        self._mark(0)
        self._recording = True
        voice.start_enrollment(
            len(self._rows),
            on_clip=lambda n, need: self._later(lambda: self._mark(n)),
            on_done=lambda result: self._later(lambda: self._done(result)),
            on_short=lambda: self._later(lambda: self._set_status(
                "這句太短了，請把整句唸完。")),
            need_seconds=[_speech_seconds_needed(line) for line in self._lines()],
            lines=list(self._lines()))

    def _mark(self, taken):
        for i, row in enumerate(self._rows):
            text = f"{i + 1}. {self._lines()[i]}"
            if i < taken:
                row.config(text="✓ " + text, fg=SUB, font=("Microsoft JhengHei", 11))
            elif i == taken:
                row.config(text=text, fg=CYAN, font=("Microsoft JhengHei", 11, "bold"))
            else:
                row.config(text=text, fg=SUB, font=("Microsoft JhengHei", 11))
        if taken < len(self._rows):
            self._set_status(f"正在聽第 {taken + 1} 句…", err=False)
        else:
            self._set_status("收好了，正在記住你的聲音…", err=False)

    def _done(self, result):
        self._recording = False
        try:
            self.orb._voiceprint_done(result)       # the chat keeps a note of it too
        except Exception:  # noqa: BLE001
            pass
        name = self._owner_name()
        self._clear()
        if result.get("ok"):
            if self.first_run:
                self.orb._mark_voiceprint_offered()
            self._bar("錄好了")
            self._label(f"記住你的聲音了。認得出是你，就不用每句都叫{name}；"
                        f"離麥克風遠一點聽不太準時，叫一聲{name}就好，我也會越聽越熟。",
                        fg=INK, size=11, pady=(16, 0))
            self._label(f"如果{name}常聽不到你，可以在球上按右鍵 →「重新錄製聲紋」，"
                        "或暫時關閉聲紋辨識。")
            self._btn("完成", self._close)
        else:
            reason = str(result.get("reason") or "")
            self._bar("沒錄好")
            if reason == "voice_stopped":
                why = "語音常駐關掉了，錄到一半停下來。開啟語音常駐後再錄一次就好。"
            elif reason == "clips_disagree":
                why = "三句聽起來不像同一個人（可能收到電視或旁人的聲音）。換到安靜一點的地方再錄一次就好。"
            else:
                why = "這次收到的聲音不夠清楚，沒能記好。換到安靜一點的地方再錄一次就好。"
            self._label(why, fg=INK, size=11, pady=(16, 0))
            self._btn("再錄一次", self._record)
            self._btn("先跳過" if self.first_run else "關閉", self._close, primary=False)

    def _close(self):
        """Skip, cancel or finish: stop taking samples and remember the answer."""
        if self._recording:
            try:
                self.orb._native_voice.cancel_enrollment()
            except Exception:  # noqa: BLE001
                pass
            self._recording = False
        if self.first_run:
            try:
                self.orb._mark_voiceprint_offered()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.orb._voiceprint_setup = None
        except Exception:  # noqa: BLE001
            pass
        self.destroy()


class Onboarding(_Card):
    """開機授權關卡:登入(免費會員,推廣期免費)→ 貼自己的 Gemini 金鑰(BYOK)。置中、非模態。"""

    def __init__(self, orb, logged_in, can_use, has_key, me):
        super().__init__(orb, 360, 420)
        self._logged_in, self._can_use, self._has_key = logged_in, can_use, has_key
        self._me = me or {}
        self._render()

    def _step_aside(self):
        """Off to the bottom-right corner and no longer on top of everything, so the
        page just opened (applying for a key, registering) is not covered by us."""
        try:
            self.attributes("-topmost", False)
            self.update_idletasks()
            w, h = self.winfo_width(), self.winfo_height()
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            self.geometry(f"+{max(sw - w - 16, 0)}+{max(sh - h - 64, 0)}")
        except tk.TclError:
            pass

    def _close(self):
        """關閉授權視窗(X 或 Esc)。清掉 orb 參照,之後可從球的選單重新開啟。"""
        try:
            self.orb._onboard = None
        except Exception:  # noqa: BLE001
            pass
        self.destroy()

    def _entry(self, show=""):
        e = tk.Entry(self.inner, bg=P_BAR, fg=INK, bd=0, relief="flat", show=show,
                     font=("Microsoft JhengHei", 12), insertbackground=CYAN,
                     highlightthickness=1, highlightbackground=P_LINE, highlightcolor=CYAN)
        e.pack(fill="x", padx=20, ipady=7, ipadx=6, pady=(4, 0))
        # Right-click paste: a Tk entry has no menu of its own, and people who paste
        # with the mouse got nothing in the key box (a new user's key never arrived).
        menu = tk.Menu(e, tearoff=0)
        menu.add_command(label="貼上", command=lambda: e.event_generate("<<Paste>>"))
        menu.add_command(label="全部清除", command=lambda: e.delete(0, "end"))
        e.bind("<Button-3>", lambda ev: (e.focus_set(), menu.tk_popup(ev.x_root, ev.y_root)))
        return e

    def _link(self, text, url, cmd=None):
        lb = tk.Label(self.inner, text=text, bg=P_BG, fg=CYAN, cursor="hand2",
                      font=("Microsoft JhengHei", 10, "underline"))
        lb.pack(pady=(10, 0))
        lb.bind("<Button-1>", lambda e: (cmd() if cmd else self._open(url)))

    def _render(self):
        self._clear()
        if not self._logged_in:
            self._login_stage()
        elif not self._can_use:
            self._expired_stage()
        elif not self._has_key:
            self._key_stage()
        else:
            self.orb._on_authed(self._me)

    # -- stages --
    def _login_stage(self):
        self._bar("登入小言")
        self._label(f"用會員帳號登入。{FREE_PERIOD_NOTE}。")
        self._label("Email", size=9, pady=(12, 0))
        self.e_email = self._entry()
        self.e_email.insert(0, auth.stored_email())
        self._label("密碼", size=9)
        self.e_pw = self._entry(show="●")
        self.status = tk.Label(self.inner, text="", bg=P_BG, fg=self._ERR,
                               font=("Microsoft JhengHei", 9))
        self.status.pack(anchor="w", padx=20, pady=(6, 0))
        self._btn("登入", self._do_login)
        self._link("還沒有帳號？免費申請帳號", auth.SITE + "/register")
        self.e_pw.bind("<Return>", lambda e: self._do_login())
        self.after(60, lambda: self.e_email.focus_force())

    def _do_login(self):
        self._set_status("登入中…", err=False)
        email, pw = self.e_email.get().strip(), self.e_pw.get()

        orb = self.orb

        def work():
            r = auth.login(email, pw)
            has_key = False
            if r.get("ok"):
                try:
                    has_key = bool(auth.has_key())
                except Exception:  # noqa: BLE001
                    has_key = False
            # Through the orb, which outlives this card: the card may have been
            # closed while the login was on its way (self.after then raised TclError
            # and a login that SUCCEEDED left the orb 「未登入」).
            orb.after(0, lambda: self._after_login(r, has_key=has_key))

        threading.Thread(target=work, daemon=True).start()

    def _after_login(self, r, has_key=None):
        if not self._alive():
            if r.get("ok"):
                me = r.get("user") or {}
                if has_key is None:
                    has_key = auth.has_key()
                # The login still counts: the orb takes it, and opens the next step
                # (a key, or the payment page) itself if one is missing.
                self.orb._auth_result(True, bool(me.get("can_use", True)), bool(has_key), me)
            return
        if r.get("ok"):
            self._me = r.get("user") or {}
            self._logged_in = True
            self._can_use = bool(self._me.get("can_use", True))
            self._render()
        else:
            self._set_status(r.get("message") or "登入失敗")

    def _expired_stage(self):
        me = self._me or {}
        was_trial = me.get("is_trial", True)   # 沒帶資訊時當作試用到期(通常是免費試用結束)
        exp = _member_expiry(me)
        self._bar("需要付費才能繼續")
        why = ((f"推廣期的免費使用已在 {_zh_date(me['free_until'])} 結束" if me.get("free_until")
                else "你的免費試用已結束") if was_trial else "你的會員已到期")
        detail = why + ("" if not exp else f"(到期日:{exp})") + \
            "。完成付款/續費後即可繼續使用小言的全部功能。"
        self._label(detail)
        self._btn("前往付款升級", lambda: self._open(auth.SITE + "/pricing"))
        self._btn("已付款,重新檢查", lambda: (self._close(), self.orb._auth_gate()), primary=False)
        self._btn("用別的帳號登入", self._relogin, primary=False)

    # 「更換金鑰這部份不要指定只有 gemini 使用者可以自動切換」: the owner picks which
    # brain 小言 uses, here, next to the box they paste the key into.
    PROVIDERS = (("gemini", "Google Gemini", "https://aistudio.google.com/apikey"),
                 ("openai", "OpenAI", "https://platform.openai.com/api-keys"),
                 ("claude", "Claude", "https://console.anthropic.com/settings/keys"))

    # The three steps, in the words on the screen the person will see (2026-10-22: an
    # ordinary person got one English link and a box to paste into).
    _KEY_STEPS = {
        "gemini": ("三步就好（免費）：\n"
                   "① 按「打開 Google 申請頁」，登入 Google\n"
                   "② 按「建立 API 金鑰」，再按「複製」\n"
                   "③ 回來按「從剪貼簿貼上」"),
    }
    _KEY_STEPS_PAID = ("① 按「打開申請頁」登入（這家要先儲值）\n"
                       "② 建立新的金鑰，再按「複製」\n"
                       "③ 回來按「從剪貼簿貼上」")

    def _key_stage(self):
        chosen = getattr(self, "_key_provider", None)
        if chosen is None:
            chosen = tk.StringVar(value="gemini")
            self._key_provider = chosen
        label = dict((p, name) for p, name, _ in self.PROVIDERS)[chosen.get()]
        url = dict((p, u) for p, _n, u in self.PROVIDERS)[chosen.get()]
        self._bar("連上你的 AI 大腦")
        self._label("小言用你自己的金鑰運作——存在你電腦、永不外傳。", pady=(12, 2))
        self._provider_picker(chosen)
        steps = self._KEY_STEPS.get(chosen.get()) or self._KEY_STEPS_PAID.format(label=label)
        self._label(steps, fg=INK, size=10, pady=(12, 0))
        self._btn("打開 Google 申請頁" if chosen.get() == "gemini" else "打開申請頁",
                  lambda: self._open(url), primary=False)
        self._btn("從剪貼簿貼上", self._paste_key)
        self.status = tk.Label(self.inner, text="", bg=P_BG, fg=self._ERR, wraplength=320,
                               justify="left", font=("Microsoft JhengHei", 9))
        self.status.pack(anchor="w", padx=20, pady=(6, 0))
        self._label("也可以自己貼在這裡：", size=9, pady=(12, 0))
        self.e_key = self._entry(show="●")
        self.e_key.bind("<Return>", lambda e: self._do_key())
        self._btn("儲存並開始", self._do_key, primary=False)
        self._link("看圖文教學", auth.SITE + "/guide/api-key")
        self.after(30, self._fit_height)

    def _fit_height(self):
        """Grow to what the stage needs (never shrink below the card's own size)."""
        try:
            self.update_idletasks()
            need = self.inner.winfo_reqheight() + 16
            sh = self.winfo_screenheight()
            h = max(420, min(need, sh - 80))
            x, y = self.winfo_x(), self.winfo_y()
            self.geometry(f"{self.winfo_width()}x{h}+{x}+{max(0, min(y, sh - h - 40))}")
            # The rounded window region was cut at the old height: cut it again.
            self.after(30, lambda: _round_corners(self, panel_shadow.REGION_DIAMETER))
        except tk.TclError:
            pass

    def _paste_key(self):
        """Read the clipboard ONLY because the person pressed this button, find the key
        in what was copied, and check it. What was copied is never shown back."""
        from app.security import key_format

        chosen = getattr(self, "_key_provider", None)
        provider = chosen.get() if chosen is not None else "gemini"
        try:
            copied = self.clipboard_get()
        except tk.TclError:
            copied = ""
        if not str(copied or "").strip():
            self._set_status("剪貼簿是空的。到申請頁按「複製」之後，再回來按這個按鈕。")
            return
        found_for, key = key_format.find_key(copied, provider)
        if not key:
            said = key_format.what_was_pasted(provider, copied)
            self._set_status((said + " " if said else "剪貼簿裡找不到金鑰。")
                             + "到申請頁按金鑰旁的「複製」，再回來按這個按鈕。")
            return
        if found_for and found_for != provider and chosen is not None:
            chosen.set(found_for)          # an OpenAI key copied while Gemini was picked
            self._render()
        self.e_key.delete(0, "end")
        self.e_key.insert(0, key)
        self._set_status(f"已貼上（{key[:4]}…{key[-4:]}），正在檢查…", err=False)
        self._do_key()

    def _provider_picker(self, chosen):
        """One row of segments, the chosen brain filled in. Radio circles in three
        different fonts looked like a form; this reads like the rest of the panel."""
        row = tk.Frame(self.inner, bg=P_BG)
        row.pack(fill="x", padx=20, pady=(10, 0))
        for value, name, _url in self.PROVIDERS:
            on = chosen.get() == value
            seg = tk.Label(row, text=name, bg="#1E6FE0" if on else P_BAR,
                           fg="white" if on else SUB, cursor="hand2",
                           font=("Microsoft JhengHei", 10, "bold" if on else "normal"))
            seg.pack(side="left", expand=True, fill="x", ipady=7, padx=(0, 6))

            def pick(_e, v=value):
                chosen.set(v)
                self._render()

            seg.bind("<Button-1>", pick)
            if not on:
                seg.bind("<Enter>", lambda e, w=seg: w.config(bg=CHIP_BG, fg=CYAN))
                seg.bind("<Leave>", lambda e, w=seg: w.config(bg=P_BAR, fg=SUB))

    def _do_key(self):
        key = self.e_key.get().strip()
        if not key:
            self._set_status("請先貼上金鑰")
            return
        provider = getattr(self, "_key_provider", None)
        provider = provider.get() if provider is not None else "gemini"
        label = dict((p, n) for p, n, _ in self.PROVIDERS).get(provider, provider)
        self._set_status("儲存中…", err=False)

        def work():
            # Storing a key selects that provider on the brain side, so a key that
            # then fails its test would be left answering. Remember what was in
            # charge and put it back if the new one does not work.
            previous = auth.current_provider()
            ok = auth.save_key(key, provider)
            if not ok:
                self.after(0, lambda: self._set_status("儲存失敗，請確認金鑰或小言大腦是否啟動"))
                return
            # Storing a key is not the same as the key working. A typo used to be
            # discovered on the buyer's first question, as 「Gemini 連線暫時不可用」,
            # which reads like Google is down rather than like something they can fix.
            self.after(0, lambda: self._set_status("正在驗證金鑰…", err=False))
            checked = auth.test_key(provider)
            if not checked.get("ok"):
                detail = str(checked.get("message") or "").strip()
                restored = bool(previous and previous != provider
                                and auth.select_provider(previous))
                # The server now says what to do (「剛建立的金鑰要等 1～2 分鐘…」); a generic
                # question after it only doubled the full stop (「HTTP 400）。。」).
                said = detail.rstrip("。") + "。" if detail else f"小言連不上 {label}，確認一下這把金鑰還能用嗎？"
                self.after(0, lambda: self._set_status(
                    "金鑰存了，但試用沒成功：" + said
                    + (f"（先繼續用 {previous}）" if restored else "")))
                return
            auth.select_provider(provider)   # 驗證過了才真的改用這顆大腦
            # Said, not left to the card quietly closing (2026-10-22).
            self.after(0, lambda: self._said_connected(label))
            # 強制登入:金鑰存了,但只有「真的登入(有 token)」才放行;
            # 否則導回登入畫面,不讓金鑰單獨解鎖。
            if auth.stored_token():
                self.after(0, lambda: self.orb._on_authed(self._me))
            else:
                def to_login():
                    self._logged_in = self._can_use = False
                    self._has_key = True
                    self._render()
                    self._set_status("金鑰已儲存。請先登入會員帳號才能開始使用。")
                self.after(0, to_login)

        threading.Thread(target=work, daemon=True).start()

    def _said_connected(self, label):
        try:
            self.orb.panel._add("sys", f"連上 {label} 了！直接打字或用說的跟我講就行。")
        except Exception:  # noqa: BLE001
            pass

    def _relogin(self):
        auth.clear_token()
        self._logged_in = self._can_use = False
        self._render()

    def _open(self, url):
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
        self._step_aside()


def main():
    _set_windows_app_id()
    global _INSTANCE_LOCK
    _INSTANCE_LOCK = _acquire_single_instance()
    if _INSTANCE_LOCK is None:
        _notify_existing_instance()
        return
    exit_log.start()
    try:
        orb = Orb()
        exit_log.write("previous run " + ("did not close cleanly" if getattr(orb, "_previous_crash", False)
                                          else "closed cleanly"))
        orb.start_instance_ipc(_INSTANCE_LOCK)
        orb.mainloop()
        exit_log.exited("main_loop_ended")      # the window went without _quit
    except BaseException as exc:
        problem_reporting.record_crash(exc)
        exit_log.error("main", type(exc), exc, exc.__traceback__)
        exit_log.exited(f"error:{type(exc).__name__}")
        raise


if __name__ == "__main__":
    main()
