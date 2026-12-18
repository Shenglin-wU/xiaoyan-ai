"""Chat API — the single execution entry point: /api/chat -> router -> loop."""

from __future__ import annotations

import json
import time
import uuid

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api import chat_idempotency
from app.api import quality as api_quality
from app.agent import router as agent_router
from app.team import tracking as team_tracking

api = APIRouter(prefix="/api")


class ChatRequest(BaseModel):
    message: str
    conversation_id: str = ""
    client_mode: str = ""
    request_id: str = ""
    source: str = "local"          # local(桌面/球) | remote(手機遙控中繼) — 遠端不得確認高風險
    # How a spoken sentence was heard: "among_others" = the owner's voice, no name said,
    # someone else talking in the room (app/agent/addressed.py). Typed text leaves it "".
    heard: str = ""


def _heard(req: "ChatRequest") -> dict:
    """The keyword for the router, only when the client said something - and only from
    this computer: how a sentence was heard is the microphone's to say."""
    how = (req.heard or "").strip().lower()
    if how not in ("among_others", "no_name") or (req.source or "").lower() == "remote":
        return {}
    return {"heard": how}


class RecordedTurn(BaseModel):
    role: str
    content: str


class RecordRequest(BaseModel):
    conversation_id: str = "orb"
    messages: list[RecordedTurn] = []


@api.post("/chat/record")
def chat_record(req: RecordRequest) -> dict:
    """Keep an exchange the orb answered by itself (standby, greetings, wake-up).

    Those never reached the router, so they were shown and never stored: after a
    restart the panel reloaded history and 「待機」 and its answer were gone.
    Nothing is executed here; at most four short user/assistant lines are saved.
    """
    from app.agent import router as _router

    saved = 0
    for turn in (req.messages or [])[:4]:
        role = (turn.role or "").strip()
        content = (turn.content or "").strip()[:2000]
        if role not in {"user", "assistant"} or not content:
            continue
        _router._save_message((req.conversation_id or "orb")[:80], role, content)
        saved += 1
        if role == "user":
            # The orb rested by itself: the turn never reached the router, so a question
            # that was waiting for a yes stayed open behind it.
            try:
                from app.agent import standby_intent

                if standby_intent.is_standby(content):
                    _router.withdraw_waiting_question((req.conversation_id or "orb")[:80])
            except Exception:  # noqa: BLE001 - recording history never fails on this
                pass
    return {"ok": True, "saved": saved}


def _request_fingerprint(req: ChatRequest, source: str) -> str:
    return "\x1f".join((
        req.conversation_id or "",
        req.message or "",
        source,
        req.client_mode or "",
    ))


def _duplicate_wait_failure() -> dict:
    return {
        "status": "failed",
        "friendly_message": "這次送出狀態尚未確認，請稍後查看對話紀錄。",
        "meta": {"reason": "duplicate_request_result_unavailable"},
    }


def _run_idempotent(req: ChatRequest, source: str, fn) -> dict:
    mode, entry = chat_idempotency.claim(
        req.request_id, _request_fingerprint(req, source)
    )
    if mode == "conflict":
        return {
            "status": "failed",
            "friendly_message": "這次送出識別碼與內容不一致，已停止重複執行。",
            "meta": {"reason": "request_id_conflict"},
        }
    if mode == "replay":
        return chat_idempotency.await_result(entry, 0.0) or _duplicate_wait_failure()
    if mode == "wait":
        return chat_idempotency.await_result(entry) or _duplicate_wait_failure()
    try:
        result = fn()
        chat_idempotency.complete(req.request_id, result)
        return result
    except Exception:
        chat_idempotency.abandon(req.request_id)
        raise


_TRANSIENT_HISTORY_MARKERS = (
    "目前尚未登入",
    "無法使用小言",
    "請先登入會員帳號",
    "例行任務時間到",
    "到了預定時間，要我現在執行嗎",
    "到了預定時間，要我現在執行",
)


def _is_transient_history_message(message: dict) -> bool:
    if message.get("role") != "assistant":
        return False
    content = str(message.get("content") or "")
    if not content:
        return False
    return any(marker in content for marker in _TRANSIENT_HISTORY_MARKERS)


@api.post("/chat")
def chat(req: ChatRequest) -> dict:
    started = time.perf_counter()
    src = "remote" if (req.source or "").lower() == "remote" else "local"
    conversation_id = req.conversation_id or uuid.uuid4().hex
    result = _run_idempotent(
        req,
        src,
        lambda: team_tracking.run(
            req.message,
            conversation_id,
            source=src,
            request_id=req.request_id,
            operation=lambda: agent_router.handle_chat(
                req.message, conversation_id, source=src,
                client_mode=(req.client_mode or ""), **_heard(req),
            ),
        ),
    )
    result.setdefault("reply_id", req.request_id or uuid.uuid4().hex)
    api_quality.ensure_total_elapsed(result, started)
    api_quality.record_result(
        result, source=src, client_mode=(req.client_mode or ""),
        request_id=req.request_id,
    )
    meta = result.get("meta") or {}
    trace = meta.get("trace") or {}
    if (meta.get("fallback_used") or trace.get("fallback_used")
            or str(meta.get("reason") or "").startswith("ai_offline")
            or (("播" in (req.message or "") or "YouTube" in (req.message or ""))
                and "直接播" in (result.get("friendly_message") or ""))):
        result.setdefault("context_update", {})["fallback_used"] = True
    return {"ok": True, **result}


@api.get("/chat/history")
def chat_history(conversation_id: str = "orb", limit: int = 30,
                 include_ids: bool = False,
                 include_transient: bool = False) -> dict:
    """最近的對話紀錄(user/assistant,舊在前)——給桌面球重啟後把之前的對話載回畫面(記憶感)。
    資料一直存在本機 DB;這裡只是讀出來。"""
    from app.db import database

    limit = max(1, min(int(limit or 30), 100))
    msgs = database.recent_messages(conversation_id or "orb", limit=limit,
                                    include_ids=include_ids, include_time=True)
    if not include_transient:
        msgs = [m for m in msgs if not _is_transient_history_message(m)]
    # 訊息帶 artifact ids → 換成「新鮮 token」的下載/預覽連結(舊 token 會過期,
    # 讀歷史時重發才點得開)。artifact 已被清掉的就略過,誠實不給死連結。
    try:
        from app.artifacts import service as artifact_service

        for m in msgs:
            ids = m.pop("artifact_ids", None)
            if ids:
                arts = [artifact_service.public_view(a) for a in
                        (artifact_service.get(i) for i in ids) if a is not None]
                if arts:
                    m["artifacts"] = arts
    except Exception:  # noqa: BLE001 — 附件還原失敗不影響文字歷史
        pass
    return {"ok": True, "conversation_id": conversation_id or "orb", "messages": msgs}


@api.get("/chat/result")
def chat_result(request_id: str, conversation_id: str = "") -> dict:
    state = chat_idempotency.lookup(request_id, conversation_id)
    return {"ok": state["status"] != "not_found", **state}


@api.post("/chat/stream")
def chat_stream(req: ChatRequest) -> StreamingResponse:
    """Live progress (§11) via Server-Sent Events. Frames: {event, message, ...}
    with a final {event:"result", result:{...}} carrying the full envelope."""
    src = "remote" if (req.source or "").lower() == "remote" else "local"
    conversation_id = req.conversation_id or uuid.uuid4().hex
    stable_reply_id = req.request_id or uuid.uuid4().hex
    mode, entry = chat_idempotency.claim(
        req.request_id, _request_fingerprint(req, src)
    )
    base_gen = None
    work_order = None
    if mode in {"owner", "disabled"}:
        work_order = team_tracking.start(
            req.message,
            conversation_id,
            source=src,
            request_id=req.request_id,
        )
        durable_replay = team_tracking.reused_result(work_order)
        if durable_replay is not None:
            def replay_frames():
                yield "data: " + json.dumps(
                    {"event": "result", "result": durable_replay},
                    ensure_ascii=False,
                ) + "\n\n"

            base_gen = replay_frames()
        else:
            def persist_stream_result(result: dict) -> None:
                team_tracking.finish(work_order, result)
                chat_idempotency.complete(req.request_id, result)

            base_gen = agent_router.handle_chat_stream(
                req.message, conversation_id, source=src,
                client_mode=(req.client_mode or ""),
                _on_result=persist_stream_result, **_heard(req),
            )

    def idempotent_frames():
        if mode in {"replay", "wait"}:
            result = chat_idempotency.await_result(
                entry, 0.0 if mode == "replay" else 185.0
            ) or _duplicate_wait_failure()
            result.setdefault("reply_id", stable_reply_id)
            if mode == "replay":
                result.setdefault("meta", {})["transport_replay"] = (
                    "durable_request_replay"
                )
            yield "data: " + json.dumps(
                {"event": "result", "result": result}, ensure_ascii=False
            ) + "\n\n"
            return
        if mode == "conflict":
            yield "data: " + json.dumps({
                "event": "result",
                "result": {
                    "status": "failed",
                    "reply_id": stable_reply_id,
                    "friendly_message": "這次送出識別碼與內容不一致，已停止重複執行。",
                    "meta": {"reason": "request_id_conflict"},
                },
            }, ensure_ascii=False) + "\n\n"
            return

        final_result = None
        try:
            for frame in base_gen or ():
                if '"event": "result"' in frame:
                    try:
                        event = json.loads(frame.split("data:", 1)[1].strip())
                        if isinstance(event.get("result"), dict):
                            final_result = event["result"]
                            final_result.setdefault("reply_id", stable_reply_id)
                            team_tracking.finish(work_order, final_result)
                            frame = "data: " + json.dumps(
                                event, ensure_ascii=False
                            ) + "\n\n"
                    except (IndexError, TypeError, ValueError, json.JSONDecodeError):
                        pass
                yield frame
            if final_result is not None:
                chat_idempotency.complete(req.request_id, final_result)
            else:
                chat_idempotency.abandon(req.request_id, preserve=True)
        except BaseException:
            chat_idempotency.abandon(req.request_id, preserve=True)
            raise

    gen = idempotent_frames()
    return StreamingResponse(api_quality.stream_with_quality(
        gen, source=src, client_mode=(req.client_mode or ""),
        request_id=req.request_id), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
