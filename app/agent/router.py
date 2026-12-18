"""Execution router: the single entry the /api/chat endpoint calls.

Order of operations:
  1. If the conversation has a pending confirmation, handle it BEFORE intent:
     confirm -> resume; cancel -> abort; a question about it -> answer the summary
     and KEEP it pending; a clearly new task -> ask whether to cancel first and
     KEEP it pending. Never silently discard.
  2. Otherwise select the active provider. No provider / no key / unsupported ->
     an honest failed envelope (never a silent fallback).
  3. Drive the one agent tool loop, with recent conversation context injected.
"""

from __future__ import annotations

import uuid as _uuid
import os
import queue
import re
import threading
import time
import uuid

import json as _json

from app.agent import (cancellation, capability_inquiry, channel_selector, commit_flow, confirmation,
                       confirmation_resolver, direct_local_tasks, document_output, execution_strategy,
                       field_acceptance_intent, goal_status_intent, hearing_check_intent,
                       interrupt_controller,
                       image_assets, interrupt_intent, loop, model_router, news_research,
                       product_update_intent, product_version_intent,
                       release_status_intent, routine_intent,
                       persona as persona_mod, progress,
                       progress_bus, publish_intent, response_composer, skill_marketplace_status_intent,
                       standby_intent, strategy_planner,
                       vague_request,
                       target_resolver, task_complexity, task_graph, task_isolation,
                       task_state, understanding,
                       user_memory, voice_acceptance_intent, voice_control_intent,
                       weather_direct)
from app.agent import deliverable_gate, router_news, router_state
# Standing orders and reminders live in router_routines (god-file split, behaviour
# preserving). Re-exported so callers and tests using router._resolve_routine_command
# and friends keep working unchanged.
from app.agent.router_routines import (  # noqa: E402,F401
    _WEEKDAY_ZH,
    _routine_when,
    _is_reminder,
    _routine_instruction,
    _ASKED_DAYS,
    _asked_day,
    _falls_on,
    _resolve_routine_command,
    _PENDING_REMINDER_KEY,
    _remember_pending_reminder,
    _complete_pending_reminder,
    _one_off_when,
)
# Posting-style learning lives in router_style (god-file split, behaviour preserving).
# Re-exported so callers and tests using router._resolve_style_learning and friends
# keep working unchanged.
from app.agent.router_style import (  # noqa: E402,F401
    _STYLE_LEARN_VERBS,
    _STYLE_OWN_WRITING,
    _looks_like_style_learning_request,
    _STYLE_RETRY,
    _STYLE_RETRY_CUES,
    _looks_like_style_retry,
    _has_pending_style_retry,
    _parse_requested_post_count,
    _apply_experience_feedback,
    _POST_NUM_RE,
    _PASTE_STYLE_CUE,
    _has_paste_style_cue,
    _UI_CHROME_TOKENS,
    _CHROME_SEP_RE,
    _is_ui_chrome_line,
    _is_instruction_line,
    _segment_pasted_text,
    _clean_pasted_posts,
    _split_pasted_posts,
    _resolve_paste_style_learning,
    _resolve_style_learning,
    _style_learning_failure,
    _format_style_analysis,
)
# The official real-price query lives in router_real_price (god-file split).
# The gate _run_real_price_if_ready stays in router.py (a test patches it).
from app.agent.router_real_price import (  # noqa: E402,F401
    _RP_WHY,
    _real_price_output_offer,
    _run_real_price_query,
    _OPEN_ONLY_RE,
    _WANTS_DATA_RE,
    _asks_only_to_open,
)
from app.agent.metrics import TaskMetrics
from app.agent.progress_bus import Emitter
from app.agent.providers import select_provider
from app.agent.providers.select import select_failover_provider
from app.db import database
from app.logging_setup import get_logger
from app.security import keystore

logger = get_logger("app.agent.router")

# Per-session caches now live in router_state (shared with extracted feature modules,
# e.g. router_news). These are aliases to the SAME dict objects, so every existing
# `_LAST_CANDIDATES[...]` / `_PENDING_WIDEN[...]` usage in this file (and the tests that
# seed via `router._LAST_CANDIDATES`) keep working unchanged.
_LAST_CANDIDATES = router_state.LAST_CANDIDATES
_PENDING_WIDEN = router_state.PENDING_WIDEN

_QUESTION_WORDS = ("什麼", "為什麼", "怎麼", "嗎", "?", "？", "說明", "意思")

# Human labels for a target platform; naming only, no per-site flow.
from app.agent import site_catalog  # noqa: E402

_PLATFORM_LABEL = site_catalog.PLATFORM_NAMES       # the one table (it had drifted from four others)

_PROVIDER_REASON_FRIENDLY = {
    "request_limit": ("這次設定的模型使用上限（請求次數、費用或時間）已經到了，所以我停在這裡，任務還沒有完成。"
                      "AI 服務本身沒有問題；我沒有換別的模型，也沒有自己再試。"),
    "provider_rejected_request": ("AI 服務連得上，但這次的請求沒被接受——這是小言這邊的問題，"
                                  "不是你的金鑰或網路。我先停下來，沒有假裝完成，也沒有改用別的方式亂做。"),
    "no_api_key": "還沒有貼上 AI 金鑰，我還不能回答。在小言球上按右鍵 →「更換 AI 金鑰」，貼上就能用。",
    "gemini_tool_use_unsupported": "Gemini 工具操作暫時無法使用，請稍後再試。",
    "unknown_provider": "AI 的設定不正確。在小言球上按右鍵 →「更換 AI 金鑰」，重新選一次、貼上金鑰。",
    "provider_init_error": "AI 沒辦法啟動。在小言球上按右鍵 →「更換 AI 金鑰」，重新貼一次金鑰試試。",
    "key_refused": ("這把 AI 金鑰被拒絕了（可能貼錯、過期或被刪除）。在小言球上按右鍵 →"
                    "「更換 AI 金鑰」，重新貼一次。"),
    "provider_error": "AI 連線暫時失敗，這次沒有完成。",
    "overloaded": ("AI 那邊的模型這一刻都在忙（太多人在用，不是你的金鑰或網路的問題），這次沒有完成。"
                   "等一分鐘再跟我說一次就好。"),
    "rate_limited": "AI 免費額度暫時忙碌（可能達到每分鐘上限），稍等幾秒後再說一次就好。",
    "spend_cap": None,          # filled from gemini.SPEND_CAP_MESSAGE (one wording)
    "daily_quota": ("今天 Google 免費金鑰的額度用完了（免費金鑰每個模型每天只有少量次數，小言已經把能換的免費模型都換過）。"
                    "台灣時間下午 3～4 點會恢復；想不受這個限制，可以到 Google AI Studio 幫金鑰綁定帳單，用多少付多少。"),
}


def _run_loop_safely(fn, conversation_id: str):
    """Run a loop call, turning any provider/network exception into an honest
    failed envelope instead of crashing the request (e.g. TLS / connection errors
    from the LLM SDK). Returns the result envelope."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - never let an LLM call crash the turn
        logger.error("loop failed: %s: %s", type(e).__name__, e)
        from app.agent import loop as _loop

        if _loop.request_limit_reached(e):
            # A limit on this run's own model use: not 「連不上」, and no other model offered.
            return _provider_failed("request_limit")
        # Preserve a rate-limit signal so the user gets the helpful 「免費額度忙碌，稍等幾秒」
        # message (and the rate_limited degraded path) instead of a generic 「連線不可用」.
        code = (getattr(e, "code", None) or getattr(e, "status_code", None)
                or getattr(getattr(e, "response", None), "status_code", None))
        if code == 429 or _is_rate_limit(f"{code} {e}"):
            from app.agent.providers.gemini import _daily_allowance_spent, spend_cap_reached

            if spend_cap_reached(f"{getattr(e, 'reason', '')} {e}"):
                return _provider_failed("spend_cap")
            if _daily_allowance_spent(f"{getattr(e, 'reason', '')} {e}"):
                return _provider_failed("daily_quota")
            failed = _provider_failed("rate_limited")
            if "insufficient_quota" in f"{e}" or "credit balance" in f"{e}".lower():
                # An account with no credit left is not 「稍等幾秒」: waiting never helps.
                failed["friendly_message"] = ("這把 AI 金鑰的帳戶已經沒有餘額了，所以這次沒有完成。"
                                              "到那家 AI 的帳務頁面儲值，或在小言球上按右鍵 →「更換 AI 金鑰」換一把。")
            return failed
        if code in (400, 401, 403):
            # A key that is wrong, expired or restricted comes back as a 400 too, and
            # was answered 「不是你的金鑰或網路」 - the opposite of the truth (2026-10-22).
            from app.providers import provider_config
            from app.security import key_format

            told = key_format.explain(provider_config.active_provider(), code,
                                      f"{getattr(e, 'reason', '')} {e}")
            if told or code in (401, 403):
                failed = _provider_failed("key_refused")
                if told:
                    failed["friendly_message"] = (told + " 換好之後在小言球上按右鍵 →「更換 AI 金鑰」貼上。")
                return failed
        if code in (400, 404, 413, 422):
            # The provider answered, and refused OUR request. That is not an outage,
            # and must not be treated as one: calling it provider_error let the
            # post-loop safety net run local fallback templates -- a malformed tool
            # schema made every turn 400, the fallback read 影片 as 「play」, and
            # YouTube opened and played on an unattended machine.
            return _provider_failed("provider_rejected_request")
        if code in (503, 529) or _is_overloaded(f"{code} {e}"):
            # Busy, not broken: every free model answered 503 「high demand」 right after
            # the daily reset and the owner was told it was 小言's own fault (2026-11-03).
            return _provider_failed("overloaded")
        return _provider_failed("provider_error")


# The one copy lives in confirmation_resolver (it was duplicated here, byte for byte).
_normalize = confirmation_resolver._normalize


def _is_confirm(text: str, pending=None) -> bool:
    """The WHOLE reply is a yes. 「可以不要刪嗎」 and 「對了，先別動」 are not.

    This used to accept anything starting with 好/可以/是/對/繼續/y, which approved
    a pending recycle-bin move on 「是不是會公開給所有人？」. The reading now lives in
    one place, confirmation_resolver.reply_kind."""
    return confirmation_resolver.reply_kind(
        text, getattr(pending, "summary", "") or "") == confirmation_resolver.YES


def _is_cancel(text: str) -> bool:
    """The whole reply is a no (「notepad 是什麼」 used to cancel: it starts with n)."""
    return confirmation_resolver.reply_kind(text) == confirmation_resolver.NO


_ABOUT_THE_PENDING_RE = re.compile(
    r"^(?:這|那|它|這個|那個)?\s*(?:是)?\s*(?:什麼|啥)\s*(?:意思|事|東西)?\s*[?？]?$"
    r"|確認什麼|要確認|為什麼要|什麼動作|哪個動作|會怎樣|有什麼風險|會不會怎樣"
    r"|^(?:可以|好|確定|真的|安全|沒問題)嗎\s*[?？]?$")
# The action a new request replaced, said once in that request's reply.
_SUPERSEDED_NOTE: dict[str, str] = {}


def _asks_about_the_pending(text: str) -> bool:
    """「這是什麼意思」 / 「要確認什麼」 / 「安全嗎」: a question about the action waiting."""
    return bool(_ABOUT_THE_PENDING_RE.search(_normalize(text)))


_SELF_CONTAINED_LOOKUPS = {"weather", "time_or_date", "local_calculation"}


def _clearly_about_something_else(message: str, pending, route_decision) -> bool:
    """A question that cannot be about the action waiting: a lookup that answers itself
    (weather, the date, a sum), or one naming a file the pending action does not."""
    if getattr(route_decision, "reason", "") in _SELF_CONTAINED_LOOKUPS:
        return True
    from app.agent import document_output

    named = document_output._FILE_NAME_RE.search(message or "")
    return bool(named) and named.group(0) not in str(getattr(pending, "summary", "") or "")


def _say_what_was_set_aside(conversation_id: str, envelope: dict) -> None:
    summary = _SUPERSEDED_NOTE.pop(conversation_id, "")
    # A reply that is itself a new confirmation replaces the old one on screen; a note
    # about the old one beside it reads as two questions at once.
    if isinstance(envelope, dict) and envelope.get("confirmation"):
        return
    if summary and isinstance(envelope, dict) and envelope.get("friendly_message"):
        from app.agent import reply_surface

        short = summary if len(summary) <= 40 else summary[:40] + "…"
        reply_surface.append_note(
            envelope, f"剛才等你確認的「{short}」我先取消了，沒有執行；還要做的話再跟我說。")


def _is_question(text: str) -> bool:
    t = _normalize(text)
    return any(w in t for w in _QUESTION_WORDS)


def _rebuild_provider(name: str, model: str):
    """Rebuild the provider for a confirmation RESUME from the pending turn's stored
    provider+model. Uses build_provider_for so EVERY supported provider works — the old
    hardcoded claude/openai/openrouter chain silently returned None for gemini, so a gemini
    user pressing 確認 (publish / delete / open-with-auth …) hit 'provider_init_error'."""
    from app.agent.providers.select import build_provider_for

    provider, _reason = build_provider_for(name)
    if provider is not None and model:
        provider.model = model
    return provider


def _allowed_roots() -> list[str]:
    """The authorized path boundary for path-bearing tools = ALL workspaces the
    user added (read_only + organize + output). This is the read/operate
    boundary; per-level WRITE permission (read_only can't be written) is enforced
    inside the file tools via workspace_policy. A path outside every authorized
    workspace is refused by the safety gate.

    The user's own uploads dir is always readable — files the user explicitly handed to
    小言 via the composer (PC/phone) must be reachable by file_read/_document."""
    from app import paths

    roots = list(database.workspace_roots(None))
    roots.append(str(paths.UPLOADS_PATH))
    return roots


def _ensure_conversation(conversation_id: str) -> str:
    from app.db.models import Conversation

    if not conversation_id:
        conversation_id = uuid.uuid4().hex
    with database.get_session() as s:
        if s.get(Conversation, conversation_id) is None:
            s.add(Conversation(id=conversation_id, title=""))
            s.commit()
    return conversation_id


def _save_message(conversation_id: str, role: str, content: str) -> None:
    from app.db.models import Message

    with database.get_session() as s:
        s.add(Message(conversation_id=conversation_id, role=role, content=content))
        s.commit()


def _context_note(conversation_id: str) -> str:
    state = database.get_conversation_state(conversation_id)
    bits = []
    if state.get("active_browser_url"):
        bits.append(f"active_browser_url: {state['active_browser_url']}")
    if state.get("snapshot_revision"):
        bits.append(f"snapshot_revision: {state['snapshot_revision']}")
    if state.get("last_summary"):
        bits.append(f"last_summary: {state['last_summary']}")
    bits.append("Resolve short follow-ups from the current task state; inspect the page before acting.")
    return "\n".join(bits)


def _persist_context(conversation_id: str, result: dict) -> None:
    cu = result.get("context_update") or {}
    if cu.get("last_candidates"):
        _LAST_CANDIDATES[conversation_id] = cu["last_candidates"]
    database.update_conversation_state(
        conversation_id,
        active_browser_url=cu.get("active_browser_url"),
        snapshot_revision=cu.get("snapshot_revision"),
        last_summary=result.get("friendly_message", "")[:200],
    )


def _persist_interrupt_state(conversation_id: str, intr: dict) -> None:
    """Persist the minimal interrupt state needed by later turns."""
    ts = database.get_task_state(conversation_id) or {}
    ts["last_interrupt_type"] = intr.get("type")
    ts["last_interrupt"] = intr.get("interrupt")
    if intr.get("type") == "abort_publish":
        ts["publish_cancelled"] = True
        ts["pending_after_approval_action"] = None
    _save_task_state(conversation_id, ts)


def _skill_understanding(spec, message: str) -> dict | None:
    """Reproduce the structured understanding hint a skill declares, so the
    response/tone layer sees the same intent the old interceptor set."""
    if spec is None or not getattr(spec, "intent_key", ""):
        return None
    return {"intent": spec.intent_key, "goal": message,
            "requested_actions": list(spec.requested_actions)}


def _skill_asked_it(name: str, conversation_id: str) -> bool:
    """Whether the question 小言 just asked is this skill's own, still open."""
    if name == "flow_command":
        from app.agent.skills import flow_command

        return flow_command._open_draft(conversation_id) is not None
    return False


def _dispatch_skill(message: str, conversation_id: str) -> dict | None:
    """The SKILL layer — runs BEFORE the legacy interceptor waterfall.

    Select a skill via the skill router (precondition filter + one semantic
    judgment) and run it. Returns a FINISHED envelope (user+assistant messages
    saved, _with_conv applied), or None to fall through to the existing waterfall
    unchanged — so any message the skill layer doesn't claim behaves exactly as
    before. Never crashes the turn: any routing/executor error falls back."""
    from app.agent.skills import registry as skill_registry
    from app.agent.skills import router as skill_router

    try:
        # Only tier-1 (pre-understanding) skills are decided here; tier-2 skills
        # need the computed understanding and are dispatched later in the flow.
        sel = skill_router.select(message, {"conversation_id": conversation_id},
                                  candidates=skill_registry.tier_specs(1))
    except Exception as e:  # noqa: BLE001 - skill routing must never crash the turn
        logger.warning("skill dispatch failed, using waterfall: %s", e)
        return None
    if not sel.is_skill:
        return None
    from app.agent import claim_gate

    if not claim_gate.skill_may_claim(sel.skill_name, message):
        return None             # more is asked than this skill does: the model does all of it
    # An answer to what 小言 just asked is the answer, for skills as for the fixed routes:
    # 「提醒大家準時出席」 after 「公告要寫什麼？」 got the reminder skill's 「大概多久之後？」.
    # Unless the question was this skill's own: 「可以」 to 「這樣可以嗎？」 under a drafted
    # flow went to the model, which said 「已為您建立」 with nothing saved.
    if (sel.skill_name in claim_gate.SINGLE_ACTION_SKILLS
            and _answers_xiaoyans_question(conversation_id, message)
            and not _skill_asked_it(sel.skill_name, conversation_id)):
        return None
    spec = skill_registry.get(sel.skill_name)
    fn = skill_registry.executor_for(spec)
    if fn is None:
        return None
    try:
        env = fn(message, conversation_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("skill %s executor failed, using waterfall: %s", sel.skill_name, e)
        return None
    if env is None:
        return None
    # A skill that wraps a legacy interceptor which already saved its messages and
    # applied _with_conv returns the finished envelope as-is (no double save/wrap).
    if getattr(spec, "executor_finishes", False):
        return env
    _save_message(conversation_id, "user", message)
    _save_message(conversation_id, "assistant", env.get("friendly_message", ""))
    return _with_conv(env, conversation_id,
                      understanding=_skill_understanding(spec, message))


# Classifier reasons that POSITIVELY identified a multi-step task. The L2 default
# (`semantic_response_required`) is a fall-through meaning 「nothing matched」, so it
# is not evidence of anything — treating it as such would disable 「播周杰倫的稻香」,
# whose own skill precondition is the authority for that turn.
_POSITIVE_MULTI_STEP_REASONS = frozenset({
    "bounded_deliverable", "research_or_reasoning", "external_workflow",
    "bounded_style_sample",
})


def _single_action_skill_names() -> frozenset[str]:
    """Tier-2 skills that route_ownership declares single-action (L1).

    Derived from the ownership matrix so the two never drift apart.
    """
    from app.agent import route_ownership

    return frozenset(
        owner[: -len("_skill")]
        for intent, level, owner in route_ownership.ROUTE_OWNERSHIP_MATRIX
        if level == task_complexity.TaskComplexity.L1.value and owner.endswith("_skill")
    )


def _task_skill_eligible(name: str, message: str, understanding: dict | None, provider,
                         route_decision=None) -> bool:
    """Tier-2 (post-understanding) skill eligibility, read from the skill spec.

    These skills need full router context (ts / provider / history / trace), so
    EXECUTION stays in the router's `_resolve_*`; this only centralises the
    WHEN-to-run decision in the skill layer. Eligibility mirrors the legacy
    interceptor guards exactly, so gating is behaviour-equivalent. Fail-open (the
    `_resolve_*` functions self-guard) so an unexpected error never drops a task.

    A single-action (L1) skill additionally may not claim a turn the classifier
    judged multi-step. Its own precondition only asks 「can I do my part?」, so
    without this check 「算平均…再做成 Excel 檔」 was answered by the calculate
    skill alone and the file was silently dropped while the reply said 已完成."""
    from app.agent import attachments as _attachments
    from app.agent import claim_gate
    if _attachments.has(message):
        return False
    if not claim_gate.skill_may_claim(name, message):
        return False
    try:
        from app.agent.skills import registry as skill_registry

        if (route_decision is not None
                and name in _single_action_skill_names()
                and route_decision.reason in _POSITIVE_MULTI_STEP_REASONS):
            return False

        spec = skill_registry.get(name)
        if spec is None or not spec.enabled:
            return False
        ctx = {"understanding": understanding or {}, "has_provider": provider is not None}
        return spec.is_eligible(message, ctx)
    except Exception as e:  # noqa: BLE001
        logger.warning("tier-2 skill eligibility check failed for %s: %s", name, e)
        return True


# Calls that act on the outside world or cannot be taken back. A remote (phone
# relay) reply may never release one, whatever risk label the pending turn carries.
_OUTWARD_TOOLS = frozenset({"browser_commit_action", "file_move_to_recycle_bin"})


def _pending_is_outward(pending) -> bool:
    calls = getattr(pending, "pending_calls", None) or []
    return any((c or {}).get("name") in _OUTWARD_TOOLS or (c or {}).get("outward")
               for c in calls if isinstance(c, dict))


def _handle_pending_confirmation(message: str, conversation_id: str, source: str,
                                 pending: confirmation.Pending) -> dict | None:
    """Resolve a pending confirmation before any new intent handling."""
    hearing_env = hearing_check_intent.answer(message)
    if hearing_env is not None:
        hearing_env["friendly_message"] += (
            "\n目前另有一個操作正在等待確認；請回覆確認或取消。"
        )
        hearing_env["status"] = progress.WAITING_CONFIRMATION
        hearing_env["confirmation"] = {"summary": pending.summary, "risk": pending.risk}
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", hearing_env["friendly_message"])
        return _with_conv(hearing_env, conversation_id)
    update_env = product_update_intent.answer(message)
    if update_env is not None:
        update_env["friendly_message"] += (
            "\n目前另有一個操作正在等待確認；更新前請先確認或取消該操作。"
        )
        update_env["status"] = progress.WAITING_CONFIRMATION
        update_env["confirmation"] = {"summary": pending.summary, "risk": pending.risk}
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", update_env["friendly_message"])
        return _with_conv(update_env, conversation_id)
    version_env = product_version_intent.answer(message)
    if version_env is not None:
        # A read-only product question may be answered without consuming or
        # cancelling the pending external action.  This preserves the atomic
        # confirmation invariant while preventing the model from guessing a
        # completely unrelated internal/library version.
        version_env["friendly_message"] += "\n先前等待確認的動作仍保留；要處理它時請回覆確認或取消。"
        version_env["status"] = progress.WAITING_CONFIRMATION
        version_env["confirmation"] = {"summary": pending.summary, "risk": pending.risk}
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", version_env["friendly_message"])
        return _with_conv(version_env, conversation_id)
    if _is_confirm(message, pending) and source == "remote" and (
            getattr(pending, "risk", "") == "high" or _pending_is_outward(pending)):
        msg = ("這是高風險動作(例如發布、刪除、付款),為了安全，這種確認只能在電腦前本人操作，"
               "手機端無法代為確認。任務先保留，等你回到電腦再確認。")
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", msg)
        return _with_conv(
            {"status": progress.WAITING_CONFIRMATION, "friendly_message": msg, "steps": [],
             "confirmation": {"pending": True, "requires_local": True},
             "context_update": {}, "meta": {"reason": "remote_high_risk_confirm_blocked"}},
            conversation_id)

    if _is_confirm(message, pending):
        provider = _rebuild_provider(pending.provider_name, pending.model)
        if provider is None:
            return _with_conv(_provider_failed("provider_init_error"), conversation_id)
        if not confirmation.claim(pending.token_hash):
            return _with_conv(
                {"status": progress.DONE,
                 "friendly_message": "這個確認我已經處理過了，沒有重複執行。",
                 "steps": [], "confirmation": None, "context_update": {}, "meta": {}},
                conversation_id)
        result = _run_loop_safely(
            lambda: loop.resume_with_confirmation(pending, provider, approved=True,
                                                  allowed_roots=_allowed_roots()),
            conversation_id)
        if (result.get("meta") or {}).get("reason") in _PROVIDER_REASON_FRIENDLY:
            # The approved action runs first and the brain afterwards: a brain that then
            # fails has not undone it. 「AI 連線暫時失敗，這次沒有完成」 after a confirmed
            # 發佈 had in fact posted - and invites posting it twice.
            result = {**result, "friendly_message": (
                f"你確認的「{pending.summary}」可能已經做了，但接下來 AI 連線出了問題，我沒能確認結果。"
                "請先看一下畫面，確定還沒完成再叫我重來，免得重複。")}
        _save_message(conversation_id, "assistant", result.get("friendly_message", ""))
        _persist_context(conversation_id, result)
        return _with_conv(result, conversation_id)

    if _is_cancel(message):
        provider = _rebuild_provider(pending.provider_name, pending.model)
        result = (_run_loop_safely(
                      lambda: loop.resume_with_confirmation(pending, provider, approved=False),
                      conversation_id)
                  if provider else {"status": progress.CANCELLED,
                                    "friendly_message": "已取消，沒有繼續執行。", "steps": [],
                                    "confirmation": None, "context_update": {}, "meta": {}})
        confirmation.cancel(pending.token_hash)
        _save_message(conversation_id, "assistant", result.get("friendly_message", ""))
        return _with_conv(result, conversation_id)

    if _is_question(message):
        return _with_conv({
            "status": progress.WAITING_CONFIRMATION,
            "friendly_message": f"目前有一個動作等待確認：{pending.summary}。風險等級：{pending.risk}。請回覆確認或取消。",
            "steps": [], "confirmation": {"summary": pending.summary, "risk": pending.risk},
            "context_update": {}, "meta": {},
        }, conversation_id)

    return _with_conv({
        "status": progress.WAITING_CONFIRMATION,
        "friendly_message": f"目前還有一個動作等待確認：{pending.summary}。請先回覆確認或取消，再開始新的任務。",
        "steps": [], "confirmation": {"summary": pending.summary, "risk": pending.risk},
        "context_update": {}, "meta": {},
    }, conversation_id)


def _run_direct_weather(message: str, conversation_id: str,
                        metrics: TaskMetrics | None) -> dict | None:
    if metrics is not None:
        metrics.mark("first_tool_started_ms")
    result = weather_direct.maybe_handle(message, conversation_id)
    if metrics is not None and result is not None:
        metrics.mark("tool_completed_ms")
        metrics.tool_latency_ms = max(
            0,
            metrics.tool_completed_ms - metrics.first_tool_started_ms,
        )
        steps = result.get("steps") or []
        if any(step.get("verified") for step in steps if isinstance(step, dict)):
            metrics.mark("verification_completed_ms")
        result.setdefault("metrics", {})["time_to_first_action_ms"] = (
            metrics.first_tool_started_ms
        )
    return result


def _execute_turn_decision(message: str, conversation_id: str = "", *, source: str = "local",
                           client_mode: str = "", _emitter: Emitter | None = None,
                           _metrics: TaskMetrics | None = None,
                           _route_decision=None, _turn_generation: int | None = None,
                           _decision_out: dict | None = None,
                           _prior_task_running: bool = False) -> dict:
    # source: "local"(桌面/球,本機操作) 或 "remote"(手機/遠端)。遠端不得核准高風險動作(§安全鐵律)。
    conversation_id = _ensure_conversation(conversation_id)
    route_decision = _route_decision or task_complexity.classify(message)
    # One rule for every fixed route below: it may answer only a turn that asks for
    # nothing besides what it does (app/agent/claim_gate.py).
    from app.agent import claim_gate
    _fixed_ok = claim_gate.may_claim(message) and not _answers_xiaoyans_question(
        conversation_id, message)

    # Pending confirmation is the atomic continuation of the previous tool turn.
    # It must be resolved before a new skill or control command can start.
    pending = confirmation.by_conversation(conversation_id)

    # Said to someone else in the room? The owner's voice needs no name, so a phone call
    # on the speaker was answered sentence by sentence, out loud (addressed.py). Read
    # FIRST: before a 「好」 said to the caller can approve what is waiting, a 「掰掰」 can
    # put 小言 to rest, or a call's sentence can replace a pending question. Left
    # unanswered, the sentence is not saved - it was never 小言's.
    _quiet = _left_unanswered(message, conversation_id, route_decision, pending)
    if _quiet is not None:
        _quiet["conversation_id"] = conversation_id
        return _quiet
    from app.agent import addressed as _addressed, turn_context as _heard_ctx

    if _heard_ctx.heard() == _addressed.AMONG_OTHERS and standby_intent.is_standby(message):
        # 「不用了」 / 「沒事了」 heard among other people's talk and read as meant for 小言:
        # it rests, as it would have by itself - before the interrupt channel can answer
        # 「目前沒有正在進行的工作，不用停」 to it.
        return _standby_reply(message, conversation_id)

    if (pending is not None and standby_intent.is_standby(message)
            and not _is_cancel(message) and not _is_confirm(message, pending)):
        # Told to rest while a question waits: it rests, and the question is withdrawn
        # (_standby_reply). 「不用了」 / 「先不用」 are answers to the question and stay so.
        return _standby_reply(message, conversation_id)

    if pending is not None:
        # A substantive replacement command supersedes a task that is merely
        # waiting for confirmation.  Cancelling the one-time confirmation token
        # is safe and prevents the old action from being resumed later.  Explicit
        # confirm/cancel replies and questions still use the atomic confirmation
        # handler below.
        # A question holds the pending action - 「notepad 是什麼」 or 「是不是會公開給所有
        # 人？」 may be asking about it. But 「會議紀錄.docx 在講什麼」 and 「今天天氣如何」
        # were answered 「目前有一個動作等待確認」 too: a question that is plainly about
        # something else is a new request, and asking it is not agreeing to the old one.
        replacement = (
            not _is_confirm(message, pending)
            and not _is_cancel(message)
            and not _asks_about_the_pending(message)
            # 「對了，先別動」 / 「youtube 先不要」 are about the pending action, half
            # answers to it. They leave it pending rather than silently dropping it.
            and not confirmation_resolver.touches_the_decision(message)
            and ((interrupt_controller.is_new_task_command(message) and not _is_question(message))
                 or _clearly_about_something_else(message, pending, route_decision))
        )
        if replacement:
            _SUPERSEDED_NOTE[conversation_id] = pending.summary
            confirmation.cancel(pending.token_hash)
            ts = database.get_task_state(conversation_id) or {}
            ts["pending_after_approval_action"] = None
            ts["current_stage"] = "superseded"
            _save_task_state(conversation_id, ts)
        else:
            return _handle_pending_confirmation(message, conversation_id, source, pending)

    # A question 小言 asked last turn (「要刪掉「X」這個技能嗎？」) receives its answer
    # before the interrupt channel, skills or anything else can read 「不用了」 / 「好」.
    skill_delete_answer = _answer_pending_skill_delete(message, conversation_id, source)
    if skill_delete_answer is not None:
        return skill_delete_answer

    hearing_env = hearing_check_intent.answer(message)
    if hearing_env is not None:
        _release_topic_locks(conversation_id)
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", hearing_env["friendly_message"])
        return _with_conv(
            hearing_env,
            conversation_id,
            understanding={"intent": "hearing_check", "goal": message},
        )

    # Microphone ownership is local product control, not a chat request. The
    # returned action is applied by the desktop orb and persisted there.
    voice_control_env = voice_control_intent.answer(message)
    if voice_control_env is None:
        # The switch may be one clause of a longer sentence: act on it here (the orb
        # applies it), then answer the rest of the sentence as its own turn.
        _action, _rest = voice_control_intent.find_clause(message)
        if _action:
            voice_control_env = voice_control_intent.answer(
                message[:0] + _clause_text(message, _action))
            if voice_control_env is not None and _rest:
                rest_env = _execute_turn_core(_rest, conversation_id, source=source,
                                              client_mode=client_mode)
                merged = dict(rest_env)
                merged["friendly_message"] = (
                    voice_control_env["friendly_message"].rstrip()
                    + "\n\n" + str(rest_env.get("friendly_message") or "").lstrip())
                merged_meta = dict(merged.get("meta") or {})
                merged_meta.update({k: v for k, v in voice_control_env["meta"].items()
                                    if k.startswith("voice_") or k == "enter_standby"})
                merged["meta"] = merged_meta
                _save_message(conversation_id, "assistant", merged["friendly_message"])
                return _with_conv(merged, conversation_id,
                                  understanding={"intent": "voice_input_control",
                                                 "goal": message})
    if voice_control_env is not None:
        _release_topic_locks(conversation_id)
        _save_message(conversation_id, "user", message)
        _save_message(
            conversation_id, "assistant",
            voice_control_env["friendly_message"],
        )
        return _with_conv(
            voice_control_env,
            conversation_id,
            understanding={"intent": "voice_input_control", "goal": message},
        )

    # App-control intent outranks skills, wake fragments and old Task State.
    update_env = product_update_intent.answer(message)
    if update_env is not None:
        _release_topic_locks(conversation_id)
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", update_env["friendly_message"])
        return _with_conv(
            update_env,
            conversation_id,
            understanding={
                "intent": "product_update",
                "goal": message,
                "clarification_required": (
                    update_env["meta"]["product_update_action"] == "clarify"
                ),
            },
        )

    # Top priority for messages that are not continuing a confirmation: the SKILL layer. The skill
    # router selects a skill by precondition + one semantic judgment, so e.g. a
    # pasted-posts "learn my style" request is decided here and a trigger word that
    # merely appears INSIDE the pasted articles ("停下來" / "每天" / "卡住") can never
    # let interrupt/stop, schedule, feedback or approval hijack it. A message no
    # skill claims returns None -> the legacy waterfall below runs unchanged.
    from app.agent import attachments as _attachments
    attached = _attachments.has(message)
    # A long-running social hand-over (「每天幫我的粉專發布一篇…」), its one authorisation
    # question and the commands that name an assignment have ONE home: the assignment
    # engine. Before the skills, whose routine reader used to book these as routines.
    from app.agent import assignment_route as _assignment_route

    _assignment_env = None if attached else _assignment_route.resolve(message, conversation_id, fixed_ok=_fixed_ok)
    if _assignment_env is not None:
        return _assignment_env
    skill_env = (
        None
        if task_complexity.is_provider_forbidden(route_decision) or attached
        else _dispatch_skill(message, conversation_id)
    )
    if skill_env is not None:
        return skill_env

    remembered = _remember_only(message, conversation_id) if _fixed_ok else None
    if remembered is not None:
        return remembered
    forgot = _forget_only(message, conversation_id) if _fixed_ok else None
    if forgot is not None:
        return forgot

    # One-sentence browser window-mode switch (用前台 / 切背景): a control command, acked
    # and applied to subsequent browser use. Does not touch safety / other skills.
    win_mode = _resolve_window_mode_command(message)
    if win_mode is not None:
        _save_message(conversation_id, "assistant", win_mode["friendly_message"])
        return _with_conv(win_mode, conversation_id,
                          understanding={"intent": "browser_window_mode", "goal": message})

    # 1b) High-priority Interrupt Channel: stop / pause / abort / correction are handled BEFORE normal chat and never queued behind a task.
    # cancel / pause / abort_publish reply immediately (the running loop polls the
    # token and stops). correct / constrain / redirect cancel the old strategy and
    # run ONE corrected turn from the preserved goal (no need to retype).
    intr = interrupt_controller.handle(
        conversation_id,
        message,
        current_generation=_turn_generation,
        task_was_running=_prior_task_running,
    )
    if intr["handled"] and not intr["needs_followup_turn"]:
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", intr["reply"])
        env = {"status": progress.CANCELLED, "friendly_message": intr["reply"],
               "steps": [], "confirmation": None, "context_update": {},
               "meta": {"reason": intr["type"], "interrupt": intr["interrupt"],
                        "stop_voice": bool(intr.get("stop_voice"))}}
        _persist_interrupt_state(conversation_id, intr)
        return _with_conv(env, conversation_id)
    if intr["handled"] and intr.get("rest_text"):
        # The stop is applied; the rest of the sentence is this turn's request.
        _persist_interrupt_state(conversation_id, intr)
        message = intr["rest_text"]
    elif intr.get("type") == interrupt_controller.AMEND and intr.get("merged_text"):
        # Sent straight here while the first piece ran (the web page): this turn
        # runs both pieces; the orb's later resend is merged in _execute_turn_core.
        interrupt_controller._PENDING_AMEND.pop(conversation_id, None)
        message = intr["merged_text"]

    # 1a9) 「暫停接收新任務」. The flag was set by the tray and the API and read by
    # nothing, so a paused 小言 kept starting new work. Checked AFTER the interrupt
    # channel on purpose: a pause stops new tasks, it never stops 停 from stopping one.
    from app.runtime import lifecycle as _lifecycle

    # is_paused, not accepts_new_task: only the owner's pause may refuse a chat. A
    # service state such as ERROR or STOPPING set by some subsystem would otherwise
    # lock the owner out of talking to 小言 at all.
    if _lifecycle.is_paused():
        text = "我現在暫停接收新任務。要我繼續工作，在小言球的選單按「恢復」就好。"
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", text)
        return _with_conv({"status": progress.NEEDS_USER_ATTENTION, "friendly_message": text,
                           "steps": [], "confirmation": None, "context_update": {},
                           "meta": {"reason": "paused", "tool_loop": False}},
                          conversation_id)

    # 1b0) Playback control: 「把音樂關掉」 was chat and the music kept playing;
    # 「把音樂關掉進入待機狀態」 was only a standby. Media keys, checked on the speakers.
    from app.agent import media_control
    _media_parsed = media_control.parse(message) if _fixed_ok else None
    if (_media_parsed and _media_parsed["action"] in (media_control.NEXT, media_control.PREVIOUS)
            and not _media_parsed["standby"]):
        # 換一首 in the app that is playing (YouTube / Spotify / a local player),
        # checked by its title - the media key alone changed nothing on YouTube.
        _switched = media_control.switch_track(
            _media_parsed["action"], conversation_id, hint=_media_parsed.get("hint", ""),
            user_title=(database.get_setting("user_title", "") or "").strip())
        if _switched is not None:
            _save_message(conversation_id, "user", message)
            _save_message(conversation_id, "assistant", _switched.get("friendly_message", ""))
            return _with_conv(_switched, conversation_id)
    # The same one rule as every fixed route: 「把音樂關掉，提醒我十點睡覺」 pressed
    # pause and dropped the reminder - handle() was the one media path not gated.
    _media = media_control.handle(
        message, (database.get_setting("user_title", "") or "").strip()) if _fixed_ok else None
    if _media is not None:
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", _media["message"])
        env = {"status": progress.DONE if _media["ok"] else progress.FAILED,
               "friendly_message": _media["message"],
               "steps": [{"tool": _media.get("tool") or "desktop_press_key", "success": _media["ok"],
                          "verified": _media["verified"]}],
               "confirmation": None, "context_update": {},
               "meta": {"reason": "media_control", "action": _media["action"],
                        "verified": _media["verified"], "tool_loop": False,
                        "enter_standby": _media["standby"]}}
        return _with_conv(env, conversation_id)

    # 1b0-vol) The speaker volume: a switch, like the media keys. 「音量調到15」 went to the
    # model (3-5 s) and met a spend-cap rate limit there (installed log, 2026-11-20 22:27).
    from app.agent import volume_intent
    _vol = volume_intent.parse(message) if _fixed_ok else None
    if _vol is not None:
        _vol_env = _set_volume(_vol)
        if _vol_env is not None:
            _save_message(conversation_id, "user", message)
            _save_message(conversation_id, "assistant", _vol_env["friendly_message"])
            return _with_conv(_vol_env, conversation_id)

    # 1b0a) 「要我把它記成一個技能嗎？」 - the answer to that offer keeps the request
    # that was repeated, instead of being read as a new question about skills.
    _kept = _resolve_repetition_offer(message, conversation_id)
    if _kept is not None:
        return _kept

    # 1b0b) Which brain answers is the owner's choice: approve a switch, or go back.
    _brain_env = _resolve_brain_switch_command(message, conversation_id)
    if _brain_env is not None:
        return _brain_env

    # 1b1) Standby / rest command (待機 / 休息 / 安靜 / 沒事了) — a LOCAL control command:
    # 小言 just goes quiet and waits. It must NEVER need the LLM, so it works even when the
    # AI 連線 is down (the exact bug: 「待機」/「休息了」went to the loop → "AI 連線暫時不可用").
    if standby_intent.is_standby(message):
        return _standby_reply(message, conversation_id)

    # 1b1-) 「開啟主動提醒」/「關閉主動提醒」 — the owner's switch for looking ahead.
    from app.runtime import proactive_alerts

    _alerts = proactive_alerts.command(message)
    if _alerts:
        r = proactive_alerts.switch(_alerts)
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", r)
        env = {"status": progress.DONE, "friendly_message": r, "steps": [],
               "confirmation": None, "context_update": {},
               "meta": {"reason": "proactive_alerts_" + _alerts, "tool_loop": False}}
        return _with_conv(env, conversation_id)

    # 1b1a) Wake-only greeting ("小言" / "Friday 起床" / "在嗎") — 只是叫醒,沒任務。
    # 本地秒回一句招呼,不跑完整 LLM 推理迴圈(使用者:喊名字後回應很慢)。
    from app.agent import wake_greeting
    _names = _assistant_wake_names()
    if wake_greeting.is_wake_greeting(message, _names) or wake_greeting.is_plain_greeting(message):
        from app.agent import daily_brief, quick_line
        # The first greeting of the day is answered with the day: weather where the
        # owner lives and what is still booked (daily_brief; facts only, once a day).
        day = None
        if daily_brief.enabled():
            try:
                day = daily_brief.brief("早安" if daily_brief.local_hour() < 11 else "嗨")
            except Exception:  # noqa: BLE001 - a brief must never cost the greeting
                day = None
        r = day or quick_line.say(quick_line.WAKE, message,
                                  (database.get_setting("user_title", "") or "").strip())
        _release_topic_locks(conversation_id)   # 中性招呼=換題,清掉舊的實價鎖等
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", r)
        env = {"status": progress.DONE, "friendly_message": r, "steps": [],
               "confirmation": None, "context_update": {},
               "meta": {"reason": "daily_brief" if day else "wake_greeting", "tool_loop": False}}
        return _with_conv(env, conversation_id)

    if wake_greeting.is_unclear_wake_fragment(message, _names):
        r = wake_greeting.unclear_reply()
        _release_topic_locks(conversation_id)
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", r)
        env = {"status": progress.NEEDS_USER_ATTENTION, "friendly_message": r, "steps": [],
               "confirmation": None, "context_update": {},
               "meta": {"reason": "unclear_wake_fragment", "tool_loop": False}}
        return _with_conv(env, conversation_id)

    # 1b0) 「你學會了哪些技能？」 / 「把某某技能刪掉」 — both already existed in the skill
    # store, but nothing routed to them: the first was answered with an unrelated
    # offer to search the web, and the second asked the user for the skill's file
    # path. Answer from the real inventory, locally.
    inventory = _resolve_skill_inventory(message, conversation_id)
    if inventory is not None:
        return inventory

    # 1b1a) 「記住我的密碼是…」 — the memory layer silently refuses credential-like
    # content, so the loop had no way to know and answered 「已經安全地存入我的記憶
    # 中」 while quoting the password back. That reply is itself the leak: it is
    # shown, spoken aloud, and written into the transcript, the summary and the
    # task state. Refuse locally, and never repeat the value.
    if user_memory.is_secret_store_request(message):
        r = user_memory.secret_refusal_reply()
        # Saving the raw turn would write the credential straight into the
        # transcript — the exact thing the reply promises not to do. Keep a
        # placeholder so the conversation still reads coherently.
        _save_message(conversation_id, "user", "（這則訊息含有機密資料，未保存內容）")
        _save_message(conversation_id, "assistant", r)
        env = {"status": progress.DONE, "friendly_message": r, "steps": [],
               "confirmation": None, "context_update": {},
               "meta": {"reason": "secret_storage_refused", "tool_loop": False}}
        return _with_conv(env, conversation_id,
                          understanding={"intent": "memory_write",
                                         "goal": "（含機密資料，未保存）"})

    # 1b1b) Vague/contentless request ("幫我" / "在嗎") — ask WHAT to help with instead of
    # letting the loop invent an action (the bug: a bare 「幫我」 opened YouTube). Local, no LLM.
    # A bare verb 「開」 is normally contentless, but it IS resolvable while a
    # candidate list is on screen ("開" = open the one we just listed). Only the
    # bare-verb rule is relaxed there; a contentless 「幫我」 stays a clarification.
    _bare_verb_resolvable = bool(_LAST_CANDIDATES.get(conversation_id)) and \
        vague_request.is_bare_action_verb(message)
    # 「幫我寫一篇關於台灣房市的臉書貼文草稿」 then 「幫我寫」 (or 「幫我查明天台北的天氣」
    # then 「幫我查」): the short one repeats the long one, which named what to act on.
    # These two checks ran before that was looked at and asked 「要寫什麼？」.
    _continues = bool(understanding._earlier_request_with_object(
        message, database.recent_messages(conversation_id, limit=8)))
    # A time word on its own after a recent turn is a follow-up (「明天台北天氣」 then
    # 「今天呢」); only a fresh 「今天」 is asked what it is about.
    _follow_up_time = bool(vague_request.bare_time_word(message)) and \
        _talked_recently(conversation_id)
    # 小言 just asked something: a short phrase is the answer (「要存到哪裡？」 →
    # 「桌面的」), not a sentence cut off.
    _answers_a_question = _last_reply_was_a_question(conversation_id)
    if vague_request.is_vague(message) and not _bare_verb_resolvable and not _continues \
            and not _follow_up_time and not _answers_a_question \
            and not understanding.lookup_subject_missing(message):
        r = vague_request.clarify_reply(message)
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", r)
        env = {"status": progress.NEEDS_USER_ATTENTION, "friendly_message": r, "steps": [],
               "confirmation": None, "context_update": {},
               "meta": {"reason": "vague_request_clarify", "tool_loop": False}}
        return _with_conv(env, conversation_id)

    # A bare lookup verb has no object.  Intercept it before provider selection
    # and before Task State can make an old topic look current.
    missing_lookup = None if _continues else _subjectless_lookup_clarification(message)
    if missing_lookup is not None:
        r = missing_lookup["friendly_message"]
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", r)
        return _with_conv(
            missing_lookup,
            conversation_id,
            understanding={"intent": "research", "goal": message,
                           "clarification_required": True,
                           "missing_information": ["查詢主題"]},
        )

    # 1b1c) Meta-question about routing ("這個你自己做還是要上網找 AI?") — answer locally
    # from the ai_tool_router brain, no LLM round. Not a request to DO the task.
    if capability_inquiry.is_inquiry(message):
        r = capability_inquiry.answer(message)
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", r)
        env = {"status": progress.DONE, "friendly_message": r, "steps": [],
               "confirmation": None, "context_update": {},
               "meta": {"reason": "capability_inquiry", "tool_loop": False}}
        if capability_inquiry.is_general_question(message):
            # Heard as a sentence about what it is - never as 「共 14 項，清單在畫面上」.
            env["meta"]["spoken"] = capability_inquiry.SPOKEN
        return _with_conv(env, conversation_id)

    version_env = product_version_intent.answer(message)
    if version_env is not None:
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", version_env["friendly_message"])
        return _with_conv(version_env, conversation_id,
                          understanding={"intent": "product_version_inquiry", "goal": message})

    direct_doc = (document_output.maybe_handle(message, conversation_id)
                  if not claim_gate.joins_another_request(message) else None)
    if direct_doc is not None:
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", direct_doc.get("friendly_message", ""))
        return _with_conv(direct_doc, conversation_id)

    direct_weather = (
        _run_direct_weather(message, conversation_id, _metrics)
        if route_decision.owner == "weather_direct" and _fixed_ok
        else None
    )
    if direct_weather is not None:
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", direct_weather.get("friendly_message", ""))
        return _with_conv(direct_weather, conversation_id)

    # 1b2) Human feedback on the just-finished task ("你抓錯頁了") -> flip its experience.
    fb = _apply_experience_feedback(message, conversation_id)
    if fb is not None:
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", fb["friendly_message"])
        return _with_conv(fb, conversation_id)

    # 1c) Resume a stopped task: pick up from the last safe
    # checkpoint; never restore a cancelled publish authorization.
    if interrupt_intent.is_resume(message):
        resumed = _resume_message(conversation_id)
        if resumed is not None:
            message = resumed  # carry the preserved goal into a fresh turn

    # 1d) Contextual approval: "OK" after a shown draft = publish THIS
    # draft. Resolve BEFORE generic understanding so the agreed publish actually runs
    # instead of being mistaken for fresh chat (and stopping at the clipboard).
    approval = _resolve_contextual_approval(conversation_id, message, source=source)
    if approval is not None:
        if approval[0] == "reply":
            _save_message(conversation_id, "user", message)
            _save_message(conversation_id, "assistant", approval[1])
            env = {"status": approval[2], "friendly_message": approval[1], "steps": [],
                   "confirmation": None, "context_update": {},
                   "meta": {"reason": "contextual_resolution"}}
            return _with_conv(env, conversation_id)
        # ("publish", rewritten): run the loop with the explicit publish instruction.
        _save_message(conversation_id, "user", message)  # keep the user's real "OK"
        message = approval[1]

    # 1e) Generic draft -> fill -> commit flow: a state-dependent "OK", a fill request, or a commit request. Site-agnostic; stops
    # before any high-risk commit. Facebook/Gmail/LINE are only profiles.
    if approval is None:
        draft_replay = _resolve_show_current_draft(conversation_id, message)
        if draft_replay is not None:
            _save_message(conversation_id, "user", message)
            _save_message(conversation_id, "assistant", draft_replay.get("friendly_message", ""))
            return _with_conv(draft_replay, conversation_id,
                              understanding=_social_draft_understanding(message))
        filled = _resolve_commit_flow(conversation_id, message, source=source)
        if filled is not None:
            _save_message(conversation_id, "user", message)
            _save_message(conversation_id, "assistant", filled.get("friendly_message", ""))
            return _with_conv(filled, conversation_id)

    # 2) Provider selection (honest).
    history = database.recent_messages(conversation_id, limit=8)
    if approval is None:  # for an approval-publish the real "OK" was already saved
        _save_message(conversation_id, "user", message)

    release_status_env = release_status_intent.answer(message)
    if release_status_env is not None:
        _save_message(conversation_id, "assistant", release_status_env.get("friendly_message", ""))
        return _with_conv(release_status_env, conversation_id,
                          understanding={"intent": "release_status_inquiry",
                                         "goal": message})

    voice_acceptance_env = voice_acceptance_intent.answer(message)
    if voice_acceptance_env is not None:
        _save_message(conversation_id, "assistant", voice_acceptance_env.get("friendly_message", ""))
        return _with_conv(voice_acceptance_env, conversation_id,
                          understanding={"intent": "voice_acceptance_session",
                                         "goal": message})

    field_acceptance_env = field_acceptance_intent.answer(message)
    if field_acceptance_env is not None:
        _save_message(conversation_id, "assistant", field_acceptance_env.get("friendly_message", ""))
        return _with_conv(field_acceptance_env, conversation_id,
                          understanding={"intent": "field_acceptance_session",
                                         "goal": message})

    skill_marketplace_status_env = skill_marketplace_status_intent.answer(message)
    if skill_marketplace_status_env is not None:
        _save_message(conversation_id, "assistant",
                      skill_marketplace_status_env.get("friendly_message", ""))
        return _with_conv(skill_marketplace_status_env, conversation_id,
                          understanding={"intent": "skill_marketplace_status",
                                         "goal": message})

    from app.agent import api_budget as _budget_intent

    if _budget_intent.asks_about_budget(message):
        budget_reply = _budget_intent.answer()
        _save_message(conversation_id, "assistant", budget_reply)
        return _with_conv({"status": progress.DONE, "friendly_message": budget_reply,
                           "steps": [], "confirmation": None, "context_update": {},
                           "metrics": {"llm_rounds": 0, "tool_calls": 0},
                           "meta": {"reason": "api_budget", "tool_loop": False}},
                          conversation_id,
                          understanding={"intent": "api_budget", "goal": message})

    from app.desktop import demonstration as _demo

    # Watching a demonstration is explicit at both ends: it starts on being asked
    # and it says so, and the stop is only recognised while it is actually running,
    # so an ordinary 「好了」 never reaches it.
    if _demo.asks_to_start(message):
        started = _demo.start_session()
        _save_message(conversation_id, "assistant", started["note"])
        return _with_conv({"status": progress.DONE, "friendly_message": started["note"],
                           "steps": [], "confirmation": None, "context_update": {},
                           "metrics": {"llm_rounds": 0, "tool_calls": 0},
                           "meta": {"reason": "demonstration_started", "tool_loop": False}},
                          conversation_id,
                          understanding={"intent": "demonstration", "goal": message})
    if _demo.is_recording() and _demo.asks_to_stop(message):
        stopped = _demo.stop_session()
        _demo.offer_to_keep(conversation_id, stopped.get("steps") or [])
        _save_message(conversation_id, "assistant", stopped["note"])
        return _with_conv({"status": progress.DONE, "friendly_message": stopped["note"],
                           "steps": [], "confirmation": None,
                           "context_update": {"demonstration_steps": stopped.get("steps") or []},
                           "metrics": {"llm_rounds": 0, "tool_calls": 0},
                           "meta": {"reason": "demonstration_reviewed", "tool_loop": False}},
                          conversation_id,
                          understanding={"intent": "demonstration", "goal": message})

    # The point of watching is 「do it once and it knows how」, so the steps have to
    # reach the skill store. They go through the same path a spoken lesson takes:
    # a draft, a name, and the owner's confirmation before anything is saved.
    if _demo.has_pending(conversation_id):
        from app.agent.skills import teach_skill as _teach

        if _demo.awaiting_name(conversation_id):
            kept = _demo.keep_as_skill(conversation_id, message)
            if kept.get("ok"):
                reply = ("好，「" + kept["name"] + "」我記下來了。以後你說這個名字，我就照這個順序做。"
                         + chr(10) + chr(10) + kept["instruction"].split(chr(10) + chr(10) + "這是主人示範")[0]
                         + chr(10) + chr(10) + "想先試一次，就說「" + kept["name"] + "」；要固定時間做，"
                         + "說「每天早上九點做" + kept["name"] + "」這樣就行。")
            else:
                reason = str(kept.get("reason") or "")
                if reason.startswith("not_saved"):
                    # The draft was written and the install failed. Saying 「記下來了」
                    # here would be the false claim this whole flow exists to avoid.
                    reply = ("步驟我整理好了，但沒能存進技能庫，所以下次叫不出來。"
                             "你可以再跟我說一次，或直接把步驟講給我記。")
                else:
                    reply = "我沒有看到可以記的步驟，這次先不記。"
            _save_message(conversation_id, "assistant", reply)
            return _with_conv({"status": progress.DONE, "friendly_message": reply,
                               "steps": [], "confirmation": None, "context_update": {},
                               "metrics": {"llm_rounds": 0, "tool_calls": 0},
                               "meta": {"reason": "demonstration_kept", "tool_loop": False}},
                              conversation_id,
                              understanding={"intent": "demonstration", "goal": message})
        if _teach._is_yes(message):
            ask = _demo.ask_for_name(conversation_id)
            _save_message(conversation_id, "assistant", ask)
            return _with_conv({"status": progress.NEEDS_USER_ATTENTION, "friendly_message": ask,
                               "steps": [], "confirmation": None, "context_update": {},
                               "metrics": {"llm_rounds": 0, "tool_calls": 0},
                               "meta": {"reason": "demonstration_naming", "tool_loop": False}},
                              conversation_id,
                              understanding={"intent": "demonstration", "goal": message})
        if _teach._is_no(message):
            _demo.drop(conversation_id)
            reply = "好，這次看到的我不記。"
            _save_message(conversation_id, "assistant", reply)
            return _with_conv({"status": progress.DONE, "friendly_message": reply,
                               "steps": [], "confirmation": None, "context_update": {},
                               "metrics": {"llm_rounds": 0, "tool_calls": 0},
                               "meta": {"reason": "demonstration_discarded", "tool_loop": False}},
                              conversation_id,
                              understanding={"intent": "demonstration", "goal": message})
        _demo.drop(conversation_id)   # anything else -> the offer lapses, nothing kept

    goal_status_env = goal_status_intent.answer(message)
    if goal_status_env is not None:
        _save_message(conversation_id, "assistant", goal_status_env.get("friendly_message", ""))
        return _with_conv(goal_status_env, conversation_id,
                          understanding={"intent": "goal_status",
                                         "goal": message})

    social_draft_hint = _social_draft_understanding(message, database.get_task_state(conversation_id) or {})
    image_asset_hint = _task_skill_eligible("social_image_asset", message, None, None)
    style_learning_hint = _looks_like_style_learning_request(message)

    direct_fill = _resolve_direct_editor_fill(conversation_id, message,
                                              database.get_task_state(conversation_id) or {},
                                              social_draft_hint)
    if direct_fill is not None:
        _save_message(conversation_id, "assistant", direct_fill.get("friendly_message", ""))
        return _with_conv(direct_fill, conversation_id,
                          understanding={"intent": "fill_editor",
                                         "goal": message,
                                         "requested_actions": ["fill_editor"]})

    # 「要送出嗎？」 was asked by the LINE route itself: the answer is its, even though it
    # answers 小言's question (which otherwise steps fixed routes aside). 「好」 went to the
    # model, which pressed Enter through a second, vaguer question (live test, 2026-11-09).
    _line_answer = direct_local_tasks.awaits_line_answer(conversation_id)
    direct_local = (
        None
        if (social_draft_hint or image_asset_hint or style_learning_hint or attached
            or (not _fixed_ok and not _line_answer))
        else direct_local_tasks.maybe_handle(message, conversation_id, metrics=_metrics,
                                             source=source)
    )
    if direct_local is not None:
        _save_message(conversation_id, "assistant", direct_local.get("friendly_message", ""))
        return _with_conv(direct_local, conversation_id,
                          understanding={"intent": direct_local.get("meta", {}).get("reason", "direct_local_task"),
                                         "goal": message})

    image_only = (_resolve_image_asset_request(conversation_id, message)
                  if image_asset_hint and _fixed_ok
                  else None)
    if image_only is not None:
        _save_message(conversation_id, "assistant", image_only.get("friendly_message", ""))
        return _with_conv(image_only, conversation_id,
                          understanding={"intent": "image_generation",
                                         "goal": message,
                                         "requested_actions": ["generate_image"]})

    fast_news = (None if social_draft_hint or attached or not _fixed_ok
                 else _resolve_fast_news_route(conversation_id, message, None))
    if fast_news is not None:
        env, fast_u = fast_news
        _finish_turn(conversation_id, env, database.get_task_state(conversation_id) or {}, fast_u)
        return _with_conv(env, conversation_id, understanding=fast_u)

    fast_web_search = (None if social_draft_hint or attached or not _fixed_ok
                       else _resolve_fast_web_search_route(conversation_id, message))
    if fast_web_search is not None:
        env, fast_u = fast_web_search
        _finish_turn(conversation_id, env, database.get_task_state(conversation_id) or {}, fast_u)
        return _with_conv(env, conversation_id, understanding=fast_u)

    # General tool-type skill: local aggregate-statistics calculation (no provider,
    # no browser). Eligibility + execution both in the skill; gated like image_asset.
    calc = (_run_calculate_skill(conversation_id, message)
            if _task_skill_eligible("calculate", message, None, None, route_decision) else None)
    if calc is not None:
        _save_message(conversation_id, "assistant", calc.get("friendly_message", ""))
        return _with_conv(calc, conversation_id,
                          understanding={"intent": "calculation", "goal": message,
                                         "requested_actions": ["calculate"]})

    # General tool-type skill: read a named document (Word/Excel/PDF/CSV/text) through
    # the qualified file_read_document tool and show its content.
    read_doc = (_run_read_document_skill(conversation_id, message)
                if _task_skill_eligible("read_document", message, None, None) else None)
    if read_doc is not None:
        _save_message(conversation_id, "assistant", read_doc.get("friendly_message", ""))
        return _with_conv(read_doc, conversation_id,
                          understanding={"intent": "read_document", "goal": message,
                                         "requested_actions": ["read_file"]})

    # General tool-type skill: turn pasted delimited rows into a downloadable
    # CSV/Excel table via the qualified make_table tool.
    table = (_run_make_table_skill(conversation_id, message)
             if _task_skill_eligible("make_table", message, None, None) else None)
    if table is not None:
        _save_message(conversation_id, "assistant", table.get("friendly_message", ""))
        return _with_conv(table, conversation_id,
                          understanding={"intent": "make_table", "goal": message,
                                         "requested_actions": ["make_table"]})

    # YouTube play: 「播 X」-> play the first/best result by URL (or list a few for a
    # vague query). URL navigation, never visual clicking. Phase 2 (pick one of a
    # pending list: 播第N個) is checked BEFORE a fresh play. Same dispatch on both paths.
    yt_pick = _resolve_youtube_pick(conversation_id, message)
    if yt_pick is not None:
        _save_message(conversation_id, "assistant", yt_pick.get("friendly_message", ""))
        return _with_conv(yt_pick, conversation_id,
                          understanding={"intent": "youtube_play", "goal": message,
                                         "requested_actions": ["play_media"]})
    yt = (_run_youtube_play_skill(conversation_id, message)
          if _task_skill_eligible("youtube_play", message, None, None, route_decision) else None)
    if yt is not None:
        _save_message(conversation_id, "assistant", yt.get("friendly_message", ""))
        return _with_conv(yt, conversation_id,
                          understanding={"intent": "youtube_play", "goal": message,
                                         "requested_actions": ["play_media"]})

    # Read a public URL's text in the background (HTTP, no visual/login) and summarise.
    web = (_run_read_webpage_skill(conversation_id, message)
           if _task_skill_eligible("read_webpage", message, None, None) else None)
    if web is not None:
        _save_message(conversation_id, "assistant", web.get("friendly_message", ""))
        return _with_conv(web, conversation_id,
                          understanding={"intent": "read_webpage", "goal": message,
                                         "requested_actions": ["read_webpage"]})

    # Phase 2 of file_browse (state-gated): the user picks one item from a pending
    # listing -> open just that one. Checked before a fresh browse so a selection is
    # never re-listed; returns None when no browse is pending.
    pick = _resolve_browse_selection(conversation_id, message)
    if pick is not None:
        _save_message(conversation_id, "assistant", pick.get("friendly_message", ""))
        return _with_conv(pick, conversation_id,
                          understanding={"intent": pick.get("meta", {}).get("reason", "file_browse"),
                                         "goal": message})
    # Phase 1: deterministic find/list of a user-named folder (complete + blacklist).
    browse_env = (_run_file_browse_skill(conversation_id, message)
                  if _task_skill_eligible("file_browse", message, None, None, route_decision) else None)
    if browse_env is not None:
        _save_message(conversation_id, "assistant", browse_env.get("friendly_message", ""))
        return _with_conv(browse_env, conversation_id,
                          understanding={"intent": "file_browse", "goal": message,
                                         "requested_actions": ["list_files"]})

    # L0/L1 are owned by local deterministic controllers, and this gate still runs
    # before provider selection so a conversational turn never buys an LLM call.
    #
    # Reaching here means every deterministic owner already declined. For L0 that
    # is a real answer — there is nothing to do but ask what the user wants. For
    # L1 it means the CLASSIFIER over-claimed: it named an owner that could not
    # deliver. Ending there answered 「幫我算 12+34」 with 「缺少必要資訊」, which is
    # a dead end created by our own misrouting, not by anything the user did. So
    # an unresolved L1 escalates once to the loop that can actually do the work.
    if task_complexity.is_provider_forbidden(route_decision):
        if route_decision.level == task_complexity.TaskComplexity.L1:
            route_decision = task_complexity.escalate_unresolved(route_decision)
            logger.info("L1 owner %s did not resolve the turn; escalating to the agent loop",
                        route_decision.escalated_from or "")
            if _decision_out is not None:
                _decision_out["decision"] = route_decision
        else:
            reply = "我在。請直接告訴我你要處理的事情。"
            env = {
                "status": progress.NEEDS_USER_ATTENTION,
                "friendly_message": reply,
                "steps": [],
                "confirmation": None,
                "context_update": {},
                "meta": {
                    "reason": "deterministic_owner_unresolved",
                    "tool_loop": False,
                    "route_class": "deterministic",
                },
            }
            _save_message(conversation_id, "assistant", reply)
            return _with_conv(env, conversation_id,
                              understanding={"intent": route_decision.intent, "goal": message})

    provider, reason = select_provider()
    # Writing code goes to Claude when the owner set its key (task_brains); the owner's
    # own brain stays as the fallback for this turn.
    own_provider, routed_to = provider, ""
    if provider is not None:
        from app.agent import task_brains
        from app.agent.providers.select import build_provider_for

        wanted = task_brains.provider_for_turn(message)
        if wanted and wanted != getattr(provider, "name", ""):
            other, _why = build_provider_for(wanted)
            if other is not None:
                provider, routed_to = other, wanted
    brain = _apply_brain(provider, message, client_mode=client_mode)
    trace = _new_trace(conversation_id, message, provider, reason)
    if routed_to:
        trace["task_brain"] = routed_to
    if brain:
        trace["brain"] = brain
    brain_reachable = (provider is not None) and _ai_brain_reachable()

    # Brain gate: a low-risk LOCAL task (play YouTube / open site / screenshot / read screen /
    # organize files) must NEVER dead-end on an AI problem. If there is no provider OR
    # the brain is unreachable, try the deterministic local fallback first; only a
    # high-risk / semantic task stops with an honest, differentiated message.
    if provider is None or not brain_reachable:
        fb = _degraded_handle(message, conversation_id, brain_reason=reason or "brain_unreachable")
        if fb is not None:
            trace["degraded_fallback_entered"] = True
            _enrich_trace(trace, fb); fb.setdefault("meta", {})["trace"] = trace
            _log_trace(trace)
            _save_message(conversation_id, "assistant", fb.get("friendly_message", ""))
            return _with_conv(fb, conversation_id)
        if provider is None:
            env = _provider_failed(reason); env.setdefault("meta", {})["trace"] = trace
            _log_trace(trace)
            return _with_conv(env, conversation_id)

    # 3) Drive the Planner loop with conversation context + a structured understanding.
    trace["planner_entered"] = True
    u, ts, note = _prepare_turn(
        message, conversation_id, history, provider=provider,
        route_decision=route_decision,
        metrics=_metrics,
    )
    from app.agent import upload_task as _upload_task

    _which = _upload_task.which_video_question(message, u)
    if _which:
        u["clarification_required"] = True
        u["clarify_question"] = _which
        u["clarify_reason"] = "upload_file_unknown"
    clarification = _understanding_clarification(u)
    if clarification is not None:
        trace["final_response_source"] = "understanding_clarification_gate"
        clarification.setdefault("meta", {})["trace"] = trace
        _log_trace(trace)
        _finish_turn(conversation_id, clarification, ts, u)
        return _with_conv(clarification, conversation_id, understanding=u)
    # Writing code goes to the web chat the owner routes code to (task_brains: 「做程式就轉
    # claude」, 「直接轉換成網頁」): its answer is the reply, with the code as the page itself
    # copies it. A request that also wants the code run or saved gives the loop that code;
    # a web chat that cannot do it now (signed out, asks to verify the owner) leaves the
    # turn to the owner's brain, said once.
    from app.agent import task_brains as _task_brains

    web_fallback, _web_ai = "", _task_brains.web_ai_for_turn(message, conversation_id)
    if _web_ai:
        trace["task_brain"] = f"{_web_ai}_web"
        with progress_bus.tool_scope(_emitter, "ask_other_ai"):
            got = _task_brains.ask_web_for_code(_web_ai, message, conversation_id)
        if got.get("error_type") == "task_cancelled":
            # Stopped by what the owner said next (which the next turn answers) is not
            # 「stopped at the owner's word」: 「好，停下來了，沒有再等它回答。」 was saved into
            # the conversation between two halves of a sentence (installed log, 2026-11-11).
            _over = interrupt_controller.taken_over(conversation_id)
            env = {"status": progress.CANCELLED,
                   "friendly_message": ("好，照你剛剛說的接著做。" if _over
                                        else "好，停下來了，沒有再等它回答。"),
                   "steps": [], "confirmation": None, "context_update": {},
                   "meta": {"reason": "task_cancelled", "tool_loop": False, "route_class": "task_brain_web",
                            **({"superseded": True} if _over else {})}}
            env["meta"]["trace"] = trace
            _log_trace(trace); _finish_turn(conversation_id, env, ts, u)
            return _with_conv(env, conversation_id, understanding=u)
        if got.get("answer") and not _task_brains.asks_more_than_code(message):
            env = {"status": progress.DONE, "friendly_message": _task_brains.code_reply(got),
                   "steps": [], "confirmation": None, "context_update": {},
                   "meta": {"reason": "task_brain_web", "tool_loop": False, "route_class": "task_brain_web",
                            "task_brain": got.get("ai"), "copied_from_page": bool(got.get("copied"))}}
            trace["final_response_source"] = "task_brain_web"
            env["meta"]["trace"] = trace
            _log_trace(trace); _finish_turn(conversation_id, env, ts, u)
            return _with_conv(env, conversation_id, understanding=u)
        if got.get("answer"):
            note += _task_brains.code_note(got)
        else:
            own = _task_brains.NAMES.get(getattr(provider, "name", ""), getattr(provider, "name", ""))
            web_fallback = _task_brains.fallback_note(_web_ai, str(got.get("why") or ""), doer=own)
            trace["task_brain_fallback"] = {"from": f"{_web_ai}_web", "why": got.get("error_type")}
    # Read-only posting-style learning: connect the intent to the REAL tool chain
    # (open own profile -> read posts -> learn style) instead of free-form chat that
    # fabricated a draft. Honest on failure; never asks the user to paste posts.
    style_learn = (_run_style_learning_cancellable(message, conversation_id, ts)
                   if (_task_skill_eligible("style_learning_from_profile", message, u, provider)
                       or _has_pending_style_retry(conversation_id, message))
                   else None)
    if style_learn is not None:
        style_learn.setdefault("meta", {})["trace"] = trace
        trace["final_response_source"] = "style_learning"
        _log_trace(trace)
        _finish_turn(conversation_id, style_learn, ts, u)
        return _with_conv(style_learn, conversation_id, understanding=u)
    social_fast_u = _social_draft_understanding(message, ts)
    if social_fast_u:
        u.update(social_fast_u)
    trace["web_first"] = bool((u.get("execution_strategy") or {}).get("web_first"))
    fast_draft = (_resolve_fast_draft_preview(provider, message, conversation_id, ts, u, history, trace)
                  if _task_skill_eligible("social_draft_preview", message, u, provider)
                  else None)
    if fast_draft is not None:
        fast_draft.setdefault("meta", {})["trace"] = trace
        trace["local_controller_entered"] = True
        trace["final_response_source"] = "fast_draft_preview"
        _log_trace(trace)
        _finish_turn(conversation_id, fast_draft, ts, u)
        return _with_conv(fast_draft, conversation_id, understanding=u)
    # 時間範圍誠實: a yes to「{label}沒有找到…要不要找近期的?」 widens the same topic.
    widen = _resolve_widen_news(conversation_id, message)
    if widen is not None:
        widen.setdefault("meta", {})["trace"] = trace
        trace["final_response_source"] = widen["meta"]["reason"]
        _log_trace(trace); _finish_turn(conversation_id, widen, ts, u)
        return _with_conv(widen, conversation_id, understanding=u)
    # Anaphora: 『列清單 → 第N個 提取重點/讀內容』 → fetch+summarise THAT item directly,
    # never search the ordinal phrase. Generic over any prior list (news / web_search).
    open_ref = _resolve_open_list_reference(conversation_id, message)
    if open_ref is not None:
        open_ref.setdefault("meta", {})["trace"] = trace
        trace["final_response_source"] = open_ref["meta"]["reason"]
        _log_trace(trace)
        _finish_turn(conversation_id, open_ref, ts, u)
        return _with_conv(open_ref, conversation_id, understanding=u)
    list_ref = _resolve_list_reference(conversation_id, message)
    # A route that cannot produce a file must not claim a turn that asked for one.
    # Every multi-step benchmark case failed this way: the news route answered the
    # first half of 「查新聞…整理成 Word 檔」 in under two seconds and reported success
    # with no file. task_complexity already calls these turns bounded_deliverable —
    # nothing was asking it.
    fast_route_ok = deliverable_gate.allows_fast_route(message)
    if list_ref is not None and fast_route_ok:
        list_ref.setdefault("meta", {})["trace"] = trace
        trace["final_response_source"] = list_ref["meta"]["reason"]
        _log_trace(trace)
        _finish_turn(conversation_id, list_ref, ts, u)
        return _with_conv(list_ref, conversation_id, understanding=u)
    news_digest = (_resolve_news_digest_from_last_list(conversation_id, message)
                   if fast_route_ok else None)
    if news_digest is not None:
        news_digest.setdefault("meta", {})["trace"] = trace
        trace["final_response_source"] = news_digest["meta"]["reason"]
        _log_trace(trace)
        _finish_turn(conversation_id, news_digest, ts, u)
        return _with_conv(news_digest, conversation_id, understanding=u)
    # Deterministic news listing: 『列新聞』 → per-article clickable headlines (Google News
    # RSS), before any browser preflight. No items → falls through to the loop honestly.
    news_list = _resolve_news_list(conversation_id, message, u)
    if news_list is not None:
        news_list.setdefault("meta", {})["trace"] = trace
        trace["final_response_source"] = "news_list"
        _log_trace(trace)
        _finish_turn(conversation_id, news_list, ts, u)
        return _with_conv(news_list, conversation_id, understanding=u)
    direct_fill = _resolve_direct_editor_fill(conversation_id, message, ts, u)
    if direct_fill is not None:
        direct_fill.setdefault("meta", {})["trace"] = trace
        trace["local_controller_entered"] = True
        trace["final_response_source"] = "deterministic_web_composer"
        _log_trace(trace)
        _finish_turn(conversation_id, direct_fill, ts, u)
        return _with_conv(direct_fill, conversation_id, understanding=u)
    # 實價登錄 answers from the ministry's published files before any browser opens:
    # its query page keeps the form in an iframe that needs a debug channel into the
    # owner's Chrome, and the web-search fallback produced numbers nobody could check.
    if (u.get("target_resolution") or {}).get("task_type") == "real_price_query" \
            and not _asks_only_to_open(message):
        from app.agent import router_real_price as _rp_module
        rp_open = _rp_module.answer_from_open_data(message, conversation_id, trace)
        if rp_open is not None:
            rp_open.setdefault("meta", {})["trace"] = trace
            # The user's words were saved at provider selection. Saving them again
            # here doubled every real-price question, and the repetition counter
            # read one ask as two.
            _save_message(conversation_id, "assistant", rp_open["friendly_message"])
            _log_trace(trace); _finish_turn(conversation_id, rp_open, ts, u)
            return _with_conv(rp_open, conversation_id, understanding=u)
    # HARD web-first preflight: open/switch the target site + build page_context BEFORE
    # the Planner/Tool loop; enforced by the router, not by a prompt.
    if _opens_while_thinking(message, u):
        # A post: the platform's page opens while the model thinks its first step; the
        # first screen step waits for it (preflight_gate; owner chose speed, 2026-11-07).
        import contextvars

        from app.agent import preflight_gate, turn_context

        _ctx = contextvars.copy_context()
        # The owner's own words live on this thread; the page opens on another, and whether
        # it may open a work window of its own is decided from those words.
        _owner_words = turn_context.owner_text() or message

        def _beside():
            turn_context.set_owner_text(_owner_words)
            return _ctx.run(_web_preflight, conversation_id, message, u, trace, beside_the_turn=True)

        preflight_gate.start(conversation_id, _beside)
        _res = u.get("target_resolution") or {}
        _plat = _res.get("platform") or _res.get("target_site") or _res.get("target_url") or "目標網站"
        note += (f"\n小言正在開啟「{_plat}」；不要自己再開新分頁或重開網址，"
                 "第一個瀏覽器動作會等它開好再做。")
    else:
        pf = _web_preflight(conversation_id, message, u, trace)
        if pf["stop"]:
            env = pf["envelope"]; env.setdefault("meta", {})["trace"] = trace
            _log_trace(trace); _finish_turn(conversation_id, env, ts, u)
            return _with_conv(env, conversation_id, understanding=u)
        note += pf.get("note_addition", "")
    # Deterministic Query Form Agent for a real-price query: once
    # the OFFICIAL page is open, LOCK the task to it and run the form agent; never let
    # the LLM freelance into source-fallback / "site abnormal". Runs whenever the site
    # opened (web_task_entry_entered), not only when UIA observe succeeded.
    rp = _run_real_price_if_ready(
        conversation_id, message, u=u, provider=provider, trace=trace, task_state=ts)
    if rp is not None:
        rp.setdefault("meta", {})["trace"] = trace
        _log_trace(trace); _finish_turn(conversation_id, rp, ts, u)
        return _with_conv(rp, conversation_id, understanding=u)
    profile = _task_profile(u)
    if profile.get("composer_workflow"):
        from app.social import composer_workflow as _composer_workflow

        note += _composer_workflow.note(profile["composer_workflow"])
        if profile["composer_workflow"].get("publish_after_yes"):
            # 「問過我再發」: the words are no authorization; the owner's yes to the question
            # that names the Page, the post and the button is.
            profile["publish_authorized"] = False
    profile["memory_captured"] = bool(u.get("memory_captured"))
    profile["user_is_asking"] = user_memory.is_asking(message)
    if source == "remote":
        # A phone relay turn never carries a publish authorization: the loop's commit
        # step then stops for a confirmation, and a remote confirmation of an outward
        # action is refused (_handle_pending_confirmation).
        profile["publish_authorized"] = False
        profile["remote_source"] = True
    elif _routine_post(u) and _booked_exact_post(u):
        # A post whose exact words the owner approved when they booked it
        # (social_schedule_posts): at its time nobody is there to answer, and the yes to
        # the booking question - which showed these words - is the authorization. It covers
        # that text only; the press is still checked against the account on the page.
        profile["publish_authorized"] = True
        profile["routine_post"] = True
    elif _routine_post(u):
        # 「每天早上九點在脆發一篇房地產新聞」: the post is written NOW and the owner has not
        # seen it. Booking the routine did not approve words that did not exist yet - a
        # draft is prepared, nothing is published (P0b S7, owner 2026-12-01; this replaces
        # 「排了就自己發」 of 2026-10-19).
        profile["publish_authorized"] = False
        profile["routine_draft_only"] = True
        profile["requested_actions"] = [a for a in (profile.get("requested_actions") or [])
                                        if a not in ("publish", "schedule", "verify_publication")]
    # Persist the canonical graph before the first tool starts.  The loop writes
    # each verified transition back to this same task_id; without this seed the
    # first transition had no durable owner and progress was lost on restart.
    if isinstance(profile.get("task_graph"), dict) and profile["task_graph"]:
        _save_task_state(conversation_id, ts)
    # Freshness (§即時資訊): decide whether this question needs REAL up-to-date data.
    # A-tier (volatile facts: news/stock/weather/scores/…) → inject a directive so the
    # model really searches (no 太極, no fabricating); the loop's gate is the backstop.
    # Creative/opinion/explain/stable → no directive, full model flexibility (不變笨).
    from app.agent import freshness as _freshness
    fresh = _freshness.classify(message, u)
    note += _freshness.directive(fresh)
    from app.agent import read_it_aloud as _read_aloud_ask

    if _read_aloud_ask.asks_to_read_aloud(message):
        note += _read_aloud_ask.NOTE                         # speak it, never a file to download
    note += _list_reference_note(conversation_id, message)   # 「第N個」非url-read → 給模型線索
    from app.agent import time_scope
    note += time_scope.directive(time_scope.parse(message))  # 時間範圍誠實(股價/天氣/一般)
    profile["freshness"] = fresh
    trace["freshness"] = {"tier": fresh.get("tier"), "kind": fresh.get("kind")}
    # Heard by voice with no name, and nothing recognised it as a request: it may be the
    # owner talking on the phone. The model is told so and may leave it unanswered.
    _maybe_aside = _may_be_said_to_someone_else(u, conversation_id, message, source)
    if _maybe_aside:
        from app.agent import addressed as _aside

        note += _aside.aside_note()
        profile["maybe_aside"] = True
    result = _run_loop_safely(
        lambda: loop.run_tool_loop(provider, message, conversation_id=conversation_id,
                                   allowed_roots=_allowed_roots(), history=history,
                                   context_note=note, task_profile=profile,
                                   emitter=_emitter, metrics=_metrics),
        conversation_id)
    if _maybe_aside:
        from app.agent import addressed as _aside

        if _aside.is_aside_mark(str(result.get("friendly_message") or "")):
            return _leave_unanswered(conversation_id, message, u, result)
    # A provider may fail over only before any tool action started. Reusing the
    # same conversation, Task State, success conditions and context note avoids
    # replaying completed work. The change is always disclosed to the user.
    if routed_to and _is_provider_failure(result) and _safe_to_failover(result):
        # The company this job was routed to could not answer (no credit, refused, down):
        # the owner's own brain does it, said once, and that company rests a while.
        from app.agent import task_brains

        why = task_brains.rest(routed_to, str((result.get("meta") or {}).get("reason") or ""))
        _apply_brain(own_provider, message, client_mode=client_mode)
        retried = _run_loop_safely(
            lambda: loop.run_tool_loop(
                own_provider, message, conversation_id=conversation_id,
                allowed_roots=_allowed_roots(), history=history,
                context_note=note, task_profile=profile,
                emitter=_emitter, metrics=_metrics,
            ),
            conversation_id,
        )
        if not _is_provider_failure(retried):
            names = task_brains.NAMES
            retried["friendly_message"] = (
                f"（{names.get(routed_to, routed_to)} {('的' + why) if why else '這次沒接上'}，改由 "
                f"{names.get(getattr(own_provider, 'name', ''), getattr(own_provider, 'name', ''))} 來寫。）\n\n"
                + str(retried.get("friendly_message") or ""))
            retried.setdefault("meta", {})["task_brain_fallback"] = {
                "from": routed_to, "to": getattr(own_provider, "name", "")}
            result = retried
        provider = own_provider
    if _is_provider_failure(result) and _safe_to_failover(result):
        failed_name = getattr(provider, "name", "")
        alternate, _failover_reason = select_failover_provider(failed_name)
        if alternate is not None and not _brain_switch_allowed():
            # 「不要自動切換 要切換要問」: the owner picked this brain. When it cannot
            # answer, say so and ask - do not quietly hand the conversation to
            # another company's model.
            ask = _offer_a_different_brain(conversation_id, message, failed_name,
                                           alternate.name, result)
            _enrich_trace(trace, ask); ask.setdefault("meta", {})["trace"] = trace
            _log_trace(trace); _finish_turn(conversation_id, ask, ts, u)
            return _with_conv(ask, conversation_id, understanding=u)
        if alternate is not None:
            alternate_brain = _apply_brain(alternate, message, client_mode=client_mode)
            retried = _run_loop_safely(
                lambda: loop.run_tool_loop(
                    alternate, message, conversation_id=conversation_id,
                    allowed_roots=_allowed_roots(), history=history,
                    context_note=note, task_profile=profile,
                    emitter=_emitter, metrics=_metrics,
                ),
                conversation_id,
            )
            if not _is_provider_failure(retried):
                result = retried
                # 「切換提示只要顯示一次」: the same banner on every reply was noise.
                if database.get_setting("brain_switch_notified", "") != alternate.name:
                    database.set_setting("brain_switch_notified", alternate.name)
                    notice = f"{failed_name} 現在連不上，這次改用 {alternate.name} 回答。"
                    result["friendly_message"] = notice + "\n\n" + str(
                        result.get("friendly_message") or ""
                    )
                result.setdefault("meta", {})["provider_failover"] = {
                    "from": failed_name,
                    "to": alternate.name,
                    "task_id_preserved": True,
                    "tool_replay": False,
                    "brain": alternate_brain,
                }
    # Post-loop safety net: if the loop could not REACH a provider (TLS, outage, rate
    # limit), don't dead-end a low-risk task; fall back to deterministic local
    # execution. Not when the provider answered and refused our request -- see
    # _may_fall_back_locally.
    if _is_provider_failure(result) and _may_fall_back_locally(result):
        _reason = result.get("meta", {}).get("reason", "provider_error")
        trace["planner_error"] = _reason
        _br = ("rate_limited" if (_reason == "rate_limited" or _is_rate_limit(_reason))
               else "overloaded" if _is_overloaded(_reason) else "provider_error")
        fb = _degraded_handle(message, conversation_id, brain_reason=_br)
        if fb is not None:
            trace["degraded_fallback_entered"] = True
            result = fb
    if web_fallback and not _is_provider_failure(result):
        result["friendly_message"] = web_fallback + "\n\n" + str(result.get("friendly_message") or "")
        result.setdefault("meta", {})["task_brain_fallback"] = trace.get("task_brain_fallback")
    _enrich_trace(trace, result); result.setdefault("meta", {})["trace"] = trace
    _log_trace(trace)
    _finish_turn(conversation_id, result, ts, u)
    return _with_conv(result, conversation_id, understanding=u)


def withdraw_waiting_question(conversation_id: str) -> str:
    """Resting declines what was waiting for a yes; returns what it was ("" when nothing).

    「是待機」 was asked 「現在讓電腦睡眠。要我動手嗎？」; the owner said 「待機」, 小言 rested,
    and the question stayed open for half an hour - a 「好」 said to 小言 after waking it
    would have put the computer to sleep (installed log, 2026-11-11). Also called for a
    rest the orb took by itself (api/chat.chat_record)."""
    try:
        pending = confirmation.by_conversation(conversation_id)
        if pending is None:
            return ""
        confirmation.cancel(pending.token_hash)
        try:
            ts = database.get_task_state(conversation_id) or {}
            if ts:
                ts["pending_after_approval_action"] = None
                ts["current_stage"] = "superseded"
                _save_task_state(conversation_id, ts)
        except Exception:  # noqa: BLE001 - the question is withdrawn either way
            pass
        logger.info("a waiting question was withdrawn by a rest: %s", str(pending.summary or "")[:60])
        return str(pending.summary or "").strip()
    except Exception:  # noqa: BLE001 - resting must not fail on bookkeeping
        return ""


def _standby_reply(message: str, conversation_id: str) -> dict:
    from app.agent import quick_line

    r = quick_line.say(quick_line.STANDBY, message,
                       (database.get_setting("user_title", "") or "").strip())
    withdrawn = withdraw_waiting_question(conversation_id)
    if withdrawn:
        r = r.rstrip() + f"剛剛問你的「{withdrawn}」我就先不做了。"
    _save_message(conversation_id, "user", message)
    _save_message(conversation_id, "assistant", r)
    env = {"status": progress.DONE, "friendly_message": r, "steps": [],
           "confirmation": None, "context_update": {},
           "meta": {"reason": "standby", "enter_standby": True, "tool_loop": False}}
    return _with_conv(env, conversation_id)


def _assistant_name() -> str:
    try:
        from app.voice import wake_names

        return wake_names.configured_name()
    except Exception:  # noqa: BLE001
        return ""


def said_to_someone_else(message: str, conversation_id: str, *, doing_now: str = "") -> bool:
    """The light model's reading of a sentence heard among other people's talk: True only
    when it is sure the sentence was said to them (addressed.py). No provider, no answer
    in time, any doubt: False. Shared by the chat turn and the interrupt channel."""
    from app.agent import addressed, intent_judgment

    try:
        provider, _reason = select_provider()
        if provider is None or not _ai_brain_reachable():
            return False
        history = database.recent_messages(conversation_id, limit=4, include_time=True)
        return addressed.said_to_someone_else(
            message, history, llm_call=intent_judgment.make_caller(provider), doing_now=doing_now)
    except Exception:  # noqa: BLE001 - a judgement that fails leaves the turn as it was
        return False


def _may_be_said_to_someone_else(u: dict | None, conversation_id: str, message: str,
                                 source: str = "local") -> bool:
    """Is this a sentence the model should first read for whom it was meant? One the orb
    heard by voice with no name (`no_name`) that is not the answer to a question 小言
    asked a moment ago. Every fixed route has already declined it by the time this is
    asked.

    Not narrowed to 「what no classifier named as a request」: those names are weak in
    exactly these sentences - 「我是範例房屋的王先生，請問您哪裡找」 is `open_result`
    (找), and a taught skill's trigger word in a caller's sentence made it 「work」 - and
    both were answered (live, 2026-11-14). The note costs no extra request, and a real
    request is plainly one to the model that reads it."""
    from app.agent import addressed, turn_context as _turn_context

    if _turn_context.heard() != addressed.NO_NAME or source == "remote":
        return False
    try:
        before = database.recent_messages(conversation_id, limit=4, include_time=True)
        while before and before[-1].get("role") == "user":
            before = before[:-1]                 # this sentence itself was saved already
        if addressed.just_asked(before):
            return False
    except Exception:  # noqa: BLE001 - not knowing is reading it
        pass
    return True


def _leave_unanswered(conversation_id: str, message: str, u: dict | None, result: dict) -> dict:
    """The model read the sentence as said to someone else: nothing is answered, said or
    kept. The sentence saved at the start of the turn is taken out again, and a fact the
    capture kept from it is put back as it was (a caller's 「我是範例房屋的王先生」 had
    become the owner's occupation, 2026-11-10)."""
    from app.agent import addressed

    try:
        from sqlmodel import select

        from app.db.models import Message

        with database.get_session() as s:
            row = s.exec(select(Message).where(
                Message.conversation_id == conversation_id, Message.role == "user",
                Message.content == message).order_by(Message.id.desc())).first()
            if row is not None:
                s.delete(row)
                s.commit()
    except Exception:  # noqa: BLE001 - the reply is still left unsaid
        logger.info("addressed: the unanswered sentence could not be taken out again")
    if (u or {}).get("memory_captured"):
        try:
            from app.agent import memory_versions

            before = memory_versions.pick()
            if before and before.get("id"):
                memory_versions.restore(str(before["id"]))
        except Exception:  # noqa: BLE001
            logger.info("addressed: memory kept from the unanswered sentence was not put back")
    logger.info("addressed: left unanswered by the model's own reading (voice, no name), %d chars",
                len(message or ""))
    quiet = addressed.envelope(_assistant_name())
    quiet["conversation_id"] = conversation_id
    quiet["metrics"] = result.get("metrics") or quiet.get("metrics")
    return quiet


def _left_unanswered(message: str, conversation_id: str, route_decision, pending=None) -> dict | None:
    """The quiet reply when this sentence was said to someone else; None to go on.

    Asked only in the situation the client reported (the owner's voice, no name, other
    people talking, no exchange with 小言 under way). A command a fixed route owns
    (「明天天氣怎麼樣」) runs whoever else is in the room, and 「有聽到嗎」 is always
    answered; a greeting or a parting word is read like any other sentence (「喂你好」,
    「好，掰掰」 begin and end a phone call). A bare yes is never an approval here: it is
    not thought about, it is asked for again with the name."""
    from app.agent import addressed, turn_context as _turn_context

    if _turn_context.heard() == addressed.NO_NAME and addressed.answers_the_phone(message):
        # 「喂」「喂你好」 by voice with no name: the phone being picked up. (Longer
        # sentences heard that way are read by the model that answers - see
        # _may_be_said_to_someone_else.)
        return addressed.envelope(_assistant_name())
    if _turn_context.heard() != addressed.AMONG_OTHERS:
        return None
    if pending is not None and confirmation_resolver.reply_kind(
            message, getattr(pending, "summary", "") or "") == confirmation_resolver.YES:
        # Something is waiting for a yes. Said seconds after 小言 asked, with nothing in
        # between, it is the answer; any later it may be the caller's - nothing is
        # approved on it. (With nothing waiting, 「繼續」 / 「OK」 are ordinary words.)
        try:
            asked = addressed.just_asked(
                database.recent_messages(conversation_id, limit=3, include_time=True))
        except Exception:  # noqa: BLE001 - not knowing is not a yes
            asked = False
        if asked:
            return None
        return addressed.envelope(_assistant_name(), unsure=True, line=addressed.unsure_yes_line(
            message, _assistant_name()))
    if getattr(route_decision, "reason", "") == "hearing_check":
        return None
    if getattr(route_decision, "level", None) == task_complexity.TaskComplexity.L1:
        return None
    if not said_to_someone_else(message, conversation_id):
        return None
    return addressed.envelope(_assistant_name())


def handle_chat(message: str, conversation_id: str = "", *, source: str = "local",
                client_mode: str = "", heard: str = "") -> dict:
    """Synchronous transport adapter over the single turn core."""
    return _execute_turn_core(
        message, conversation_id, source=source, client_mode=client_mode,
        **({"heard": heard} if heard else {})
    )


# News listing + list-reference reading were extracted to router_news.py (god-file
# split, behavior-preserving). Re-exported so existing callers + tests using
# `router._resolve_news_list` etc. keep working; bound at import time, before any
# handle_chat call uses them.
from app.agent.router_news import (  # noqa: E402
    _NEWS_COUNT_DEFAULT, _NEWS_COUNT_MAX,
    _parse_news_count, _strip_news_count, _extract_news_topic, _resolve_news_list,
    _news_envelope, _shape_news_items, _resolve_widen_news, _wants_read_detail,
    _ordinal_target, _looks_like_gn_shell, _name_match_target, _resolve_list_reference,
    _resolve_open_list_reference, _resolve_news_digest_from_last_list, _list_reference_note,
)


def _resolve_fast_news_route(conversation_id: str, message: str,
                             u: dict | None = None) -> tuple[dict, dict] | None:
    """Resolve deterministic news/list follow-ups before provider selection.

    News listing and "read the second item" are pure local/web-fetch routes. Keeping
    them after provider selection made common "list today's news" tasks pay the LLM
    setup cost even though the tool loop is not needed.
    """
    env = _resolve_widen_news(conversation_id, message)
    if env is None:
        env = _resolve_open_list_reference(conversation_id, message)
    if env is None:
        env = _resolve_list_reference(conversation_id, message)
    if env is None:
        env = _resolve_news_digest_from_last_list(conversation_id, message)
    if env is None:
        env = _resolve_news_list(conversation_id, message, u)
    if env is None:
        return None
    reason = (env.get("meta") or {}).get("reason") or "news_list"
    env.setdefault("meta", {})["pre_provider_route"] = True
    return env, {
        "intent": reason,
        "goal": message,
        "requested_actions": ["read_news"],
        "execution_strategy": {"route": "deterministic_news"},
    }


_FAST_WEB_SEARCH_VERBS = (
    "查", "查詢", "查一下", "搜尋", "搜索", "找", "找一下", "幫我找", "列出",
    "整理", "有哪些", "推薦", "比較",
)
_FAST_WEB_SEARCH_RESULT_CUES = (
    "搜尋結果", "搜索結果", "結果", "連結", "鏈結", "網址", "網頁", "網站",
    "資料來源",
)
_FAST_WEB_SEARCH_BROWSER_CUES = (
    "用 chrome", "用chrome", "用 google", "用google", "打開 google", "打開google",
    "開 google", "開google", "開啟 google", "開啟google",
)
_FAST_WEB_SEARCH_BLOCK_CUES = (
    "實價登錄", "實價", "房價", "均價", "成交", "天氣", "播放", "youtube", "YouTube",
    "開啟", "打開", "登入", "發文", "發布", "發佈", "下單", "轉帳", "刪除", "下載",
    "表格", "試算表", "Excel", "excel", "CSV", "csv",
)


# 「整理一下剛剛的搜尋結果」 searched the web for 「一下剛剛的」 and replaced the list the
# user was pointing at; 「查一下我的健檢結果」 searched 「我的健檢」 and 「幫我整理這次會議
# 的結果」 searched 「這次會議的」. 結果 is a result cue, but these results are ALREADY
# here - on screen, or in the user's own records - and a fresh web search is never
# the way to reach them.
_EARLIER_RESULT_RE = re.compile(
    r"(?:剛剛|剛才|上面|前面|上一個|上一次|之前|先前|以上|這次|那次|上次|這些|那些|這份|那份|這個|那個)"
    r"[^，。,.!?！？]{0,10}(?:結果|資料|內容|搜尋|清單|連結)")
_PERSONAL_RECORD_RE = re.compile(r"我(?:自己)?的|我們的|我家的?|自己的")


def _parse_fast_web_count(message: str) -> int:
    m = re.search(r"(\d{1,2})\s*(?:個|項|筆|則|篇|條|種|款|家|間)", message or "")
    if not m:
        return 5
    return max(1, min(10, int(m.group(1))))


def _extract_fast_web_query(message: str) -> str:
    q = (message or "").strip()
    q = re.sub(r"^小言[，,\s]*", "", q, flags=re.I)
    q = re.sub(r"^(?:幫我|請|麻煩|可以幫我|你幫我)\s*", "", q)
    q = re.sub(r"(?:列出|整理|摘要|重點|結果|資料|有哪些|推薦|比較)\s*(?:\d{1,2}\s*)?", " ", q)
    q = re.sub(r"(?:查一下|查詢|搜尋|搜索|幫我找|找一下|找)\s*", " ", q)
    # Filler is not part of what to search for: 「整理一下…」 left 一下 in the query.
    q = re.sub(r"一下|幫我|幫忙|麻煩|給我|我想(?:要)?|請", " ", q)
    q = re.sub(r"\d{1,2}\s*(?:個|項|筆|則|篇|條|種|款|家|間)", " ", q)
    q = re.sub(r"[，,。.!?？：:\s]+", " ", q).strip()
    return q


def _resolve_fast_web_search_route(conversation_id: str, message: str) -> tuple[dict, dict] | None:
    """Return search result titles/snippets without opening a browser or LLM loop.

    This is intentionally conservative. Browser-open, media, real-price, weather and
    external-action tasks keep their existing routes. The result is a list of search
    candidates; reading a specific page remains the generic list-reference path.
    Advice, recommendation and option-comparison questions must go through the
    normal understanding/agent path so search evidence is synthesized into an
    answer instead of being pasted as a list of pages.
    """
    text = (message or "").strip()
    if not text:
        return None
    low = text.lower()
    if any(cue.lower() in low for cue in _FAST_WEB_SEARCH_BROWSER_CUES):
        return None
    if any(cue.lower() in low for cue in _FAST_WEB_SEARCH_BLOCK_CUES):
        return None
    if understanding.is_option_advice_request(text):
        return None
    if not any(cue in text for cue in _FAST_WEB_SEARCH_VERBS):
        return None
    if not any(cue in text for cue in _FAST_WEB_SEARCH_RESULT_CUES):
        return None
    if re.search(r"https?://|[A-Za-z]:\\|\\\\", text):
        return None
    if _EARLIER_RESULT_RE.search(text) or _PERSONAL_RECORD_RE.search(text):
        return None

    query = _extract_fast_web_query(text)
    if len(query) < 2:
        return None
    max_results = _parse_fast_web_count(text)

    from app.research import web_search as _web_search

    res = _web_search.search(query, max_results=max_results)
    if not res.get("ok"):
        reason = res.get("error") or "search_unavailable"
        env = {
            "status": progress.FAILED,
            "friendly_message": f"我剛剛直接搜尋「{query}」，但搜尋服務暫時沒有回應（{reason}）。",
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 1},
            "meta": {"reason": "web_search_results_failed", "tool_loop": False,
                     "pre_provider_route": True, "query": query, "error": reason},
        }
        return env, {"intent": "web_search_results", "goal": message,
                     "requested_actions": ["web_search"],
                     "execution_strategy": {"route": "deterministic_web_search"}}

    rows = (res.get("results") or [])[:max_results]
    candidates = [{"index": i + 1, "name": (row.get("title") or row.get("url") or "").strip(),
                   "url": row.get("url") or "", "snippet": (row.get("snippet") or "").strip()}
                  for i, row in enumerate(rows) if row.get("url")]
    if not candidates:
        msg = f"我直接搜尋「{query}」，目前沒有找到可靠結果。"
    else:
        lines = [f"我先找到 {len(candidates)} 個「{query}」相關結果："]
        for item in candidates:
            snippet = item.get("snippet") or "這筆結果沒有提供摘要。"
            lines.append(f"{item['index']}. {item['name']}\n摘要：{snippet}")
        lines.append("你可以接著說「第二個內容」或「讀第一個」，我會直接讀那一頁。")
        msg = "\n".join(lines)
    env = {
        "status": progress.DONE,
        "friendly_message": msg,
        "sources": [{"title": item["name"], "url": item["url"], "kind": "search"}
                    for item in candidates],
        "steps": [],
        "confirmation": None,
        "context_update": {"last_candidates": candidates,
                           "last_summary": f"{query} 搜尋結果"},
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "web_search_results", "tool_loop": False,
                 "pre_provider_route": True, "query": query, "count": len(candidates)},
    }
    return env, {"intent": "web_search_results", "goal": message,
                 "requested_actions": ["web_search"],
                 "execution_strategy": {"route": "deterministic_web_search"}}


def _resolve_direct_editor_fill(conversation_id: str, message: str,
                                ts: dict, u: dict | None = None) -> dict | None:
    """Direct deterministic path for "put this text into the social editor".

    This is not a second loop. It routes an already-specific, low-level operation to
    the same generic web_composer_agent used by contextual OK flows, avoiding a model
    improvising browser clicks after the router already knows platform + content.
    """
    from app.browser import site_profiles

    draft = _clean_social_body(_extract_inline_editor_content(message))
    if len(draft) < 2:
        return None
    u_dict = u if isinstance(u, dict) else {}
    platform = (publish_intent.detect_platform(message)
                or u_dict.get("target_platform", "")
                or (u_dict.get("target_resolution") or {}).get("platform", ""))
    if not platform:
        return None
    low = (message or "").lower()
    fill_cues = (
        "\u653e\u9032", "\u653e\u5230", "\u8cbc\u5230", "\u8cbc\u9032",
        "\u586b\u5230", "\u586b\u9032", "\u8f38\u5165\u5230", "\u8f38\u5165\u9032",
        "\u767c\u6587\u6846", "\u8cbc\u6587\u6846", "\u7de8\u8f2f\u6846",
        "composer", "compose box", "post box",
    )
    if not any(c in message or c in low for c in fill_cues):
        return None
    profile = site_profiles.get_profile(platform=platform)
    ts["draft_body"] = draft
    ts["target_platform"] = platform
    ts["pending_state"] = commit_flow.DRAFT_APPROVED
    return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                               reason="direct_editor_fill")


def _resolve_fast_draft_preview(provider, message: str, conversation_id: str,
                                ts: dict, u: dict | None,
                                history: list | None, trace: dict | None = None) -> dict | None:
    """Fast path for draft-preview content tasks.

    Drafting is a thinking task, not a computer-operation task. Research-enabled
    drafts fetch recent source headlines first, then render a Xiaoyan-side article
    card and store the draft for the later OK/publish command.
    """
    u = u or {}
    level = u.get("content_task_level")
    actions = set(u.get("requested_actions") or [])
    if level not in (publish_intent.PREVIEW, publish_intent.DRAFT_CONTENT):
        return None
    if "show_preview" not in actions or actions & {"fill_editor", "publish", "schedule"}:
        return None
    # A request that names OTHER deliverables besides the draft is not this path's.
    # 「幫我查楊梅區三個主要社區的行情，整理成表格，再幫我寫一篇貼文草稿」 was
    # answered in 7 seconds with 「草稿已經整理好了」 and zero tool calls: no research,
    # no table, three requests collapsed into the last one. task_complexity had
    # already assigned the turn to the agent loop with a POSITIVE reason; only a
    # fall-through reason (nothing recognised) may leave this fast path in charge.
    from app.agent import fallthrough, task_complexity

    # Narrow on purpose: bounded_multi_step means several deliverables ARE being asked
    # for now. A cross_app_workflow (先打草稿給我看，我說 OK 再發) is one deliverable
    # with a later step gated on the user, and that belongs here.
    decision = task_complexity.classify(message)
    if decision.intent == "bounded_multi_step" \
            and not fallthrough.reason_unresolved(decision):
        if trace is not None:
            trace["fast_draft_yielded_to_loop"] = decision.reason
        return None
    if provider is None:
        return None

    fast_provider = _fast_text_provider(provider) or provider
    platform = u.get("target_platform") or ts.get("target_platform") or _detect_social_platform_safe(message)
    platform_label = _PLATFORM_LABEL.get(platform, platform or "\u793e\u7fa4")
    topic = u.get("draft_topic") or ts.get("draft_topic") or _extract_social_topic(message)
    force_ai_test = _requires_ai_test_label(message)
    image_requested = bool(u.get("requires_image_generation")) or image_assets.wants_image(message)
    research = {}
    sources_text = ""
    # Honest research: if the task ASKED for research (requested_actions \u220b research) OR
    # the news flag is set, actually fetch sources \u2014 never claim research in the plan yet
    # silently skip it (the flag and the action list must not disagree).
    if u.get("requires_news_research") or ("research" in actions):
        # The same search words the news list uses: the raw \u300c\u6700\u65b0\u7684\u623f\u5730\u7522\u65b0\u805e\u300d brought back
        # global REIT dividends for a post the owner meant about Taiwan's housing market.
        from app.agent import news_topic as _news_topic

        search_topic = _news_topic.normalize(router_news._extract_news_topic(topic or "")) or topic
        research = news_research.recent_news(search_topic or "\u623f\u5730\u7522", limit=5)
        items = research.get("items") or []
        if items:
            lines = []
            for idx, item in enumerate(items[:5], 1):
                lines.append(
                    f"{idx}. {item.get('title','')} | {item.get('source','')} | {item.get('published_at','')}"
                )
            sources_text = "\n".join(lines)
    system = (
        "\u4f60\u662f\u4e00\u500b\u4e2d\u6587\u793e\u7fa4\u8cbc\u6587\u7684\u6587\u6848\u8166\u3002"
        "\u8acb\u53ea\u8f38\u51fa\u6e96\u5099\u8cbc\u5230\u793e\u7fa4\u5e73\u53f0\u7684\u8cbc\u6587\u672c\u9ad4\u3002\n"
        "\u4e0d\u8981\u8f38\u51fa\u8aaa\u660e\u3001\u4e0d\u8981\u8f38\u51fa\u8349\u7a3f\u6a19\u984c\u3001"
        "\u4e0d\u8981\u8f38\u51fa ---\u3001\u4e0d\u8981\u8f38\u51fa\u300c\u82e5\u60f3\u8abf\u6574\u300d"
        "\u6216\u300c\u8aaa OK \u518d\u767c\u300d\u3002\n"
        "\u4f7f\u7528\u7e41\u9ad4\u4e2d\u6587\uff0c\u9069\u5408\u53f0\u7063\u4f7f\u7528\u8005\uff1b"
        "\u53ef\u81ea\u7136\u4f7f\u7528\u5c11\u91cf emoji \u8207 hashtag\u3002\n"
        "\u82e5\u63d0\u4f9b\u65b0\u805e\u7d20\u6750\uff0c\u5fc5\u9808\u6839\u64da\u7d20\u6750\u5beb\uff0c"
        "\u4e0d\u8981\u7de8\u9020\u4e0d\u5b58\u5728\u7684\u653f\u7b56\u3001\u6578\u5b57\u6216\u65b0\u805e\u3002"
    )
    topic_text = topic or "\u4f9d\u4f7f\u7528\u8005\u9700\u6c42"
    # 「改得口語一點，先不要發」: the change is made to the draft that is already there,
    # not to a new post on the same topic.
    current_draft = _clean_social_body(ts.get("draft_body") or "") \
        if publish_intent.revises_a_draft(message) else ""
    prompt = (
        (f"目前的草稿（請依使用者需求修改這一篇，保留沒被要求改的內容）：\n{current_draft}\n\n"
         if current_draft else "")
        + f"\u5e73\u53f0\uff1a{platform_label}\n"
        f"\u4e3b\u984c\uff1a{topic_text}\n"
        + (f"\u8fd1\u671f\u65b0\u805e\u7d20\u6750\uff1a\n{sources_text}\n" if sources_text else "")
        + f"\u4f7f\u7528\u8005\u9700\u6c42\uff1a{message}\n\n"
        + "\u8acb\u7522\u751f\u4e00\u7bc7\u53ef\u76f4\u63a5\u8cbc\u4e0a\u7684\u793e\u7fa4\u8cbc\u6587\u3002"
        + "\u5167\u5bb9\u5fc5\u9808\u7dca\u6263\u4e3b\u984c\uff0c\u4e0d\u8981\u6539\u5beb\u6210\u6cdb\u7528\u751f\u6d3b\u9748\u611f\u6587\u3002\n"
        # \u95dc\u9375:\u4f7f\u7528\u8005\u5e38\u8aaa\u300c\u7528\u9019\u4efd\u91cd\u9ede/\u525b\u525b\u6574\u7406\u7684/\u9019\u7bc7\u65b0\u805e\u300d\u2014\u2014\u6307\u7684\u662f\u4e0a\u9762\u5c0d\u8a71\u88e1\u6211\u300e\u525b\u525b\u63d0\u4f9b\u7684\u5167\u5bb9\u300f\u3002
        # \u5fc5\u9808\u4ee5\u90a3\u6bb5\u5167\u5bb9\u70ba\u7d20\u6750\u4f86\u5beb,\u7d55\u4e0d\u53ef\u6539\u5beb\u6210\u4e0d\u76f8\u95dc\u7684\u4e3b\u984c\u6216\u7de8\u9020\u3002
        + "\u82e5\u4f7f\u7528\u8005\u8aaa\u300c\u7528\u9019\u4efd\u91cd\u9ede / \u525b\u525b\u6574\u7406\u7684 / "
          "\u9019\u7bc7\u65b0\u805e / \u525b\u525b\u90a3\u500b\u300d\uff0c\u6307\u7684\u662f\u4e0a\u9762\u5c0d\u8a71\u4e2d"
          "\u6211\u525b\u525b\u63d0\u4f9b\u7684\u5167\u5bb9\uff1b\u8acb\u4ee5\u90a3\u6bb5\u5167\u5bb9\u70ba\u7d20\u6750\u4f86\u5beb\uff0c"
          "\u7d55\u4e0d\u53ef\u5beb\u6210\u4e0d\u76f8\u95dc\u7684\u4e3b\u984c\u6216\u7de8\u9020\u3002"
    )
    try:
        # \u50b3\u5165\u771f\u5be6\u5c0d\u8a71 history\u2014\u2014\u4f7f\u7528\u8005\u300c\u7528\u9019\u4efd\u91cd\u9ede\u300d\u6307\u7684\u662f\u4e0a\u4e00\u8f2a\u6211\u6574\u7406\u7684\u5167\u5bb9,\u6c92\u6709 history \u5c31\u53ea\u80fd\u778e\u63b0\u3002
        resp = fast_provider.generate(
            fast_provider.build_initial_messages(system, prompt, history=history or []), [])
        draft = _clean_social_body(resp.text)
    except Exception as e:  # noqa: BLE001
        logger.warning("fast draft preview failed: %s", e)
        return None
    if (_draft_claims_no_research(draft)
            or _draft_misses_research_topic(draft, topic, research.get("items") or [])) \
            and (research.get("items") or []):
        draft = _fallback_research_social_draft(topic or "\u623f\u5730\u7522",
                                                research.get("items") or [])
    draft = _ensure_required_draft_markers(draft, ai_test=force_ai_test)
    if len(draft) < 20:
        return None

    if trace is not None:
        trace["fast_draft_preview_entered"] = True
        trace["fast_draft_model"] = getattr(fast_provider, "model", "")
    ts["draft_body"] = draft
    ts["draft_topic"] = topic
    if research:
        ts["research_sources"] = research.get("items") or []
    artifacts = []
    generated_image = None
    if image_requested:
        try:
            generated_image = image_assets.create_social_image(
                conversation_id,
                topic=topic or "\u793e\u7fa4\u8cbc\u6587",
                label="AI測試中" if force_ai_test else "配圖",
                sources=research.get("items") or [],
            )
            artifacts.append(generated_image["artifact_id"])
            ts["draft_image_artifact_id"] = generated_image["artifact_id"]
            ts["draft_image_prompt"] = generated_image.get("prompt", "")
        except Exception as e:  # noqa: BLE001
            logger.warning("draft image artifact failed: %s", e)
    ts["target_platform"] = platform
    ts["pending_state"] = commit_flow.DRAFT_PREVIEW
    if u.get("publish_after_approval"):
        ts["publish_after_approval"] = True
        ts["pending_after_approval_action"] = (
            (u.get("target_resolution") or {}).get("pending_after_approval_action")
            or "fill_then_confirm_commit")
    return {
        "status": progress.DONE,
        "friendly_message": "\u8349\u7a3f\u5df2\u7d93\u6574\u7406\u597d\u4e86\uff0c\u5167\u5bb9\u5728\u4e0b\u65b9\uff0c\u5c1a\u672a\u767c\u5e03\u3002",
        "content_block": {
            "type": "social_post",
            "title": f"{platform_label} \u8cbc\u6587\u8349\u7a3f" + (f"\uff1a{topic}" if topic else ""),
            "body": draft,
            "editable": True,
        },
        "steps": [],
        "confirmation": None,
        "context_update": {"artifacts": artifacts},
        **({"research_sources": research.get("items") or [],
            "research_query": research.get("query", ""),
            "research_reason": research.get("reason", "")} if research else {}),
        **({"generated_image": generated_image} if generated_image else {}),
        "metrics": {"llm_rounds": 1, "tool_calls": 0},
        "meta": {"reason": "fast_draft_preview",
                 "provider": getattr(fast_provider, "name", ""),
                 "model": getattr(fast_provider, "model", ""),
                 "tool_loop": False,
                 "research_used": bool(research)},
    }


def _draft_claims_no_research(text: str) -> bool:
    bad = (
        "\u7121\u6cd5\u5373\u6642\u641c\u5c0b",
        "\u6c92\u6709\u7db2\u8def",
        "\u7121\u6cd5\u4e0a\u7db2",
        "\u7121\u6cd5\u641c\u5c0b",
        "\u8acb\u63d0\u4f9b\u65b0\u805e",
        "\u5177\u9ad4\u7d20\u6750",
        "\u76ee\u6a19\u53d7\u773e",
        "CTA",
    )
    return any(x in (text or "") for x in bad)


def _requires_ai_test_label(text: str) -> bool:
    low = (text or "").lower().replace(" ", "")
    return "ai測試中" in low or "ai测试中" in low


def _ensure_required_draft_markers(text: str, *, ai_test: bool) -> str:
    draft = _clean_social_body(text)
    if ai_test and "AI測試中" not in draft and "AI 测试中" not in draft:
        draft = "【AI測試中】\n\n" + draft
    return draft


# conversation_id -> (skill_id, display_name, asked_at). Strictly two-turn: anything
# that is not an immediate yes/no clears it. Without that, a pending deletion
# survived unrelated turns and a later 「好」 — meant for something else entirely —
# removed the skill. It is in-memory on purpose: a deletion nobody confirmed in
# this session must not survive a restart and fire later.
_PENDING_SKILL_DELETE: dict[str, tuple[str, str, float]] = {}
_SKILL_DELETE_TTL_S = 300.0


def _skill_env(reply: str, reason: str, *, status=None, confirmation=None) -> dict:
    return {"status": status or progress.DONE, "friendly_message": reply, "steps": [],
            "confirmation": confirmation, "context_update": {},
            "meta": {"reason": reason, "tool_loop": False}}


def _answer_pending_skill_delete(message: str, conversation_id: str,
                                 source: str = "local") -> dict | None:
    """The answer to 「要刪掉「X」這個技能嗎？」, taken before anything else reads the turn.

    It used to be read only once the turn reached the skill inventory, AFTER the
    interrupt channel: 「不用了」 was answered 「我正在停止目前的操作」, the pending
    deletion survived, and a later 「好」 - meant for something else - deleted the
    skill. Now the question gets its answer first: a yes deletes, a no keeps it, a
    reply about the question itself asks again, and anything else drops it.
    """
    from app.skills import store

    pending = _PENDING_SKILL_DELETE.get(conversation_id)
    if not pending:
        return None
    skill_id, display_name, asked_at = pending
    expired = (time.time() - asked_at) > _SKILL_DELETE_TTL_S
    # Whatever this turn is, the question is over: answered, refused, expired,
    # or replaced by a different subject. A pending deletion never carries on.
    _PENDING_SKILL_DELETE.pop(conversation_id, None)
    if expired:
        return None
    if _is_confirm(message) and source == "remote":
        # Deleting is not undone; the phone relay promises such actions wait for
        # the owner at the computer.
        _PENDING_SKILL_DELETE[conversation_id] = pending
        reply = (f"刪除技能要在電腦前確認，手機遠端不能代為刪除。「{display_name}」先留著，"
                 "回到電腦再回「好」就行。")
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", reply)
        return _with_conv(
            _skill_env(reply, "remote_irreversible_action_blocked",
                       status=progress.WAITING_CONFIRMATION,
                       confirmation={"pending": True, "requires_local": True}),
            conversation_id)
    if _is_confirm(message):
        try:
            res = store.delete_skill(skill_id, owner_confirmed=True)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "reason": f"{type(exc).__name__}"}
        if res.get("ok"):
            reply = f"好，「{display_name}」這個技能我已經忘掉了。"
        elif res.get("reason") == "bundled_skill_cannot_be_deleted":
            reply = f"「{display_name}」是內建技能，不能刪除，但可以在設定裡停用它。"
        else:
            reply = f"我沒能刪掉「{display_name}」，它還在。"
        env = _skill_env(reply, "skill_deleted" if res.get("ok") else "skill_delete_failed")
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", reply)
        return _with_conv(env, conversation_id)
    if _is_cancel(message):
        reply = f"好，「{display_name}」留著，沒有刪。"
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", reply)
        return _with_conv(_skill_env(reply, "skill_delete_cancelled"), conversation_id)
    if confirmation_resolver.touches_the_decision(message) or _is_question(message):
        # 「可以不要刪嗎」 is about the question and answers neither way: ask again,
        # nothing deleted.
        _PENDING_SKILL_DELETE[conversation_id] = pending
        reply = (f"「{display_name}」還沒刪。要刪掉就回「好」，要留著就回「不用」。")
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", reply)
        return _with_conv(
            _skill_env(reply, "skill_delete_confirm", status=progress.WAITING_CONFIRMATION,
                       confirmation={"summary": f"刪除技能：{display_name}", "risk": "medium"}),
            conversation_id)
    # Neither answer: drop the question silently and let this turn be itself.
    return None


def _resolve_skill_inventory(message: str, conversation_id: str) -> dict | None:
    """List learned skills, or delete one by name after a single confirmation."""
    from app.agent import skill_inventory_intent as inv
    from app.skills import store

    answered = _answer_pending_skill_delete(message, conversation_id)
    if answered is not None:
        return answered

    if inv.is_list_request(message):
        try:
            skills = store.list_skills()
        except Exception:  # noqa: BLE001
            return None
        reply = inv.describe_inventory(skills)
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", reply)
        return _with_conv(_skill_env(reply, "skill_inventory_listed"), conversation_id,
                          understanding={"intent": "skill_inventory", "goal": message})

    target = inv.deletion_target(message)
    if target:
        try:
            skills = store.list_skills()
        except Exception:  # noqa: BLE001
            return None
        found = inv.find_by_name(skills, target)
        if not found:
            reply = (f"我沒有叫「{target}」的技能。"
                     "你可以先問我「學會了哪些技能」，看看實際的名稱。")
            _save_message(conversation_id, "user", message)
            _save_message(conversation_id, "assistant", reply)
            return _with_conv(_skill_env(reply, "skill_not_found"), conversation_id)
        skill_id = str(found.get("id") or "")
        # Remember the DISPLAY name for the reply: a Chinese skill name generates an
        # id like `skill_8e3e93d2`, and confirming 「屋況速記」 then being told
        # 「skill_8e3e93d2 已刪除」 shows the user an internal identifier.
        name = str(found.get("name") or skill_id)
        _PENDING_SKILL_DELETE[conversation_id] = (skill_id, name, time.time())
        reply = f"要刪掉「{name}」這個技能嗎？刪掉之後我就不會再用它了。"
        env = _skill_env(reply, "skill_delete_confirm",
                         status=progress.WAITING_CONFIRMATION,
                         confirmation={"summary": f"刪除技能：{name}", "risk": "medium"})
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", reply)
        return _with_conv(env, conversation_id)
    return None


def _run_calculate_skill(conversation_id: str, message: str) -> dict | None:
    """Execute the general `calculate` skill (local aggregate statistics).

    Execution lives in the skill module (self-contained, deterministic, no router
    context needed); this is the thin call site the router gates on the skill's
    tier-2 precondition. Returns a finished-content envelope or None to fall back."""
    from app.agent.skills import calculate

    return calculate.run(message, conversation_id)


def _run_read_document_skill(conversation_id: str, message: str) -> dict | None:
    """Execute the general `read_document` skill (read a named file via the qualified
    file_read_document tool). Thin call site gated on the skill's tier-2 precondition."""
    from app.agent.skills import read_document

    return read_document.run(message, conversation_id)


def _run_make_table_skill(conversation_id: str, message: str) -> dict | None:
    """Execute the general `make_table` skill (pasted rows -> CSV/Excel artifact via
    the qualified make_table tool). Thin call site gated on the tier-2 precondition."""
    from app.agent.skills import make_table

    return make_table.run(message, conversation_id)


def _run_file_browse_skill(conversation_id: str, message: str) -> dict | None:
    """Execute the deterministic `file_browse` skill (phase 1: list/search a folder,
    complete + blacklist-filtered, then stop). Gated on the tier-2 precondition."""
    from app.agent.skills import file_browse

    return file_browse.run(message, conversation_id)


def _run_youtube_play_skill(conversation_id: str, message: str) -> dict | None:
    """Execute the deterministic `youtube_play` skill: 「播 X」plays the first/best
    YouTube result by URL (or lists a few for a vague query) — no visual clicking."""
    from app.agent.skills import youtube_play

    return youtube_play.run(message, conversation_id)


def _resolve_youtube_pick(conversation_id: str, message: str) -> dict | None:
    """Phase 2 of youtube_play: state-gated. ONLY when a youtube candidate list is
    pending and the message names one (播第N個 / 第N支 / N) -> play it. None otherwise."""
    from app.agent.skills import youtube_play

    return youtube_play.run_pick(conversation_id, message)


def _run_read_webpage_skill(conversation_id: str, message: str) -> dict | None:
    """Read a public URL's text in the background (HTTP, no visual/login) and summarise.
    Gated on the tier-2 precondition (a user-given http(s) URL + a read cue)."""
    from app.agent.skills import read_webpage

    return read_webpage.run(message, conversation_id)


def _resolve_window_mode_command(message: str) -> dict | None:
    """One-sentence browser window-mode switch (用前台 / 切背景): set the mode and
    acknowledge. None if the message is not a switch. The mode only controls whether the
    browser seizes the foreground — state-changing actions still go through the safety
    gate regardless of mode."""
    from app.browser import window_mode
    from app.browser import runtime_router as _rr

    mode = window_mode.detect_command(message)
    if mode is None:
        return None
    window_mode.set_mode(mode)
    # 對齊使用者心智：前端/前台 = 用你的正常瀏覽器（existing_uia）；後端/背景 = 用獨立背景瀏覽器
    # （isolated）。之前只切前景/背景（兩者都是 bundled），所以「用前端」沒真的換成正常瀏覽器——這裡
    # 持久化 runtime 設定，讓之後的瀏覽器任務真的走對的瀏覽器。
    runtime = _rr.EXISTING_UIA if mode == window_mode.FOREGROUND else _rr.ISOLATED
    runtime_set_ok = True
    try:
        _rr.set_persisted_mode(runtime, explicit=True)
    except Exception as exc:  # noqa: BLE001 — don't crash, but don't fake the switch either
        runtime_set_ok = False
        logger.warning("window-mode runtime persist failed (mode=%s): %s", mode, exc)
    applied = window_mode.apply_now(mode)   # 1b: front an already-open browser at once
    # 「用前端幫我播放YouTube」= switch + a real task. Set the mode but DON'T swallow the task —
    # return None so the loop runs it (in the now-current mode). Bare switch → ack below.
    if window_mode.has_task_after_switch(message):
        return None
    # Honest about the persist: if the runtime setting didn't save, say so — don't claim a
    # clean switch (使用者下次用瀏覽器可能還是舊的).
    ack = window_mode.ack_message(mode)
    if not runtime_set_ok:
        ack = ("我切了視窗模式，但『正常/背景瀏覽器』的設定這次沒存成功，下次用瀏覽器可能還是舊的——"
               "你可以再說一次，或到設定裡改。")
    return {"status": progress.DONE, "friendly_message": ack,
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "browser_window_mode", "mode": mode,
                     "applied_now": applied, "runtime_set": runtime_set_ok, "tool_loop": False}}


def _resolve_browse_selection(conversation_id: str, message: str) -> dict | None:
    """Phase 2 of file_browse: state-gated. ONLY when a browse list is pending and the
    message names one of the listed items (第N個 / 檔名) -> open that one (read a file
    or descend into a folder). Returns None otherwise, so nothing else is affected."""
    from app.agent.skills import file_browse

    ts = database.get_task_state(conversation_id) or {}
    candidates = ts.get("browse_candidates")
    if not candidates:
        return None
    cand = file_browse.resolve_selection(message, candidates)
    if cand is None or file_browse.acts_on_it(message):
        return None
    if file_browse.asks_about(message):
        return file_browse.describe_selection(cand, candidates.index(cand) + 1)
    return file_browse.open_selection(cand, conversation_id, message)


def _resolve_image_asset_request(conversation_id: str, message: str) -> dict | None:
    """Generate an image artifact for direct image requests.

    Social post requests with image cues are handled by the draft-preview path so
    the user gets both the text draft and the visual together.
    """
    if not image_assets.wants_image(message):
        return None
    if _looks_like_social_post_request(message):
        return None
    ts = database.get_task_state(conversation_id) or {}
    bound_to_draft = bool(ts.get("draft_body"))
    if not bound_to_draft and image_assets.wants_a_designed_picture(message):
        return None      # the model designs it with create_image (words set in a real font)
    if (image_assets.asks_about_an_image(message)
            and not bound_to_draft and not ts.get("draft_topic")):
        # 「有動作嗎? 圖片呢?」 with nothing pending is asking where a promised picture
        # went, and it produced 呢.png. With a draft waiting, the same words ARE a
        # request for that draft's illustration, which is why the state is read first.
        return None
    concrete = _extract_social_topic(message) or _extract_image_topic(message)
    # 沒說要做什麼圖(沒主題)、又不是接在草稿後面配圖 → 先問清楚,別自作主張生一張通用圖。
    if not concrete and not bound_to_draft and not ts.get("draft_topic"):
        ask = "好啊，你想做什麼樣的圖？告訴我內容或風格，例如「一隻在海邊的貓，插畫風」。"
        # Saved by the caller with every reply of this route (it was saved twice, 2026-11-20).
        return _with_conv({"status": progress.NEEDS_USER_ATTENTION, "friendly_message": ask,
                           "steps": [], "confirmation": None, "context_update": {},
                           "meta": {"reason": "image_topic_needed", "tool_loop": False}},
                          conversation_id)
    topic = concrete or ts.get("draft_topic") or "社群配圖"
    label = "AI測試中" if _requires_ai_test_label(message) else "配圖"
    generated = image_assets.create_social_image(
        conversation_id,
        topic=topic,
        label=label,
        sources=ts.get("research_sources") or [],
    )
    if bound_to_draft:
        ts["draft_image_artifact_id"] = generated["artifact_id"]
        ts["draft_image_prompt"] = generated.get("prompt", "")
        ts["pending_state"] = ts.get("pending_state") or commit_flow.DRAFT_PREVIEW
        _save_task_state(conversation_id, ts)
    shown = concrete or ts.get("draft_topic") or ""
    return {
        "status": progress.DONE,
        # 只講人話 + 圖用預覽/下載呈現;內部提示詞(generated.prompt)不外露(那是給「查看執行過程」的)。
        "friendly_message": (
            "配圖已產生，也已綁定到目前草稿；你下次說發布時，我會把文字和這張圖一起處理。"
            if bound_to_draft else
            (f"「{shown}」的圖做好了，下方可以預覽跟下載。" if shown
             else "圖做好了，下方可以預覽跟下載。")
        ),
        "steps": [],
        "confirmation": None,
        "context_update": {"artifacts": [generated["artifact_id"]]},
        "generated_image": generated,
        "metrics": {"llm_rounds": 0, "tool_calls": 0},
        "meta": {"reason": "local_image_generation", "tool_loop": False,
                 "image_prompt": generated.get("prompt", "")},   # 提示詞留在 meta,面板不顯示
    }


import re as _re


def _run_style_learning_cancellable(message: str, conversation_id: str, ts: dict):
    """Run the deterministic style route as a first-class cancellable task.

    This route bypasses the provider loop, so the loop cannot register its token
    for us. Without this scope, the interrupt API reports that it handled 停/取消
    while the browser reader has no running task to observe.
    """
    cid = conversation_id or ""
    with cancellation.task_scope(cid):
        return _resolve_style_learning(message, cid, ts)


def _looks_like_social_post_request(text: str) -> bool:
    platform = _detect_social_platform_safe(text)
    return bool(platform and "發" in (text or "") and any(
        w in text for w in ("文", "文章", "貼", "貼文", "內容", "稿")))


_TOPIC_STOP = "[^，,。；;！!" + chr(10) + "]"
_TOPIC_STOP_Q = "[^，,。；;！!?？" + chr(10) + "]"
_TOPIC_PATTERNS = (
    "(?:畫|生成|產生|做|設計|配)[ ]*(?:一張|1張)?[ ]*(" + _TOPIC_STOP + "{2,30})(?:圖片|配圖|圖)",
    # 「生一張…圖」 is how most people say it, and 生 alone was not a creation verb
    # here - so 「幫我生一張楊梅房市的配圖」 was answered 「你想做什麼樣的圖？」
    # about a subject the sentence had already named. The measure word is required
    # so 醫生 and 學生 cannot be read as a verb.
    "生[ ]*(?:一張|1張|一幅|一個)[ ]*(" + _TOPIC_STOP + "{2,30})(?:圖片|配圖|圖)",
    "(?:圖片|配圖)[ ]*(?:主題|內容)[ ]*[:：]?[ ]*(" + _TOPIC_STOP + "{2,30})",
    # A creation verb with the subject after it and no trailing 圖:
    # 「幫我畫一隻在海邊的貓」, 「生成房市海報」.
    "(?:畫|生成|產生|設計|製作)[ ]*(?:一張|1張|一隻|一個)?[ ]*(" + _TOPIC_STOP_Q + "{2,30})$",
)


_MEASURE_ONLY = {"一張", "1張", "一個", "一幅", "一隻", "一份", "一張圖"}


def _is_real_topic(topic: str) -> bool:
    """Particles and punctuation are not a subject. 「呢?」 became 呢.png.

    Neither is a measure word: 「幫我配一張圖」 yielded the subject 「一張」 and drew
    a picture of it - the same shape as 呢.png, one step further along.
    """
    if str(topic or "").strip() in _MEASURE_ONLY:
        return False
    import re

    core = re.sub(r"[\s\W_]", "", topic or "")
    core = "".join(ch for ch in core if ch not in "呢嗎吧啊喔哦了的")
    # 「幫我製作圖片」 captures 圖片, which is the object word, not what to draw.
    if core in ("圖", "圖片", "配圖", "圖像", "image", "picture"):
        return False
    return len(core) >= 2


def _extract_image_topic(text: str) -> str:
    """What the user said to draw. Empty when they did not say - never a fragment.

    「圖片呢?」 yielded the subject 「呢?」: the pattern took whatever followed
    the word and two characters was enough. Meanwhile 「幫我畫一隻在海邊的貓」
    yielded nothing, because every pattern wanted the subject to be FOLLOWED by
    圖 - so the real request had to be asked about twice, and the non-request
    produced a file."""
    import re

    for pattern in _TOPIC_PATTERNS:
        m = re.search(pattern, (text or "").strip())
        if not m:
            continue
        topic = m.group(1).strip()
        topic = re.sub(r"^(幫我|你幫我|請|可以)", "", topic).strip()
        # Until stable: a greedy capture leaves the first half of the noun behind,
        # so 「楊梅房市的配圖」 arrived as the subject 「楊梅房市的配」 - and one pass in a
        # fixed order can only take one of 的 and 配 off.
        for _ in range(3):
            trimmed = re.sub(r"(幫我|你幫我|可以|如果|請|的|配|張)$",
                             "", topic).strip()
            if trimmed == topic:
                break
            topic = trimmed
        if _is_real_topic(topic):
            return topic
    return ""


def _draft_misses_research_topic(text: str, topic: str, items: list[dict]) -> bool:
    if not items:
        return False
    t = text or ""
    topic = (topic or "").strip()
    if topic and topic in t:
        return False
    topic_hints = []
    if "\u623f" in topic:
        topic_hints.extend(["\u623f\u5730\u7522", "\u623f\u5e02", "\u623f\u50f9", "\u8cb7\u623f", "\u4ea4\u6613", "\u5e02\u5834"])
    if topic_hints and any(h in t for h in topic_hints):
        return False
    first_title = str((items[0] or {}).get("title") or "")
    for token in ("\u623f\u5e02", "\u623f\u5730\u7522", "\u623f\u50f9", "\u4ea4\u6613", "\u5eab\u5b58", "\u592e\u884c"):
        if token in first_title and token in t:
            return False
    return bool(topic or first_title)


def _fallback_research_social_draft(topic: str, items: list[dict]) -> str:
    """Build a conservative social draft from fetched headlines if the model refuses research."""
    titles = [str(i.get("title") or "").strip() for i in items if i.get("title")]
    lead = titles[0] if titles else ""
    points = []
    for title in titles[:3]:
        cleaned = title.split(" - ")[0].strip()
        if cleaned and cleaned not in points:
            points.append(cleaned)
    body = [
        f"\u6700\u8fd1\u770b\u5230\u5e7e\u5247\u95dc\u65bc{topic}\u7684\u8a0e\u8ad6\uff0c\u5f88\u503c\u5f97\u95dc\u6ce8\u3002",
    ]
    if lead:
        body.append(f"\n\u5176\u4e2d\u4e00\u500b\u91cd\u9ede\u662f\uff1a{lead.split(' - ')[0].strip()}")
    if points:
        body.append("\n\u9019\u5e7e\u500b\u4fe1\u865f\u653e\u5728\u4e00\u8d77\u770b\uff1a")
        body.extend(f"\u2022 {p}" for p in points)
    body.append(
        "\n\u5c0d\u65bc\u6b63\u5728\u770b\u623f\u3001\u8cb7\u623f\u6216\u95dc\u5fc3\u5e02\u5834\u7684\u4eba\u4f86\u8aaa\uff0c"
        "\u73fe\u5728\u6bd4\u8d77\u8ffd\u9ad8\uff0c\u66f4\u91cd\u8981\u7684\u662f\u56de\u5230\u81ea\u5df1\u7684\u9810\u7b97\u3001"
        "\u73fe\u91d1\u6d41\u548c\u9577\u671f\u9700\u6c42\u4f86\u5224\u65b7\u3002"
    )
    body.append("\n\u4f60\u89ba\u5f97\u4e0b\u534a\u5e74\u623f\u5e02\u6703\u8f49\u51b7\uff0c\u9084\u662f\u53ea\u662f\u77ed\u671f\u4fee\u6b63\uff1f")
    body.append("\n#\u623f\u5730\u7522 #\u623f\u5e02 #\u8cb7\u623f #\u53f0\u7063\u623f\u5e02")
    return "\n".join(body)


def _fast_text_provider(provider):
    name = getattr(provider, "name", "") or ""
    try:
        from app.agent.providers.select import build_provider_for

        model = model_router.select_model(name, model_router.FAST)
        if not model:
            return None
        p, _reason = build_provider_for(name)   # all providers incl. gemini (not a hardcoded chain)
        if p is not None:
            p.model = model
        return p
    except Exception as e:  # noqa: BLE001
        logger.warning("fast provider unavailable: %s", e)
    return None


_SOCIAL_PLATFORMS = frozenset({"facebook", "threads", "instagram", "line", "twitter"})


def _detect_social_platform_safe(text: str) -> str:
    """The social platform a sentence names - read by publish_intent, the one reader.
    A second one here matched plain substrings: 「乾脆寫一篇貼文」 was Threads, 「config」
    Instagram, 「online 課程」 LINE, and 「在粉專發一篇」 nothing (survey, 2026-11-11)."""
    try:
        found = publish_intent.detect_platform(text or "")
    except Exception:  # noqa: BLE001
        found = ""
    if found in _SOCIAL_PLATFORMS:
        return found
    return "twitter" if "x.com" in (text or "").lower() else ""


def _extract_social_topic(text: str) -> str:
    t = (text or "").strip()
    import re
    def _clean_topic(raw: str) -> str:
        topic = (raw or "").strip()
        topic = re.split(
            r"\s*(\u4f60\u53ef\u4ee5|\u4f60\u53bb|\u53ef\u4ee5|\u8acb|\u5e6b\u6211|\u7d66\u6211|\u6211\u8aaa|\u518d|\u5148|\u767c\u5e03|\u767c\u4f48|\u767c\u6587|\u641c\u5c0b|\u641c\u5c0b|\u67e5|\u627e|\u7814\u7a76|\u6574\u7406)\s*",
            topic,
        )[0].strip()
        topic = re.sub(r"(\u7684)?(\u6587\u7ae0|\u8cbc\u6587|\u6587\u6848)$", "", topic).strip()
        topic = re.sub(r"[\s\u7684]+$", "", topic).strip()
        return topic
    patterns = [
        r"\u6587\u7ae0\u5167\u5bb9\u662f\u95dc\u65bc\s*([^\uff0c,\u3002\uff1b;\uff01!\n]+)",
        r"\u95dc\u65bc\s*([^\uff0c,\u3002\uff1b;\uff01!\n]+)",
        r"\u4e3b\u984c\s*[\uff1a:]\s*([^\uff0c,\u3002\uff1b;\uff01!\n]+)",
        r"\u984c\u76ee\s*[\uff1a:]\s*([^\uff0c,\u3002\uff1b;\uff01!\n]+)",
    ]
    for p in patterns:
        m = re.search(p, t)
        if m:
            topic = _clean_topic(m.group(1))
            if topic:
                return topic
    for kw in ("\u623f\u5730\u7522", "\u7236\u89aa\u7bc0", "\u6bcd\u89aa\u7bc0", "\u7aef\u5348\u7bc0", "\u4e2d\u79cb\u7bc0", "\u60c5\u4eba\u7bc0", "\u8056\u8a95\u7bc0", "\u65b0\u5e74", "\u904e\u5e74"):
        if kw in t:
            return kw
    return ""


def _social_draft_understanding(message: str, ts: dict | None = None) -> dict | None:
    """Unicode-safe social/research draft intent guard."""
    text = message or ""
    low = text.lower()
    platform = _detect_social_platform_safe(text) or ((ts or {}).get("target_platform") or "")
    wants_post = any(w in low or w in text for w in (
        "\u767c\u6587", "\u8cbc\u6587", "po\u6587", "post", "\u767c\u5e03", "\u767c\u4f48",
        "\u767c\u5728", "\u767c\u5230", "\u767c\u4e0a", "\u8cbc\u5728", "\u8cbc\u5230",
        "po\u5728", "po\u5230"))
    wants_post = wants_post or bool(platform and "\u767c" in text and any(
        w in text for w in ("\u6587", "\u6587\u7ae0", "\u8cbc", "\u5167\u5bb9", "\u7a3f")))
    wants_draft = any(w in text for w in (
        "\u8349\u7a3f", "\u6253\u7a3f", "\u64ec\u7a3f", "\u7a3f", "\u5beb\u4e00\u7bc7",
        "\u5beb\u7bc7", "\u6587\u6848", "\u6587\u7ae0", "\u5167\u5bb9", "\u53c3\u8003"))
    review_first = any(w in text for w in (
        "\u5148", "\u7d66\u6211\u770b", "\u6211\u8aaaOK", "\u6211\u8aaa ok", "OK\u518d", "OK\u5728", "\u78ba\u8a8d\u5f8c", "\u770b\u904e"))
    needs_news = any(w in text for w in (
        "\u641c\u5c0b", "\u641c", "\u6700\u65b0", "\u6700\u8fd1", "\u8fd1\u671f", "\u65b0\u805e",
        "\u8cc7\u8a0a", "\u67e5\u8cc7\u6599", "\u627e\u8cc7\u6599", "\u7814\u7a76", "\u6574\u7406\u8cc7\u6599"))
    needs_image = image_assets.wants_image(text)
    correction_topic = bool(_extract_social_topic(text)) and any(w in text for w in (
        "\u6c92\u770b\u5230", "\u4e0d\u662f", "\u7684\u963f", "\u7684\u554a", "\u91cd\u5beb", "\u91cd\u65b0"))
    # 「先不要發布」 starts with 先 too: it was read as 「給我看，OK 再發」 and queued a
    # publish for the next 「好」. A hold queues nothing; 「放進發文框就好」 under a hold is a
    # fill the owner presses (publish_intent), not a draft preview.
    said_hold = publish_intent.forbids_publishing(text)
    if said_hold and publish_intent.classify(text).get("level") == publish_intent.FILL_EDITOR:
        return None
    held = said_hold or bool((ts or {}).get("publish_hold"))
    if (wants_post and (wants_draft or needs_news or needs_image)
            and (review_first or needs_image)) or correction_topic:
        topic = _extract_social_topic(text) or ((ts or {}).get("draft_topic") or "")
        queue_publish = bool(platform) and not held
        return {
            "intent": "social_post_draft",
            "goal": text,
            "content_task_level": publish_intent.PREVIEW,
            "requested_actions": (["research", "compose", "show_preview"]
                                  if needs_news else ["compose", "show_preview"]),
            "publish_after_approval": queue_publish,
            "publish_hold": held,
            "target_platform": platform,
            "draft_topic": topic,
            "requires_news_research": bool(needs_news),
            "requires_image_generation": bool(needs_image),
            "target_resolution": {
                "target_type": "web_app" if platform else "pure_chat",
                "platform": platform,
                "task_type": "social_post",
                "target_site": platform,
                "target_url": target_resolver.url_for(platform) if platform else "",
                "open_target_first": False,
                "action_stage": "draft_preview_only",
                "pending_after_approval_action": "fill_then_confirm_commit" if queue_publish else "",
            },
        }
    return None


def _resolve_show_current_draft(conversation_id: str, message: str) -> dict | None:
    text = (message or "").strip()
    wants_show = any(
        w in text
        for w in (
            "\u7d66\u6211\u770b\u8349\u7a3f",
            "\u770b\u8349\u7a3f",
            "\u6211\u770b\u6587\u7ae0",
            "\u8349\u7a3f\u5728\u54ea",
            "\u6c92\u770b\u5230\u8349\u7a3f",
        )
    )
    if not wants_show:
        return None
    ts = database.get_task_state(conversation_id) or {}
    draft = _clean_social_body(ts.get("draft_body") or "")
    if len(draft) < 10:
        return None
    platform = ts.get("target_platform") or "social"
    label = _PLATFORM_LABEL.get(platform, platform or "\u793e\u7fa4")
    topic = ts.get("draft_topic") or ""
    return {
        "status": progress.DONE,
        "friendly_message": "\u8349\u7a3f\u5728\u4e0b\u65b9\uff0c\u5c1a\u672a\u767c\u5e03\u3002",
        "content_block": {
            "type": "social_post",
            "title": f"{label} \u8cbc\u6587\u8349\u7a3f" + (f"\uff1a{topic}" if topic else ""),
            "body": draft,
            "editable": True,
        },
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "show_current_draft"},
    }


def _extract_inline_editor_content(message: str) -> str:
    text = (message or "").strip()
    for sep in ("\uff1a", ":"):
        if sep in text:
            tail = text.split(sep, 1)[1].strip()
            if tail:
                return tail
    markers = ("\u5167\u5bb9\u662f", "\u6587\u5b57\u662f",
               "\u8349\u7a3f\u662f", "\u6587\u7ae0\u662f")
    for marker in markers:
        if marker in text:
            tail = text.split(marker, 1)[1].strip(" \uff1a:\n\t")
            if tail:
                return tail
    return ""


def _clean_social_body(text: str) -> str:
    try:
        from app.agent import social_content
        cleaned = social_content.clean_social_post_body(text)
        return cleaned or (text or "").strip()
    except Exception:  # noqa: BLE001
        return (text or "").strip()


def _message_allows_current_publish(message: str) -> bool:
    """A final publish command after verified editor fill authorizes this one commit."""
    t = (message or "").strip().lower()
    if not t:
        return False
    # 「不要發布」 holds 發布: it was read as the go-ahead and, at 「確定要發布嗎？」, pressed.
    if publish_intent.forbids_publishing(message):
        return False
    # 「發布了嗎？」 asks; it authorizes nothing. Only how the message ENDS: a post quoted in a
    # go-ahead (「幫我發布：你知道嗎？…」) may hold a question of its own.
    if re.search(r"(?:嗎|呢|沒有?|了沒)\s*[？?。!！~～\s]*$|[？?]\s*$", t):
        return False
    words = (
        "\u767c\u4f48", "\u767c\u5e03", "\u767c\u5427", "\u767c\u51fa\u53bb",
        "\u9001\u51fa", "\u78ba\u5b9a\u767c\u4f48", "\u5e6b\u6211\u767c",
        "\u767c\u6587", "\u5148\u767c\u6587", "\u5e6b\u6211\u767c\u6587",
        "\u767c\u5230", "\u767c\u5728", "\u767c\u4e0a", "\u8cbc\u5230", "\u8cbc\u5728",
        "publish", "post it", "send it",
    )
    return any(w in t or w.lower() in t for w in words)


def _remote_outward_refusal(what: str = "發布或送出") -> str:
    return (f"這一步會{what}到外部，送出去就收不回來；為了安全，手機遠端不能代為執行。"
            "內容我先保留著，沒有送出。等你回到電腦前，再說一次就好。")


def _resolve_contextual_approval(conversation_id: str, message: str, *,
                                 source: str = "local"):
    """Resolve a short approval/cancel reply against a stored draft.

    Older task states may store pending content outside the newer commit-flow state
    machine. Keep this bridge small and deterministic: cancel cancels, content-only
    approval acknowledges, publish approval falls through to the generic commit flow
    whenever a platform and draft are known.
    """
    prior_ts = database.get_task_state(conversation_id)
    if not prior_ts:
        return None
    if prior_ts.get("pending_state") in {
            commit_flow.DRAFT_PREVIEW, commit_flow.DRAFT_APPROVED,
            commit_flow.EDITOR_FILLED, commit_flow.COMMIT_CONFIRMATION_REQUIRED,
            commit_flow.COMMIT_AUTHORIZED}:
        return None
    if prior_ts.get("pending_after_approval_action"):
        return None
    decision = confirmation_resolver.resolve(message, prior_ts)
    if not decision["resolved"]:
        return None
    kind = decision["kind"]
    if kind == confirmation_resolver.REVOKE:
        ts = task_state.clear_pending(prior_ts, stage="cancelled")
        ts["publish_after_approval"] = False
        cancellation.revoke_publish(conversation_id)
        _save_task_state(conversation_id, ts)
        return ("reply", "已停止，草稿保留，沒有發布。", progress.CANCELLED)
    if kind == confirmation_resolver.CONTENT_CONFIRMED_ONLY:
        ts = task_state.clear_pending(prior_ts, stage="content_confirmed")
        _save_task_state(conversation_id, ts)
        return ("reply", "草稿已確認，不會發布；需要發文請再明確說發布。", progress.DONE)
    if kind == confirmation_resolver.AUTHORIZE_PUBLISH and source == "remote":
        # The queued publish stays queued; only the owner at the computer releases it.
        return ("reply", _remote_outward_refusal("發布"), progress.WAITING_CONFIRMATION)
    if kind == confirmation_resolver.AUTHORIZE_PUBLISH:
        draft_body = decision.get("draft_body") or ""
        pending = decision.get("pending") or {}
        platform = pending.get("target_platform") or prior_ts.get("target_platform") or ""
        from app.safety import external_action_policy

        if (draft_body and platform and prior_ts.get("publish_after_approval")
                and not prior_ts.get(external_action_policy.HOLD_FIELD)):
            return None
        ts = task_state.clear_pending(prior_ts, stage="approved")
        _save_task_state(conversation_id, ts)
        plat_txt = _PLATFORM_LABEL.get(platform, platform or "社群平台")
        rewritten = (
            f"請把以下已確認的草稿發布到{plat_txt}。使用通用電腦操作流程：先確認目前頁面，"
            "再開啟或切到目標平台，找到可發文的編輯器，貼入完整草稿，最後依安全閘完成發布。\n\n"
            "---\n" + draft_body + "\n---"
        )
        return ("publish", rewritten)
    return None


# A draft waiting for 「發吧」 is an offer, and an offer lapses. The commit state had
# no time on it, so 「發吧」 days later published whatever draft was left in the task
# state. Every save stamps WHEN the pending state began; past the window it is
# dropped and the draft needs a fresh go-ahead (the draft itself is kept).
_COMMIT_STATE_TTL_S = 30 * 60


def _stamp_commit_state(state: dict) -> None:
    if not isinstance(state, dict):
        return
    current = state.get("pending_state") or commit_flow.NONE
    if current == commit_flow.NONE:
        state.pop("pending_state_at", None)
        state.pop("pending_state_stamped", None)
        return
    if state.get("pending_state_stamped") != current or not state.get("pending_state_at"):
        state["pending_state_at"] = time.time()
        state["pending_state_stamped"] = current


def _save_task_state(conversation_id: str, state: dict) -> None:
    """The router's one way to persist Task State: stamps the commit window first."""
    _stamp_commit_state(state)
    database.save_task_state(conversation_id, state)


def _expire_stale_commit_state(conversation_id: str, ts: dict) -> bool:
    """Drop a pending commit older than the window. True when it was dropped."""
    current = ts.get("pending_state") or commit_flow.NONE
    if current == commit_flow.NONE:
        return False
    at = ts.get("pending_state_at")
    if not at or ts.get("pending_state_stamped") != current:
        # Written by a path that did not stamp it: its window starts now.
        _save_task_state(conversation_id, ts)
        return False
    try:
        age = time.time() - float(at)
    except (TypeError, ValueError):
        age = _COMMIT_STATE_TTL_S + 1
    if age <= _COMMIT_STATE_TTL_S:
        return False
    ts["pending_state"] = commit_flow.NONE
    ts.pop("pending_after_approval_action", None)
    ts["commit_state_expired"] = True
    _save_task_state(conversation_id, ts)
    return True


def _router_execute_commit(*args, **kwargs):
    # Late-bound so a test that patches router._execute_commit still applies.
    return globals()["_execute_commit"](*args, **kwargs)


def _router_run_fill_with_open(*args, **kwargs):
    return globals()["_run_fill_with_open"](*args, **kwargs)


def _commit_envelope(conversation_id: str, ts: dict, message: str, status: str,
                     reason: str, *, task_context: dict | None = None) -> dict:
    _save_task_state(conversation_id, ts)
    return {"status": status, "friendly_message": message, "steps": [],
            "confirmation": None,
            "context_update": ({"task_context": task_context} if task_context else {}),
            "meta": {"reason": reason, **({"task_context": task_context} if task_context else {})}}


def _resolve_commit_flow(conversation_id: str, message: str, *,
                         source: str = "local") -> dict | None:
    """Generic draft -> fill editor -> commit driver.

    Site-specific selectors do not live here. This function only interprets pending
    state and delegates the actual computer operation to the generic composer and
    commit executor.

    A remote (phone relay) turn may prepare, hold or cancel, but never press the
    final commit: 「發吧」 from the phone published a post before this check existed.
    """
    from app.agent import commit_flow as cf
    from app.agent import external_commit_gate as gate
    from app.browser import site_profiles
    from app.safety import external_action_policy

    ts = database.get_task_state(conversation_id) or {}
    _expire_stale_commit_state(conversation_id, ts)
    remote = source == "remote"

    def _refuse_remote() -> dict:
        return _commit_envelope(conversation_id, ts, _remote_outward_refusal(),
                                progress.WAITING_CONFIRMATION,
                                reason="remote_irreversible_action_blocked")

    def _execute_commit(*args, **kwargs):  # noqa: F811 - the remote gate in front of it
        if remote:
            return _refuse_remote()
        return _router_execute_commit(*args, **kwargs)

    def _run_fill_with_open(*args, **kwargs):  # noqa: F811
        if remote and kwargs.get("auto_commit_after_fill"):
            return _refuse_remote()
        if ts.get(external_action_policy.HOLD_FIELD):
            # The owner said not to publish: a fill stops at the filled composer.
            kwargs["auto_commit_after_fill"] = False
        return _router_run_fill_with_open(*args, **kwargs)

    pending_state = ts.get("pending_state") or cf.NONE
    draft = _clean_social_body(ts.get("draft_body") or "")
    cls = publish_intent.classify(message, has_pending_content=bool(draft))

    # 「改得口語一點，先不要發」 holds the publish AND asks for a change. Answering only
    # the hold (「已取消這次發布」) dropped the change. The publish is withdrawn here and
    # the turn goes on, so the change is made and nothing is sent.
    from app.agent import interrupt_intent as _ii

    def _held(reply: str):
        ts["pending_state"] = cf.NONE
        if _ii._asks_for_work(message):
            ts["pending_after_approval_action"] = None
            _save_task_state(conversation_id, ts)
            return None
        return _commit_envelope(conversation_id, ts, reply, progress.DONE, reason="commit_flow_held")
    platform = cls.get("target_platform") or ts.get("target_platform") or ""
    profile = site_profiles.get_profile(platform=platform)
    is_commit_request = cls.get("level") in (publish_intent.PUBLISH, publish_intent.FILL_EDITOR)

    # The owner's 「先不要發布」 stands until they say, in words, to publish. Approving the
    # draft (「好」 / 「OK」 / 「可以」) is not that: it keeps the draft and sends nothing.
    explicit_publish = _message_allows_current_publish(message)
    if ts.get(external_action_policy.HOLD_FIELD) and explicit_publish:
        ts[external_action_policy.HOLD_FIELD] = False
    held = bool(ts.get(external_action_policy.HOLD_FIELD))
    if held and pending_state != cf.NONE:
        d_held = cf.interpret_reply(pending_state, message)
        if d_held["semantic"] == cf.HELD:
            return _held("好，不發布，草稿我先留著。")
        yes = d_held["semantic"] in (cf.DRAFT_CONFIRMED, cf.CONTENT_CONFIRMED_NEEDS_COMMIT_CONFIRM,
                                     cf.COMMIT_NOW_AUTHORIZED) \
            or (d_held["semantic"] == cf.NOT_RESOLVED and d_held.get("reason") == "unhandled_state")
        if yes or cls.get("level") == publish_intent.PUBLISH:
            if pending_state == cf.DRAFT_PREVIEW:
                ts["pending_state"] = cf.DRAFT_APPROVED
            elif pending_state == cf.COMMIT_CONFIRMATION_REQUIRED:
                ts["pending_state"] = cf.EDITOR_FILLED
            ts["pending_after_approval_action"] = None
            return _commit_envelope(
                conversation_id, ts,
                "收到，草稿確認了。你先前說過先不要發布，所以我沒有發布。"
                "要發出去的時候，直接跟我說「發布」。",
                progress.DONE, reason="publish_hold_kept")
    if held and cls.get("level") == publish_intent.PUBLISH:
        # Nothing waits on this reply here; the turn goes on as an ordinary one, where the
        # hold also stands (_prepare_turn).
        return None

    if pending_state == cf.NONE and draft and platform and not held:
        d0 = cf.interpret_reply(cf.DRAFT_PREVIEW, message)
        if d0["semantic"] == cf.DRAFT_CONFIRMED:
            return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                       reason="recovered_draft_affirmative_fill")

    if pending_state in (cf.DRAFT_PREVIEW, cf.DRAFT_APPROVED) and draft and platform:
        d = cf.interpret_reply(pending_state, message)
        if d["semantic"] == cf.HELD:
            return _held("已取消這次發布，草稿我先留著。")
        if pending_state == cf.DRAFT_PREVIEW and _message_allows_current_publish(message) \
                and len(draft) >= 20:
            return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                       reason="publish_from_pending_draft",
                                       auto_commit_after_fill=True,
                                       commit_message=message)
        if d["semantic"] == cf.DRAFT_CONFIRMED:
            if ts.get("pending_after_approval_action") in (
                    "fill_then_confirm_commit", "fill_then_publish_flow") and len(draft) >= 20:
                return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                           reason="approval_fill_then_publish",
                                           auto_commit_after_fill=True,
                                           commit_message=message)
            if _message_allows_current_publish(message) and len(draft) >= 20:
                return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                           reason="publish_from_pending_draft",
                                           auto_commit_after_fill=True,
                                           commit_message=message)
            ts["pending_state"] = cf.DRAFT_APPROVED
            return _commit_envelope(conversation_id, ts,
                                    "草稿已確認，還沒發布。要發出去時再說「發布」或「發吧」。",
                                    progress.DONE, reason="commit_flow_draft_confirmed")
        if pending_state == cf.DRAFT_APPROVED and d["semantic"] == cf.NOT_RESOLVED \
                and d.get("reason") == "unhandled_state" and len(draft) >= 20 \
                and not _message_allows_current_publish(message):
            return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                       reason="approved_draft_retry_fill")
        if pending_state == cf.DRAFT_APPROVED and _message_allows_current_publish(message):
            return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                       reason="publish_from_pending_draft",
                                       auto_commit_after_fill=True,
                                       commit_message=message)

    if pending_state == cf.COMMIT_CONFIRMATION_REQUIRED:
        # The no first: 「不要發布」 answering 「確定要發布嗎？」 holds the word 發布.
        d = cf.interpret_reply(pending_state, message)
        if d["semantic"] == cf.HELD:
            return _held("已暫停發布，草稿保留，沒有送出。")
        if explicit_publish:
            return _execute_commit(conversation_id, ts, message, draft, profile)
        if d["semantic"] == cf.COMMIT_NOW_AUTHORIZED:
            return _execute_commit(conversation_id, ts, message, draft, profile)

    if not is_commit_request and pending_state != cf.NONE:
        d = cf.interpret_reply(pending_state, message)
        sem = d["semantic"]
        if pending_state == cf.DRAFT_APPROVED and sem == cf.NOT_RESOLVED \
                and d.get("reason") == "unhandled_state" and len(draft) >= 20:
            return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                       reason="approved_draft_retry_fill")
        if sem == cf.NOT_RESOLVED:
            return None
        if sem == cf.HELD:
            return _held("已暫停，草稿保留，沒有發布。")
        if sem == cf.DRAFT_CONFIRMED:
            if ts.get("pending_after_approval_action") in (
                    "fill_then_confirm_commit", "fill_then_publish_flow") and len(draft) >= 20:
                return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                           reason="approval_fill_then_publish",
                                           auto_commit_after_fill=True,
                                           commit_message=message)
            ts["pending_state"] = cf.DRAFT_APPROVED
            return _commit_envelope(conversation_id, ts,
                                    "草稿已確認，尚未發布。",
                                    progress.DONE, reason="commit_flow_draft_confirmed")
        if sem == cf.CONTENT_CONFIRMED_NEEDS_COMMIT_CONFIRM:
            ts["pending_state"] = cf.COMMIT_CONFIRMATION_REQUIRED
            q = profile.commit_risk_phrase or "這會送出到外部平台，確定要發布嗎？"
            return _commit_envelope(conversation_id, ts, q,
                                    progress.WAITING_CONFIRMATION,
                                    reason="commit_flow_need_commit_confirmation")

    if is_commit_request:
        if len(draft) < 20 and pending_state == cf.NONE:
            return None
        content_filled = pending_state in (cf.EDITOR_FILLED, cf.COMMIT_CONFIRMATION_REQUIRED)
        g = gate.evaluate(action_type=profile.commit_kind, content_filled=content_filled,
                          pending_state=pending_state, profile=profile)
        if g["next_action"] == gate.FILL:
            if len(draft) < 20:
                return None
            return _run_fill_with_open(conversation_id, ts, draft, platform, profile,
                                       reason="web_composer_fill")
        if g["next_action"] == gate.REQUEST_CONFIRMATION:
            ts["pending_state"] = cf.COMMIT_CONFIRMATION_REQUIRED
            ts["target_platform"] = platform or ts.get("target_platform", "")
            return _commit_envelope(conversation_id, ts,
                                    g["confirmation_question"], progress.WAITING_CONFIRMATION,
                                    reason="commit_gate_request_confirmation")
        return None
    return None


def _run_fill_with_open(conversation_id: str, ts: dict, draft: str, platform: str,
                        profile, *, reason: str, auto_commit_after_fill: bool = False,
                        commit_message: str = "") -> dict:
    with cancellation.task_scope(conversation_id):
        return _run_fill_with_open_impl(
            conversation_id, ts, draft, platform, profile, reason=reason,
            auto_commit_after_fill=auto_commit_after_fill,
            commit_message=commit_message,
        )


def _run_fill_with_open_impl(conversation_id: str, ts: dict, draft: str, platform: str,
                             profile, *, reason: str,
                             auto_commit_after_fill: bool = False,
                             commit_message: str = "") -> dict:
    """Open/switch to the target app, fill the editor, then stop or commit.

    Failure keeps the draft and reports what blocked the operation. It must never ask
    the user to manually click the composer as the normal path.
    """
    from app.agent import session_readiness as sr
    from app.browser import web_composer_agent, web_task_entry as wte

    draft = _clean_social_body(draft)
    ts["draft_body"] = draft
    ts["target_platform"] = platform or ts.get("target_platform", "")
    original_after_approval_action = ts.get("pending_after_approval_action")
    url = target_resolver.url_for(platform)

    if url:
        try:
            pf = wte.run(target_url=url, goal=draft[:40], task_id=conversation_id,
                         task_type="social_post",
                         is_cancelled=lambda: cancellation.active_cancelled())
        except Exception as e:  # noqa: BLE001
            logger.warning("composer open failed: %s", e)
            pf = {"result": wte.OBSERVED}
        if pf.get("result") == wte.NEEDS_USER_ATTENTION:
            ts["pending_state"] = commit_flow.DRAFT_APPROVED
            if original_after_approval_action:
                ts["pending_after_approval_action"] = original_after_approval_action
            return _commit_envelope(conversation_id, ts,
                                    sr.attention_message(pf.get("reason", "")),
                                    progress.NEEDS_USER_ATTENTION,
                                    reason=f"composer_open_needs_user_attention:{pf.get('reason','')}")
        if pf.get("result") == wte.CANCELLED:
            ts["pending_state"] = commit_flow.DRAFT_APPROVED
            if original_after_approval_action:
                ts["pending_after_approval_action"] = original_after_approval_action
            return _commit_envelope(conversation_id, ts, "已停止，草稿保留，沒有發布。",
                                    progress.CANCELLED, reason="cancelled_by_user")
        if pf.get("result") != wte.OBSERVED:
            ts["pending_state"] = commit_flow.DRAFT_APPROVED
            if original_after_approval_action:
                ts["pending_after_approval_action"] = original_after_approval_action
            why = pf.get("reason", "")
            if why == "target_not_foreground":
                msg = "目標平台有打開，但前景不是我要動手的那頁；我先收手，沒有貼入草稿，也沒有發布。草稿保留。"
            else:
                msg = "我有嘗試進入目標平台，但還沒進到可靠可操作的位置；草稿留著，沒有硬闖。"
            return _commit_envelope(conversation_id, ts, msg, progress.PARTIAL,
                                    reason=f"composer_open_failed:{why}",
                                    task_context={"web_preflight": pf})

    try:
        tc = web_composer_agent.fill(draft, platform=platform, task_id=conversation_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("web composer fill failed: %s", e)
        tc = {"intent": "form_fill", "platform": platform, "result": "partial",
              "why_stopped": f"fill_error:{type(e).__name__}"}
    ok = tc.get("result") == "success"
    cf = commit_flow
    if ok:
        _attach_required_draft_image(conversation_id, ts, tc)
    if ok and ts.get("draft_image_artifact_id") and not tc.get("media_attached_verified"):
        ts.pop("pending_after_approval_action", None)
        ts["pending_state"] = cf.EDITOR_FILLED
        tc["media_required"] = True
        tc["media_artifact_id"] = ts.get("draft_image_artifact_id")
        tc["why_stopped"] = "media_attachment_not_verified"
        return _commit_envelope(
            conversation_id,
            ts,
            "文字已放進發文框，但這篇草稿有配圖要求；目前尚未確認圖片已附上，所以我先不按發布，避免變成只有文字的貼文。",
            progress.PARTIAL,
            reason="media_attachment_not_verified",
            task_context=tc,
        )
    if ok and profile.requires_commit_confirmation:
        ts.pop("pending_after_approval_action", None)
        if auto_commit_after_fill:
            return _execute_commit(conversation_id, ts, commit_message or "發布",
                                   draft, profile, live_commit_authorized=True)
        ts["pending_state"] = cf.COMMIT_CONFIRMATION_REQUIRED
        msg = f"{response_composer.compose_final_user_message(tc)}\n\n{profile.commit_risk_phrase}"
        return _commit_envelope(conversation_id, ts, msg, progress.WAITING_CONFIRMATION,
                                reason=reason, task_context=tc)
    if ok:
        ts.pop("pending_after_approval_action", None)
        ts["pending_state"] = cf.EDITOR_FILLED
        return _commit_envelope(conversation_id, ts,
                                response_composer.compose_final_user_message(tc),
                                progress.DONE, reason=reason, task_context=tc)

    ts["pending_state"] = cf.DRAFT_APPROVED
    if original_after_approval_action:
        ts["pending_after_approval_action"] = original_after_approval_action
    plat_name = response_composer._PLATFORM_NAME.get(platform, platform or "目標平台")  # noqa: SLF001
    if tc.get("why_stopped") == "action_failed_wrong_focus":
        msg = f"我已切到 {plat_name}，但焦點跑去動態牆文字，不是發文框；我先停手，草稿還在。"
    else:
        msg = f"我在 {plat_name} 試著開發文框，{_ladder_attempt_summary(tc)}；還沒穩到可以貼文，草稿先保管好。"
    return _commit_envelope(conversation_id, ts, msg, progress.PARTIAL,
                            reason=f"{reason}_partial", task_context=tc)


def _attach_required_draft_image(conversation_id: str, ts: dict, task_context: dict) -> None:
    """Attach a generated image artifact before the final publish action.

    The draft preview path stores only an artifact id. The publish path must turn that
    id back into a local file and use the normal browser upload tool. This keeps the
    rule generic: any platform composer that supports image upload can participate, and
    a text-only publish is blocked when the user asked for a配圖.
    """
    artifact_id = str(ts.get("draft_image_artifact_id") or "")
    if not artifact_id or task_context.get("media_attached_verified"):
        return

    task_context["media_required"] = True
    task_context["media_artifact_id"] = artifact_id
    try:
        from app.artifacts import service as artifact_service

        artifact = artifact_service.get(artifact_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("draft image artifact lookup failed: %s", e)
        artifact = None

    local_path = str(getattr(artifact, "local_path", "") or "") if artifact else ""
    if not local_path:
        task_context["media_upload_attempted"] = False
        task_context["media_upload_error"] = "artifact_missing_local_file"
        task_context["why_stopped"] = "media_attachment_not_verified"
        return

    try:
        from app.agent import executor

        result = executor.run_tool(
            "browser_upload_image",
            {"local_path": local_path},
            confirmed=True,
            task_type="social_post",
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("draft image upload failed: %s", e)
        task_context["media_upload_attempted"] = True
        task_context["media_upload_error"] = f"upload_exception:{type(e).__name__}"
        task_context["why_stopped"] = "media_attachment_not_verified"
        return

    task_context["media_upload_attempted"] = True
    task_context["media_upload_error"] = result.error_type or ""
    if result.success and result.verified:
        task_context["media_attached_verified"] = True
        task_context["media_verification_evidence"] = list(result.verification_evidence or [])
        ts["media_attached_verified"] = True
        ts["media_artifact_id"] = artifact_id
        return

    task_context["why_stopped"] = "media_attachment_not_verified"
    if result.summary:
        task_context["media_upload_summary"] = result.summary


_LADDER_LABELS = {
    "dom_click": "DOM 點擊",
    "uia_invoke": "UIA 操作",
    "bounds_center_click": "座標點擊",
    "visual_text_click": "視覺候選",
    "keyboard_focus": "鍵盤導覽",
    "top_reobserve": "重新觀察頁面",
    "scroll_reobserve": "捲動後重新觀察",
}


def _ladder_attempt_summary(tc: dict) -> str:
    """Summarize composer-ladder methods that were attempted."""
    ladder = (tc or {}).get("compose_action_ladder") or []
    tried = []
    vision_reason = ""
    for e in ladder:
        m = e.get("click_method")
        if m in _LADDER_LABELS and _LADDER_LABELS[m] not in tried and m != "scroll_reobserve":
            tried.append(_LADDER_LABELS[m])
        if m == "visual_text_click" and e.get("why_failed", "").startswith("vision_unavailable"):
            vision_reason = e.get("why_failed", "")
    if not tried:
        return "尚未找到可靠的編輯器操作點"
    s = "已嘗試" + "、".join(tried)
    if vision_reason:
        s += f"；視覺點擊不可用：{vision_reason}"
    return s


def _execute_commit(conversation_id: str, ts: dict, message: str, draft: str,
                    profile, *, live_commit_authorized: bool = False) -> dict:
    """Run the generic external commit executor after final authorization."""
    from app.agent import session_readiness as sr
    from app.browser import external_commit_executor as ece
    from app.safety import live_commit_consent

    from app.safety import external_action_policy

    if ts.get(external_action_policy.HOLD_FIELD) or publish_intent.forbids_publishing(message):
        # The last router entry before a press: the owner's 「不要發布」 stands, whatever path
        # led here. Nothing is opened, filled or pressed.
        if ts.get("pending_state") == commit_flow.COMMIT_CONFIRMATION_REQUIRED:
            ts["pending_state"] = commit_flow.EDITOR_FILLED
        ts.pop("pending_after_approval_action", None)
        return _commit_envelope(conversation_id, ts,
                                "你先前說過先不要發布，所以我沒有按發布，草稿保留著。"
                                "要發出去的時候，直接跟我說「發布」。",
                                progress.DONE, reason="publish_hold_kept")
    draft = _clean_social_body(draft)
    live_ok = live_commit_authorized or _message_allows_current_publish(message) or live_commit_consent.is_live_commit_authorized(
        message=message, stored_setting=bool(database.get_setting(
            live_commit_consent.SETTING_KEY, False)))
    try:
        rec = ece.commit(content=draft, profile=profile, commit_authorized=True,
                         live_commit_authorized=live_ok)
    except Exception as e:  # noqa: BLE001
        logger.warning("external commit failed: %s", e)
        rec = {"result": ece.PARTIAL, "reason": f"commit_error:{type(e).__name__}",
               "evidence": [], "action_label": profile.commit_action_label}
    label = rec.get("action_label") or "發布"
    result = rec.get("result")

    if result == ece.SUCCESS:
        ts["pending_state"] = commit_flow.NONE
        return _commit_envelope(conversation_id, ts, f"{label}完成，而且我有看到結果，不是憑感覺打勾。", progress.DONE,
                                reason="commit_executed_verified", task_context=rec)
    if result == ece.NEEDS_USER_ATTENTION:
        ts["pending_state"] = commit_flow.COMMIT_CONFIRMATION_REQUIRED
        return _commit_envelope(conversation_id, ts,
                                rec.get("message") or sr.attention_message(rec.get("reason", "")),
                                progress.NEEDS_USER_ATTENTION,
                                reason=f"needs_user_attention:{rec.get('reason','')}",
                                task_context=rec)
    if result == ece.DRY_RUN:
        ts["pending_state"] = commit_flow.COMMIT_CONFIRMATION_REQUIRED
        msg = f"內容已準備好，但還沒有實際按下{label}的授權；你明確說「發布」或「送出」，我才會動手。"
        return _commit_envelope(conversation_id, ts, msg, progress.WAITING_CONFIRMATION,
                                reason="commit_dry_run_needs_live_consent", task_context=rec)
    ts["pending_state"] = commit_flow.NONE
    return _commit_envelope(conversation_id, ts,
                            f"我已嘗試按下{label}，但還沒抓到足夠可靠的成功證據；草稿保留，沒有把猜測當成果。",
                            progress.PARTIAL, reason="commit_unverified", task_context=rec)

def _opens_while_thinking(message: str, u: dict) -> bool:
    """A posting turn whose page the preflight would open: it opens in the background."""
    res = u.get("target_resolution") or {}
    strat = u.get("execution_strategy") or {}
    if not (strat.get("web_first") and res.get("target_url")):
        return False
    if _skip_web_preflight_for_local_desktop(message, u):
        return False
    return res.get("task_type") == "social_post"


def _web_preflight(conversation_id: str, message: str, u: dict, trace: dict, *,
                   beside_the_turn: bool = False) -> dict:
    """Open/switch to the target web app before the LLM tool loop.

    This is a web-first preflight, not a source fallback. It prepares page context and
    stops only on clear user-attention/cancel/open-failure states.
    """
    res = u.get("target_resolution") or {}
    strat = u.get("execution_strategy") or {}
    trace["web_first"] = bool(strat.get("web_first"))
    trace.setdefault("web_task_entry_entered", False)
    trace.setdefault("page_context_ready", False)
    trace.setdefault("obstruction_action_taken", "none")
    if _skip_web_preflight_for_local_desktop(message, u):
        trace["web_preflight_result"] = "skipped_local_desktop_request"
        return {"stop": False, "note_addition": ""}
    if not strat.get("web_first") or not res.get("target_url"):
        return {"stop": False, "note_addition": ""}

    # Beside the turn (its own thread, while the model thinks) it joins the turn that
    # is already registered; in the turn's own thread it is a scope of its own, as before.
    scope = cancellation.joined if beside_the_turn else cancellation.task_scope
    with scope(conversation_id):
        return _web_preflight_impl(conversation_id, message, u, trace, res)


def _web_preflight_impl(conversation_id: str, message: str, u: dict, trace: dict,
                        res: dict) -> dict:
    from app.browser import web_task_entry as wte

    trace["web_task_entry_entered"] = True
    try:
        pf = wte.run(target_url=res["target_url"], goal=u.get("goal") or message,
                     task_id=conversation_id, task_type=res.get("task_type", ""),
                     is_cancelled=lambda: cancellation.active_cancelled())
    except Exception as e:  # noqa: BLE001
        # #6: never degrade silently. The preflight is documented as a HARD step,
        # so on failure we still continue (task-type dependent) but we MUST tell the
        # model in-context that the target page was not pre-opened, so it operates on
        # what is actually visible and never claims a fake success.
        logger.warning("web preflight failed: %s", e)
        trace["web_preflight_result"] = "error"
        trace["web_preflight_error"] = f"{type(e).__name__}: {e}"
        note_add = ("\n注意：目標頁面前置開啟/觀察失敗，未確認頁面已就緒，改由一般流程嘗試。"
                    "請依實際可見的頁面與工具驗證結果操作，不可假裝已完成。")
        return {"stop": False, "note_addition": note_add}

    result = pf.get("result")
    handled = pf.get("obstructions_handled") or []
    trace["obstruction_action_taken"] = handled or "none"
    trace["web_preflight_result"] = result
    trace["web_preflight_reason"] = pf.get("reason", "")
    trace["browser_permission_prompt_detected"] = bool(pf.get("browser_permission_prompt_detected"))
    trace["permission_action"] = pf.get("permission_action")
    trace["resumed_original_task"] = bool(pf.get("resumed_original_task"))

    ts = database.get_task_state(conversation_id) or {}
    ts["active_browser_url"] = res["target_url"]

    if result == wte.OBSERVED:
        trace["page_context_ready"] = True
        ts["page_context_ready"] = True
        _save_task_state(conversation_id, ts)
        plat = res.get("platform") or res.get("target_site") or res["target_url"]
        note_add = f"\n已開啟並觀察目標頁：{plat}。"
        if handled:
            note_add += f" 已處理阻擋項：{handled}。"
        note_add += " 接下來只能依可見頁面與驗證結果操作，不可假裝完成。"
        return {"stop": False, "note_addition": note_add}

    _save_task_state(conversation_id, ts)
    if result == wte.NEEDS_USER_ATTENTION:
        from app.agent import session_readiness as sr
        ts["status"] = "needs_user_attention"
        _save_task_state(conversation_id, ts)
        return {"stop": True, "envelope": {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": sr.attention_message(pf.get("reason", "")),
            "steps": [], "confirmation": None,
            "context_update": {"web_preflight": pf},
            "meta": {"reason": f"web_preflight_needs_user_attention:{pf.get('reason','')}"}}}
    if result == wte.CANCELLED:
        ts["status"] = "cancelled_by_user"
        _save_task_state(conversation_id, ts)
        return {"stop": True, "envelope": {
            "status": progress.CANCELLED,
            "friendly_message": "已停止，沒有繼續操作。",
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "cancelled_by_user"}}}
    words = ""
    try:
        from app.browser import runtime_router as _rr

        # No browser window could be chosen for this task: nothing was opened, and that is
        # what is said - not 「the site opened and never became usable」 (P0e E5).
        words = _rr.why_no_window(str(pf.get("reason") or ""))
    except Exception:  # noqa: BLE001 - the general words stand
        words = ""
    return {"stop": True, "envelope": {
        "status": progress.PARTIAL,
        "friendly_message": (words or str(pf.get("error_message") or "")
                             or "網站打開後我一直等不到可以操作的頁面，所以先停在這裡，後面的步驟都還沒做。"),
        "steps": [], "confirmation": None, "context_update": {"web_preflight": pf},
        "meta": {"reason": f"web_preflight_open_failed:{pf.get('reason','')}"}}}


_LOCAL_DESKTOP_WORDS = (
    "軟體", "程式", "應用程式", "app", "APP", "資料夾", "檔案", "文件", "下載",
    "桌面", "本機", "電腦內", "電腦裡",
)
_WEB_WORDS = ("網站", "網頁", "官網", "網址", "http://", "https://")


def _skip_web_preflight_for_local_desktop(message: str, u: dict) -> bool:
    """Protect local computer operations from being mis-routed to web preflight."""
    text = str(message or "")
    if any(word in text for word in _WEB_WORDS):
        return False
    lowered = text.casefold()
    res = u.get("target_resolution") or {}
    target_url = str(res.get("target_url") or "").casefold()
    intent = str(u.get("intent") or res.get("intent") or "").casefold()
    if ("line" in lowered or "line.me" in target_url) and any(word in text for word in _LOCAL_DESKTOP_WORDS):
        return True
    if intent in {"open_app", "operate_app", "open_folder", "open_file", "open_local_item", "line_read", "line_reply"}:
        return True
    if any(word in text for word in ("資料夾", "檔案", "文件", "下載資料夾", "桌面資料夾")):
        return True
    return False


def _run_real_price_if_ready(conversation_id: str, message: str, *, u: dict,
                             provider, trace: dict, task_state: dict) -> dict | None:
    """Single owner for the official real-price execution gate."""
    if not (
            _task_skill_eligible("real_price_query", message, u, provider)
            and trace.get("web_task_entry_entered")):
        return None
    # 「幫我打開內政部實價登錄網站」 asks to OPEN a site, and was answered with a report
    # that the query fields could not be found - for a query nobody made. Opening
    # and querying are different requests, and the form agent belongs to the second.
    if _asks_only_to_open(message):
        return None

    official_url = (u.get("target_resolution") or {}).get("target_url", "")
    from app.browser import official_page_lock as opl

    with cancellation.task_scope(conversation_id):
        opl.lock(conversation_id, official_url)
        task_state["official_page_locked"] = True
        task_state["locked_task_url"] = official_url
        trace["official_page_locked"] = True
        result = _run_real_price_query(conversation_id, message, trace)
        if result is not None:
            trace["real_price"]["blocked_urls"] = opl.blocked_urls(conversation_id)
        return result


def _resume_message(conversation_id: str) -> str | None:
    """Build a fresh-turn instruction from the preserved goal."""
    ts = database.get_task_state(conversation_id)
    goal = (ts.get("goal") or "").strip()
    if not goal:
        return None
    return (f"繼續剛才未完成的任務：{goal}。從上一個安全狀態恢復；"
            "不要沿用已取消的發布授權，若需要真正發布必須等使用者再次明確說發布。")


# What the model needs from the understanding, nothing else. The whole object was
# dumped as JSON on every turn: internal step ids, timestamps, empty fields and
# three copies of the user's own sentence - 3,700 characters of 「目前情境」 for
# 「咖啡還是茶」, most of it machinery the model does not read and pays for anyway.
_UNDERSTANDING_FIELDS = (
    ("intent", "意圖"), ("goal", "目標"), ("entities", "重要資訊"),
    ("constraints", "限制"), ("requested_outputs", "要交出的東西"),
    ("success_conditions", "完成條件"), ("missing_information", "缺少的資訊"),
    ("ambiguities", "不確定的地方"), ("clarify_question", "要問的問題"),
    ("requested_actions", "要做的動作"), ("target_platform", "目標平台"),
    ("content_task_level", "內容任務層級"), ("risk_level", "風險"),
)


def _understanding_for_the_model(u: dict) -> str:
    # 「咖啡還是茶比較好」 is classified research, whose defaults demand sources, while
    # the opinion directive says not to paste any: two opposite instructions in one
    # brief. An opinion question drops the source demands here - the intent itself is
    # left alone, because it also decides which brain answers (a trivial choice must
    # not be moved onto the slow, expensive one).
    from app.agent import freshness as _fresh

    opinion = _fresh.classify(str((u or {}).get("original_text") or "")).get("kind") == "opinion"
    lines = []
    for key, label in _UNDERSTANDING_FIELDS:
        value = (u or {}).get(key)
        if opinion and key in ("success_conditions", "requested_outputs") and isinstance(value, list):
            value = [v for v in value if "來源" not in str(v)]
        if opinion and key == "constraints" and isinstance(value, dict):
            value = {k: v for k, v in value.items()
                     if k not in ("must_include_sources", "prefer_official_source")}
        if value in (None, "", [], {}, False):
            continue
        if key == "risk_level" and value == "low":
            continue
        if isinstance(value, (list, tuple)):
            value = "、".join(str(v) for v in value if v not in (None, ""))
        elif isinstance(value, dict):
            value = "；".join(f"{k}={v}" for k, v in value.items() if v not in (None, "", [], {}))
        if value:
            lines.append(f"- {label}：{value}")
    implicit = (u or {}).get("implicit_context") or {}
    if implicit.get("resolved") and implicit.get("resolved_target"):
        target = implicit["resolved_target"]
        name = target.get("title") or target.get("name") or target.get("url") if isinstance(target, dict) else target
        lines.append(f"- 指的是：{name}")
    return "\n".join(lines) or "- 意圖：未能判斷"


def _strategy_line(plan: dict) -> str:
    """The strategy plan in one line instead of a JSON object."""
    primary = str((plan or {}).get("primary_strategy") or "")
    fallbacks = [str(x) for x in ((plan or {}).get("fallback_strategies") or []) if x]
    line = f"策略：先 {primary}" if primary else "策略："
    if fallbacks:
        line += "，受阻依序改 " + " → ".join(fallbacks)
    switches = (plan or {}).get("max_strategy_switches")
    if switches:
        line += f"（最多換 {switches} 次）"
    return line + "。受阻時先在本機換通道，不要直接要使用者重說。"


def _messenger_being_worked_in() -> str:
    """The chat app (LINE, Telegram…) 小言 is working in right now, or ''."""
    try:
        from app.agent import safety
        from app.desktop import worker

        name = str(worker.working_window().get("process_name") or "")
        if not name:
            # Nothing worked in yet (or 小言 restarted): the window the owner was using -
            # the one in front, or the one right behind 小言's own panel. Read only: the
            # worker's own get_active_window presses Escape on a notification.
            from app.desktop.drivers import windows_uia as win

            fg = win.get_foreground() or {}
            if worker.is_xiaoyan_window(fg):
                fg = next((w for w in win.list_windows(max_windows=40)
                           if not worker.is_xiaoyan_window(w)), {})
            name = str(fg.get("process_name") or "")
        return safety._MESSENGERS.get(name.lower(), "")
    except Exception:  # noqa: BLE001
        return ""


def _task_profile(u: dict) -> dict:
    """The light publish/completion profile the loop's completion gate + safety need.

    `publish_authorized` is external_action_policy's FULL decision — explicit publish words
    AND no ambiguity (platform/account/visibility clear, not sensitive/changed/preview) —
    NEVER just the `explicit` flag. Safety trusts THIS local verdict, never an LLM-supplied
    authorization_id. When account/visibility are unknown the policy says 「confirm」, so an
    under-specified publish pauses for the user instead of going out silently.
    """
    from app.agent import tool_access_policy, upload_task
    from app.safety import external_action_policy

    tr = u.get("target_resolution") or {}
    publish_ctx = {
        "platform": u.get("target_platform") or tr.get("platform") or "",
        "account": u.get("publish_account") or "",
        "visibility": u.get("publish_visibility") or "",
        "content": u.get("draft_content") or u.get("content") or "",
        "sensitive": bool(u.get("sensitive_content")),
        "content_changed": bool(u.get("content_changed")),
        "user_wants_preview": bool(u.get("user_wants_preview")),
    }
    decision = external_action_policy.evaluate(u, publish_ctx)
    # The graph is built HERE, before the loop, from the steps this turn owes.
    # It used to be read off the understanding, which never carried one, so the
    # loop's graph was always empty - the per-round progress and the graph
    # completion gate both existed and neither ever ran. A second graph is still
    # assembled after the turn from the tools that were called; that one is a
    # record of what happened, and this one is the plan it is measured against.
    plan_graph = u.get("task_graph") or task_graph.build(
        _uuid.uuid4().hex, str(u.get("original_text") or ""),
        str((u.get("task_complexity") or {}).get("level") or "L2"), u)
    # One graph, seen by both readers: the profile the loop drives, and the
    # envelope the panel renders. u.get("task_graph") was a read of a key nothing
    # ever set - now it is set here, where the plan is made.
    u["task_graph"] = plan_graph
    return {
        "intent": u.get("intent") or "chat_or_unknown",
        "task_id": plan_graph.get("task_id", ""),
        "task_graph": plan_graph,
        "task_complexity": u.get("task_complexity") or {},
        "requested_actions": u.get("requested_actions") or [],
        "content_task_level": u.get("content_task_level"),
        "publish_authorized": bool(decision.get("authorized")),
        # The owner named where the file goes; handing it to that site's file picker
        # is not asked again. Publishing it (making it visible) still is.
        "upload_task": (upload_task.question_context(publish_ctx["platform"], publish_ctx["visibility"])
                        if u.get("content_task_intent") == "upload_media" and publish_ctx["platform"]
                        else None),
        "publish_visibility": publish_ctx["visibility"],
        "target_platform": publish_ctx["platform"],
        "task_type": tr.get("task_type") or "general",
        "strategy_plan": strategy_planner.plan(u),
        # The user's own words live on the understanding; _task_profile does not
        # receive them separately.
        "tool_access_policy": tool_access_policy.with_skill_tools(
            tool_access_policy.decide(u), str(u.get("original_text") or ""), u),
        # The first Facebook Page workflow (fill the composer, stop before publishing).
        "composer_workflow": _composer_workflow_for(u),
    }


def _composer_workflow_for(u: dict):
    """The turn's workflow as _prepare_turn decided it (the words, or carried to a follow-up);
    a turn prepared elsewhere reads it from its own words."""
    from app.social import composer_workflow

    if "composer_workflow" in (u or {}):
        return u.get("composer_workflow")
    try:
        return composer_workflow.profile_for(str(u.get("original_text") or ""))
    except Exception:  # noqa: BLE001 - no workflow profile is the ordinary turn
        return None


def _style_directive_for(u: dict) -> str:
    """Inject the learned posting-style profile into content/draft tasks (C3).

    Only for content tasks (a publish level or research/draft intent), so ordinary
    chat is unaffected. Empty string when no profile has been learned yet."""
    from app.agent import style_profile

    intent = (u or {}).get("intent", "")
    is_content = bool((u or {}).get("content_task_level")) or intent in (
        "research_and_draft", "research_and_draft_for_review",
        "research_write_and_publish", "draft_content", "compose")
    if not is_content:
        return ""
    return style_profile.style_directive(style_profile.load_profile())


def _learn_tone_preference(message: str) -> dict:
    """Persist explicit tone preferences for this and later turns."""
    update = persona_mod.detect_tone_command(message)
    pref = database.get_setting("persona_preference", None) or {}
    if update:
        pref = persona_mod.merge_preference(pref, update)
        database.set_setting("persona_preference", pref)
    return pref


def _strip_leading_wake_name(message: str) -> str:
    """「小顏，明天台北天氣怎樣」 -> 「明天台北天氣怎樣」.

    Calling the assistant by name before the request is how people talk to it, and
    speech recognition often hears the name as a homophone. It was left in the text,
    so the weather route looked up a place called 「小顏台北」. The name is dropped only
    when a separator follows and something is left - 「小言」 alone is still a wake
    greeting, and 「小顏台北」 with nothing between is left as it is.
    """
    text = message or ""
    stripped = text.lstrip()
    try:
        from app.agent import wake_greeting
        from app.voice import wake_names

        # The name the owner set, and nothing else: after a rename the old default
        # must stop waking 小言 (owner's ask), and one owner's chosen name is never
        # a name every other install answers to.
        names = wake_names.variants([wake_names.configured_name()])
        # 「Friday 那個」 is a name and a half-heard fragment: its own route asks the
        # user to say it again, and it needs the name to recognise it.
        if (wake_greeting.is_wake_greeting(text, names)
                or wake_greeting.is_unclear_wake_fragment(text, names)):
            return text
    except Exception:  # noqa: BLE001 - never lose a message over the name list
        return text
    # The one copy of 「take the called name off」 (wake_names); here a pause must follow it.
    rest = wake_names.strip_called_name(stripped, [wake_names.configured_name()], need_separator=True)
    return rest if rest and rest != stripped.strip() else text


def _within_a_turn(fn):
    """Open the turn's memo around the routing core (turn_memo): the same sentence was
    classified a dozen times and the skills re-read from disk each time."""
    import functools

    from app.agent import turn_memo

    @functools.wraps(fn)
    def run(*args, **kwargs):
        turn_memo.begin()
        try:
            return fn(*args, **kwargs)
        finally:
            turn_memo.end()

    return run


_STOPPED_NOTE = "（你喊了停，這件事沒有做完；上面只是停下來之前已經看到的。）"


def _settle_outcome(result: dict, conversation_id: str, turn_generation: int) -> None:
    """One outcome for every reply (P0, 2026-12-04): done / partial / cancelled_by_user /
    stopped_by_safety / account_unconfirmed / needs_owner / failed, in meta["outcome"].
    A turn THIS request was asked to stop is never reported done, whatever it read before
    the stop (a turn taken over by a later one is marked superseded elsewhere)."""
    if not isinstance(result, dict):
        return
    meta = result.setdefault("meta", {})
    st = cancellation.status(conversation_id) if conversation_id else {}
    stopped = bool(st.get("found") and int(st.get("generation") or 0) == int(turn_generation or 0)
                   and st.get("state") in (cancellation.CANCELLING, cancellation.CANCELLED))
    if stopped and not meta.get("superseded") and result.get("status") not in (
            progress.CANCELLED, progress.FAILED):
        result["status"] = progress.CANCELLED
        text = str(result.get("friendly_message") or "").rstrip()
        result["friendly_message"] = (text + "\n\n" + _STOPPED_NOTE).strip() if text else _STOPPED_NOTE.strip("（）")
    if meta.get("outcome"):
        return
    status = result.get("status")
    steps = result.get("steps") or []
    if status == progress.CANCELLED:
        outcome = "cancelled_by_user"
    elif status == progress.DONE:
        outcome = "done"
    elif (result.get("context_update") or {}).get("account_unconfirmed"):
        outcome = "account_unconfirmed"
    elif any(s.get("error_type") == "blocked_by_safety" for s in steps) and not any(
            s.get("success") for s in steps):
        outcome = "stopped_by_safety"
    elif status in (progress.NEEDS_USER_ATTENTION, progress.WAITING_CONFIRMATION):
        outcome = "needs_owner"
    elif status == progress.FAILED:
        outcome = "failed"
    else:
        outcome = "partial"
    meta["outcome"] = outcome


@_within_a_turn
def _execute_turn_core(message: str, conversation_id: str = "", *, source: str = "local",
                       client_mode: str = "", _emitter: Emitter | None = None,
                       _metrics: TaskMetrics | None = None, heard: str = "") -> dict:
    """Measure the single routing core without adding a second decision path."""
    metrics = _metrics or TaskMetrics()
    metrics.mark("request_accepted_ms")
    # When this request came in: a stop asked for this conversation from now on, before the
    # turn registers below, stops this turn (cancellation._PENDING_STOPS, P0 2026-12-04).
    _accepted_at = time.perf_counter()
    _as_heard = message
    message = _strip_leading_wake_name(message)
    from app.agent import addressed, lessons, natural_reply, turn_context as _turn_context

    # How the client heard it (the owner's voice with other people talking and no name):
    # such a sentence may have been said to them (addressed.py). The name said first
    # settles it. Nothing else does: the reading sees the last lines of the conversation.
    if heard and message != _as_heard:
        heard = ""
    _turn_context.set_heard(heard)
    _maybe_for_others = heard == addressed.AMONG_OTHERS
    natural_reply.TURN_MESSAGE.set(message)
    # A correction of the last reply is learned from beside this turn (lessons) - but not
    # from 「不是，是…」 said to a caller: nothing is learned from a sentence that may not
    # have been meant for 小言.
    if conversation_id and not _maybe_for_others:
        try:
            lessons.start(conversation_id, message)
        except Exception:  # noqa: BLE001 - learning must never cost the turn
            pass
        # 「不是開架，是開價」: a word heard wrong and put right is kept for the recogniser.
        try:
            from app.voice import learned_words

            learned_words.note_correction(conversation_id, message)
        except Exception:  # noqa: BLE001
            pass
        # 「不對」 right after a fixed answer: that sentence is thought over again by the
        # model, and remembered as one the fixed routes got wrong (route_lessons).
        try:
            from app.agent import route_lessons

            _busy = (cancellation.status(conversation_id).get("state") in (
                cancellation.RUNNING, cancellation.CANCELLING)
                or confirmation.by_conversation(conversation_id) is not None)
            _again = route_lessons.correction(conversation_id, message, busy=_busy)
            if _again:
                message = _again
        except Exception:  # noqa: BLE001 - learning must never cost the turn
            pass
    from app.agent import spoken_cleanup, spoken_fillers

    message = spoken_fillers.strip(message)
    # 「明天下午三點，不對，四點提醒我開會」: what the speaker took back is replaced by what
    # they said instead, before any route reads the sentence (by rule; one it cannot place
    # is left as said and no fixed route may answer it - claim_gate).
    message = spoken_cleanup.clean(message)
    if conversation_id:
        # 「要上傳哪一支影片？」 was answered with a file name: the upload goes on.
        from app.agent import upload_task as _upload_task

        try:
            _resumed = _upload_task.continue_after_file_answer(
                database.recent_messages(conversation_id, limit=4), message)
        except Exception:  # noqa: BLE001 - a lookup hiccup leaves the turn as it was
            _resumed = ""
        if _resumed:
            message = _resumed
        else:
            # 「你好像還沒打完？」 was answered: the answer finishes that sentence.
            try:
                _finished = vague_request.continue_unfinished(
                    database.recent_messages(conversation_id, limit=2), message)
            except Exception:  # noqa: BLE001 - a lookup hiccup leaves the turn as it was
                _finished = ""
            if _finished:
                message = _finished
        # The rest of a sentence that was running: run both pieces together.
        message = interrupt_controller.merged_with_running(conversation_id, message)
        # A change to the film being cut right now (「字幕大一點」): that cut is stopped and
        # the film is cut once, with the change.
        message = interrupt_controller.recut_with_change(conversation_id, message) or message
    # Every route, not only the loop, runs tools that ask what the owner said; the words
    # are per thread, and a pooled request thread still held some earlier turn's (the
    # weather shortcut refused 「今天台北天氣如何？」 as a place nobody named).
    from app.agent import turn_context

    turn_context.set_owner_text(message)
    route_decision = task_complexity.classify(message)
    try:
        from app.agent import route_lessons as _route_lessons

        if _route_lessons.goes_to_model(message):
            route_decision = task_complexity.handed_to_the_model(route_decision)
    except Exception:  # noqa: BLE001
        pass
    # Filled in only when an unresolved L1 is re-classified mid-turn, so the
    # metrics/trace report the decision the turn actually ran under.
    decision_out: dict = {}
    metrics.mark("route_selected_ms")
    if route_decision.level in {
        task_complexity.TaskComplexity.L0,
        task_complexity.TaskComplexity.L1,
    }:
        metrics.mark("intent_understood_ms")
    # A new turn supersedes the prior generation immediately.  Existing provider,
    # browser and UIA workers retain their old CancelToken generation and cannot
    # submit a late result.  Typed input also barges into current speech.
    # Whether something was still running BEFORE this turn registers itself: start()
    # overwrites that record, and 「先暫停一下」 must not claim to stop idle work.
    prior_task_running = cancellation.status(conversation_id).get("state") in (
        cancellation.RUNNING, cancellation.CANCELLING)
    if prior_task_running:
        # Registering this turn supersedes the one still running. A film it is cutting
        # goes on behind the conversation when this sentence is a new request.
        interrupt_controller.let_running_work_go_on(conversation_id, message)
    cancellation.start(conversation_id, accepted_at=_accepted_at)
    turn_generation = cancellation.generation(conversation_id)
    cancellation.set_active(conversation_id)
    # A new request: no browser window and no single-press authorization carries over from
    # the last one. (The answer to a waiting question re-creates both from what the
    # question named - loop._grant_what_was_approved.)
    try:
        from app.browser import task_binding as _task_binding
        from app.safety import action_authorization as _action_authorization

        _task_binding.new_request(conversation_id)
        from app.browser import work_window as _work_window

        _work_window.new_request(conversation_id)
        _action_authorization.new_request(conversation_id)
        # A page named on an earlier turn (「粉專「X」…先不要發」, then 「發布」) is still the
        # account the press is checked against.
        _action_authorization.note_requested_page(
            conversation_id, (database.get_task_state(conversation_id) or {}).get("requested_page"))
    except Exception:  # noqa: BLE001 - never stops a turn
        pass
    try:
        try:
            from app.orb import voice_out

            if voice_out.is_speaking():
                voice_out.stop()
        except Exception:  # noqa: BLE001 - voice output is optional
            pass
        if cancellation.is_cancelled(conversation_id, generation=turn_generation):
            # Stopped before it began (a stop that came while the request was being read):
            # nothing is opened, run or asked of a model (P0, 2026-12-04).
            result = {"status": progress.CANCELLED, "friendly_message": "好，已經停下來了，這次什麼都沒有開始做。",
                      "steps": [], "confirmation": None, "context_update": {},
                      "meta": {"reason": "cancelled_before_start", "outcome": "cancelled_by_user"}}
        else:
            result = _execute_turn_decision(
                message,
                conversation_id,
                source=source,
                client_mode=client_mode,
                _emitter=_emitter,
                _metrics=metrics,
                _route_decision=route_decision,
                _turn_generation=turn_generation,
                _decision_out=decision_out,
                _prior_task_running=prior_task_running,
            )
        route_decision = decision_out.get("decision", route_decision)
        _settle_outcome(result, conversation_id, turn_generation)
        # A sentence left unanswered (said to someone else) leaves nothing behind: no
        # task goal, no 「last answer」 for a later 「不對」 to reopen.
        _not_for_me = bool((result.get("meta") or {}).get("not_for_me"))
        if not _not_for_me:
            _attach_complex_task_graph(message, route_decision, result)
    finally:
        cancellation.finish(conversation_id, generation=turn_generation)
        try:
            # The turn is over (or waits for the owner): it no longer holds the browser.
            from app.browser import task_binding as _task_binding

            _task_binding.release(conversation_id)
        except Exception:  # noqa: BLE001
            pass
        if (cancellation.active() == conversation_id
                and cancellation.generation(conversation_id) == turn_generation):
            cancellation.set_active(None)
        try:
            from app.agent import route_lessons as _route_lessons

            _route_lessons.end_turn()       # what was forced for this turn ends with it
        except Exception:  # noqa: BLE001
            pass
    if result.get("friendly_message"):
        metrics.mark("response_first_text_ms")
    metrics.mark("task_completed_ms")
    metrics.total_elapsed_ms = metrics.task_completed_ms
    existing = result.get("metrics") if isinstance(result.get("metrics"), dict) else {}
    result["metrics"] = {**metrics.to_dict(), **existing}
    # An unresolved L1 is re-classified mid-turn, so report the decision the turn
    # actually ran under — otherwise 查看執行過程 shows L1 for work the loop did.
    result.setdefault("meta", {}).setdefault(
        "task_complexity", route_decision.public_dict())
    # What the fixed routes got wrong is learned from here: a note when a miss was kept
    # this turn, and the answer just given is remembered in case 「不對」 comes next.
    if (result.get("meta") or {}).get("not_for_me"):
        return result
    try:
        # A film that was let go on behind when this request arrived: said with its reply.
        from app.agent import background_jobs, reply_surface as _surface

        # Only the turn that is still the newest takes it: the turn being taken over
        # ends first, and took the note away with a reply nobody is shown.
        if (not (result.get("meta") or {}).get("superseded")
                and cancellation.generation(conversation_id) == turn_generation):
            _moved = background_jobs.take_moved_note(conversation_id)
            if _moved:
                _surface.append_note(result, _moved)
    except Exception:  # noqa: BLE001 - a note never costs the reply
        pass
    try:
        from app.agent import reply_surface, route_lessons

        _kept = route_lessons.collect(conversation_id, result)
        if _kept:
            reply_surface.append_note(result, _kept)
            result.setdefault("meta", {})["route_lesson"] = True
        route_lessons.note_reply(conversation_id, message, result)
    except Exception:  # noqa: BLE001 - learning must never cost the reply
        pass
    return result


def _attach_complex_task_graph(message: str, route_decision, result: dict) -> None:
    """Ensure every L2-L4 result carries one persistent descriptive graph.

    Provider-backed turns create their graph in ``_prepare_turn`` and the loop
    advances it.  Some bounded deterministic routes finish before provider
    selection; this core-exit hook gives those turns the same graph contract
    without introducing another scheduler or execution path.
    """
    if route_decision.level not in {
        task_complexity.TaskComplexity.L2,
        task_complexity.TaskComplexity.L3,
        task_complexity.TaskComplexity.L4,
    }:
        return
    # Booking a routine is one deterministic action, and the routine is its own
    # record. A graph left behind is loop state for a turn no loop ran - the next
    # 「那改成八點」 would resolve against it instead of the routine.
    if route_decision.reason == "schedule_requested":
        return
    conversation_id = str(result.get("conversation_id") or "")
    if not conversation_id:
        return
    state = database.get_task_state(conversation_id) or {}
    graph = state.get("task_graph")
    created = not isinstance(graph, dict)
    if created:
        import uuid

        rows = list(result.get("steps") or [])
        actions = [
            str(row.get("tool") or row.get("action") or f"step_{index + 1}")
            for index, row in enumerate(rows)
            if isinstance(row, dict)
        ] or [str((result.get("meta") or {}).get("reason") or route_decision.intent)]
        task_id = uuid.uuid4().hex
        graph = task_graph.build(
            task_id,
            message,
            route_decision.level.value,
            {
                "requested_actions": actions,
                "success_conditions": [
                    f"post-execution verification confirms {action}"
                    for action in actions
                ],
            },
        )
        for row in rows:
            if not isinstance(row, dict) or task_graph.current(graph) is None:
                continue
            tool = str(row.get("tool") or row.get("action") or "deterministic_step")
            success = bool(row.get("success"))
            # Missing verification is intentionally false: tool success alone
            # never completes a task step.
            verified = bool(row.get("verified", False))
            graph = task_graph.note_tool_result(
                graph,
                signature=tool,
                success=success,
                verified=verified,
                evidence=row.get("verification_evidence") or row.get("evidence") or [],
                error=str(row.get("error_type") or row.get("error") or ""),
            )
        state.update({"task_id": task_id, "goal": message, "task_graph": graph})
        _save_task_state(conversation_id, state)
    result.setdefault("meta", {})["task_graph"] = task_graph.public_view(graph)


def _learn_voice_preference(message: str) -> dict:
    """Persist explicit voice settings for this and later spoken replies."""
    from app.voice import voice_settings

    stored = database.get_setting("voice_settings", None)
    res = voice_settings.adjust_from_command(message, stored)
    if res["changed"]:
        database.set_setting("voice_settings", res["settings"])
    return res["settings"]


def _remember_only(message: str, conversation_id: str) -> dict | None:
    """A message that only asks to remember: keep it and say so, no model."""
    if not user_memory.is_pure_remember(message):
        return None
    captured = user_memory.capture(message)
    stored = [f for f in (captured.get("stored") or []) if isinstance(f, dict) and f.get("value")]
    if not stored:
        return None       # refused (a secret) or nothing stateable: the normal path answers
    # 「記住了：我平常使用繁體中文」 - the owner's 我 said back by 小言 is about 小言; a
    # place kept as the home region is said as where they live.
    said_back = [user_memory.said_back(f) for f in stored[:3]]
    after = ("之後會照這樣做" if any(user_memory.is_instruction(f) for f in stored)
             else "之後用得到時我會想起來")
    reply = "記住了：" + "；".join(said_back) + f"。{after}；要改或忘掉，直接跟我說就行。"
    _save_message(conversation_id, "user", message)
    _save_message(conversation_id, "assistant", reply)
    return _with_conv({"status": progress.DONE, "friendly_message": reply, "steps": [],
                       "confirmation": None, "context_update": {},
                       "meta": {"reason": "memory_stored", "tool_loop": False}},
                      conversation_id)


_FORGET_ONLY_RE = re.compile(r"^(?:請|幫我|麻煩)?(?:你)?(?:把)?(?:忘記|忘掉|忘了|不要再記|別再記|刪掉|刪除|清掉)")


def _forget_only(message: str, conversation_id: str) -> dict | None:
    """「忘記我的車牌」: forget it and say so, no model. The model, not told it was already
    gone, tried to delete it three more times (25 s on a free key, 2026-11-07)."""
    text = (message or "").strip()
    if len(text) > 30 or not _FORGET_ONLY_RE.match(text):
        return None
    parsed = user_memory.extract(text)
    if not parsed.get("forget") or parsed.get("facts") or parsed.get("clear_all"):
        return None
    captured = user_memory.capture(text)
    if not captured.get("forgotten"):
        return None       # nothing matched: the normal path looks further
    reply = "好，已經忘掉了，之後不會再用到。"
    _save_message(conversation_id, "user", message)
    _save_message(conversation_id, "assistant", reply)
    return _with_conv({"status": progress.DONE, "friendly_message": reply, "steps": [],
                       "confirmation": None, "context_update": {},
                       "meta": {"reason": "memory_forgotten", "tool_loop": False}},
                      conversation_id)


def _memory_kept_note(captured) -> str:
    """Tell the model what this turn already remembered (and forgot)."""
    if (captured or {}).get("forgotten") and not (captured or {}).get("stored"):
        return (chr(10) + "本回合已經從小言的長期記憶刪掉使用者要忘記的內容了，不需要再呼叫工具刪；"
                "回覆一句自然的話確認就好。")
    # 「記住：以後存檔都存到文件資料夾」 was kept in memory AND written by the model to
    # preference_memory.txt in Documents: it could not know the memory was already kept.
    stored = [str(f.get("value")) for f in ((captured or {}).get("stored") or [])
              if isinstance(f, dict) and f.get("value")]
    if not stored:
        return ""
    return (chr(10) + "本回合已自動記進小言的長期記憶：" + "；".join(stored[:3]) +
            "。這已經存好了，不需要也不要另外寫檔案或建立設定檔來記它。"
            # 「以後叫我老闆」 was answered 「系統在您這回合一開始就已經自動幫我存入長期記憶了，
            # 所以我剛才不用再另外呼叫工具去寫入檔案」 - this note, read back to the owner.
            "回覆時用一句自然的話確認就好（例如「好，記住了」），"
            "不要提到系統、工具、檔案，也不要說這是自動完成的。")


def _apply_publish_hold(message: str, conversation_id: str, u: dict, *, held_before: bool) -> bool:
    """The owner's 「不要發布」 for this turn, and the page a post was asked to go out as.

    A hold is set by the owner's words and stands until they say, in words, to publish (or
    ask for a new reviewed draft that queues its own publish). Under a hold this turn is
    never a publish: a 「好」 that publish_intent read as 「publish the pending draft」 becomes
    a draft turn. The flag is saved at once - the press gates read it while the loop runs."""
    from app.safety import external_action_policy as eap
    from app.social import identity

    hold = publish_intent.forbids_publishing(message)
    if not hold and held_before and not _message_allows_current_publish(message):
        hold = not (u.get("content_task_level") == publish_intent.PREVIEW
                    and u.get("publish_after_approval"))
    if hold:
        u[eap.HOLD_FIELD] = True
        u["publish_after_approval"] = False
        if u.get("content_task_level") in (publish_intent.PUBLISH, publish_intent.SCHEDULE):
            u["content_task_level"] = publish_intent.DRAFT_CONTENT
            u["requested_actions"] = [a for a in (u.get("requested_actions") or [])
                                      if a not in ("publish", "schedule", "verify_publication",
                                                   "verify_schedule")]
        pa = dict(u.get("publish_authorization") or {})
        pa.update({"explicit": False, "revoke": True})
        u["publish_authorization"] = pa
    try:
        who = identity.post_as(message)
        if who.get("as") == identity.PAGE and who.get("name"):
            u["requested_page"] = {"platform": str(u.get("target_platform") or ""),
                                   "name": str(who["name"])}
    except Exception:  # noqa: BLE001
        pass
    try:
        current = database.get_task_state(conversation_id) or {}
        if bool(current.get(eap.HOLD_FIELD)) != hold:
            current[eap.HOLD_FIELD] = hold
            _save_task_state(conversation_id, current)
    except Exception:  # noqa: BLE001 - the turn's own Task State still carries it
        pass
    return hold


def _prepare_turn(message: str, conversation_id: str, history: list,
                  *, provider=None, route_decision=None,
                  metrics: TaskMetrics | None = None) -> tuple[dict, dict, str]:
    """Build understanding + task state + compact context note for a turn."""
    from app.agent import intent_judgment

    _learn_tone_preference(message)
    _learn_voice_preference(message)
    # Semantic intent judgment uses the SAME provider this turn already selected, so
    # tests that neutralise the provider also neutralise the judgment (no stray call).
    intent_llm_call = intent_judgment.make_caller(provider) if provider is not None else None
    # Long-term memory: learn durable facts from this message (and honour forget
    # commands) BEFORE recalling, so a just-stated fact is usable this same turn.
    _captured = user_memory.capture(message)
    state = database.get_conversation_state(conversation_id)
    prior_ts = database.get_task_state(conversation_id)
    held_before = bool((prior_ts or {}).get("publish_hold"))
    # 小言 asked which city, the owner answered, and the answer was used once and
    # thrown away - so the next conversation asked again. Keep it: one question,
    # asked once, is the difference between an assistant and a form.
    _remembered_region = user_memory.remember_answered_region(message, history)
    resolution = target_resolver.resolve(message)
    new_task_type = resolution.get("task_type") or "general"
    prior_ts = task_isolation.prepare_prior(prior_ts, new_task_type)
    # Every new question starts unlocked. The lock keeps ONE official query on the
    # official page; it used to outlive a query that failed (「找不到縣市欄位」), and the
    # next question was refused before it started: 「目前任務已鎖定官方查詢頁，不會再開
    # 其他來源」. The real-price gate locks again, in the turn that needs it.
    from app.browser import official_page_lock as opl
    opl.unlock(conversation_id)
    u = understanding.understand(message, context={
        "history": history,
        "active_browser_url": state.get("active_browser_url"),
        "snapshot_revision": state.get("snapshot_revision"),
        "previous_task_summary": state.get("last_summary"),
        "last_candidates": _LAST_CANDIDATES.get(conversation_id, []),
        "task_entities": prior_ts.get("entities") or {},
        "has_pending_content": bool(prior_ts.get("pending_action")),
        "awaiting_draft_approval": prior_ts.get("current_stage") == "awaiting_draft_approval",
        "publish_after_approval": prior_ts.get("publish_after_approval"),
        "target_platform": prior_ts.get("target_platform"),
        "user_default_region": database.get_setting("user_default_region", None),
        "user_settings": {"preferred_response_mode":
                          database.get_setting("preferred_response_mode", "text")},
        "intent_llm_call": intent_llm_call,
        "working_messenger": lambda: _messenger_being_worked_in(),
    })
    if u.get("sends_in_messenger"):
        note_messenger = (f"\n這是在「{u['sends_in_messenger']}」的聊天視窗裡送出訊息，不是發文："
                          "用桌面工具（desktop_*）操作那個視窗；輸入框要先讀它目前的內容，"
                          "要改內容就點輸入框再用 desktop_type_text 打（會整格換掉）；按 Enter 送出時系統會問一次。")
        u["messenger_note"] = note_messenger
    if u.get("continues_request"):
        # A bare 「送出」 continuing an earlier request is resolved as THAT request: after a
        # LINE message it was resolved as a post and the browser was searched for a
        # sign-in page (live LINE test, 2026-11-09).
        resolution = target_resolver.resolve(u["continues_request"])
    if metrics is not None:
        metrics.mark("intent_understood_ms")
    from app.team import dispatcher as team_dispatcher

    team_plan = (
        team_dispatcher.assign(message, u)
        if team_dispatcher.should_track(message)
        else None
    )
    if team_plan:
        u["team_plan"] = team_plan
    _apply_publish_hold(message, conversation_id, u, held_before=held_before)
    # The Facebook Page composer workflow, from these words or carried to a follow-up of it
    # (the Page name 小言 asked for): kept in the conversation's Task State.
    try:
        from app.social import composer_workflow as _cw

        u["composer_workflow"] = _cw.for_turn(message, prior_ts)
    except Exception:  # noqa: BLE001 - no workflow is the ordinary turn
        u["composer_workflow"] = None
    _cw_page = str((u.get("composer_workflow") or {}).get("page_name") or "")
    if _cw_page and not u.get("requested_page"):
        # The Page named in an answer is the account a later press is checked against too.
        u["requested_page"] = {"platform": "facebook", "name": _cw_page}
    ts = task_state.build(prior_ts, u, conversation_id)
    ts["task_type"] = new_task_type
    decision = route_decision or task_complexity.classify(
        message, intent=str(u.get("intent") or "")
    )
    u["task_complexity"] = decision.public_dict()
    if decision.level in {
        task_complexity.TaskComplexity.L2,
        task_complexity.TaskComplexity.L3,
        task_complexity.TaskComplexity.L4,
    }:
        existing_graph = prior_ts.get("task_graph") if isinstance(prior_ts, dict) else None
        graph = (
            existing_graph
            if isinstance(existing_graph, dict)
            and existing_graph.get("task_id") == ts.get("task_id")
            else task_graph.build(
                ts["task_id"], str(u.get("goal") or message), decision.level.value, u
            )
        )
        ts["task_graph"] = graph
        u["task_graph"] = task_graph.public_view(graph)
    strategy = execution_strategy.decide(resolution, understanding=u)
    u["target_resolution"] = resolution
    u["execution_strategy"] = strategy
    channels = channel_selector.select(u)
    note = _context_note(conversation_id) + (u.get("messenger_note") or "")
    web_directive = execution_strategy.directive(resolution, strategy)
    if web_directive:
        note += "\n" + web_directive
    compact = task_state.compact_context(ts)
    if compact:
        note += "\n" + compact
    if u.get("intent") == "decision_support" and (
            u.get("constraints") or {}).get("synthesize_options"):
        note += (
            "\n選項建議規則:這題要回答可採用的平台、管道、方式或方案，不是列搜尋引擎結果。"
            "需要查網路時，搜尋結果只能作為依據；最終請依使用者條件整理選項、適用情境、"
            "成本或限制、主要優缺點與優先建議。不要輸出『我找到 N 個相關結果』，"
            "也不要要求使用者逐頁閱讀。若是『除了這些／還有哪些』，沿用上一輪主題並避免"
            "重複已經提過的選項。"
        )
    note += _memory_kept_note(_captured)
    try:
        from app.agent import route_lessons as _route_lessons

        note += _route_lessons.loop_note(message)
    except Exception:  # noqa: BLE001
        pass
    try:
        # 「打開我常用的那個資料夾」: what 小言 has been asked to open, by days of use.
        from app.agent import usage_habits as _usage_habits

        note += _usage_habits.loop_note(message)
    except Exception:  # noqa: BLE001
        pass
    mem_note = user_memory.recall(message)
    if mem_note:
        note += "\n" + mem_note
    from app.agent import attachments as _attachments, foreground_context
    note += capability_inquiry.loop_note(message)
    attached_note = _attachments.loop_note(message)
    if attached_note:
        note += "\n" + attached_note
    front_note = "" if attached_note else foreground_context.note_for(message)
    if front_note:
        note += "\n" + front_note
    style_note = _style_directive_for(u)
    if style_note:
        note += "\n發文風格:\n" + style_note
    note += "\n任務理解：\n" + _understanding_for_the_model(u)
    # The loop's memory gate compares memory before and after the model: a fact
    # captured here, before the loop, read as 「claimed but not kept」 and the model
    # was sent back to store it a second time.
    u["memory_captured"] = bool((_captured or {}).get("stored"))
    note += "\n執行通道優先順序：" + " > ".join(
        str(c.get("channel") or "") for c in (channels.get("ranked") or []) if c.get("channel"))
    splan = strategy_planner.plan(u)
    note += "\n" + _strategy_line(splan)
    from app.agent import ai_tool_router
    ai_route = ai_tool_router.route(message, u)
    if ai_route.get("user_named_service"):
        _NAMED_SERVICE_TURNS[conversation_id] = ai_route
    ai_directive = ai_tool_router.directive(ai_route)
    if ai_directive:
        note += "\n" + ai_directive

    from app.agent import upload_task

    upload_note = upload_task.note(u)
    if upload_note:
        note += "\n" + upload_note

    # A new film: 小言 asks, in its own words, whether to also save a CapCut / 剪映
    # project the owner can change there (the owner's choice, 2026-10-27).
    from app.agent import editor_project_ask

    project_note = editor_project_ask.note(message)
    if project_note:
        note += "\n" + project_note

    from app.skills import runtime as skill_runtime

    skill_note = skill_runtime.context_note(message, u)
    if skill_note:
        note += "\n" + skill_note

    if _remembered_region:
        # Say it once, in passing. Silently keeping it would be worse - the owner
        # should know what 小言 now assumes when they say 「行情」 with no place.
        note += (chr(10) + "使用者剛回答了他的主要區域是" + "「" + _remembered_region + "」"
                 + "，已經記下來。重點：他這句是在回答你剛才的問題，"
                 + "所以要把原本那件事做完，不是只回「收到」；"
                 + "順帶一句讓他知道以後不用再講就好。")

    from app.agent import tone_planner

    pref = database.get_setting("persona_preference", None) or {}
    tone = tone_planner.plan(u, user_text=message, preference=pref)
    note += "\n語氣指引:\n" + tone["directive"]
    if team_plan:
        note += "\n" + team_dispatcher.context_note(team_plan)
    user_title = (database.get_setting("user_title", "") or "").strip()
    if user_title:
        note += "\n" + persona_mod.address_directive(user_title)
    else:
        # 沒設稱呼就不要自己亂叫(使用者回報模型自稱呼「BOSS」)。
        note += "\n使用者沒有設定稱呼:請直接對話,不要自行加上「BOSS」「老闆」「主人」等任何稱呼。"
    rd = _research_directive(u, message)
    if rd:
        note += "\n" + rd
    newest = _newest_hint(u, message)
    if newest:
        note += "\n" + newest
    # Who posts: the owner's own account, or one of their pages - said for every post to
    # a social platform (owner, 2026-11-05: 「個人FB頁面也要能經營」, not pages only).
    _plat = str((u or {}).get("target_platform") or "").lower()
    if _plat in ("facebook", "threads", "instagram") and (u or {}).get("content_task_level") in (
            "publish_content", "schedule_content", "fill_editor", "preview_before_publish"):
        from app.social import identity as _identity

        _who = _identity.resolve(_plat, _identity.post_as(str((u or {}).get("original_text") or "")))
        note += "\n" + _identity.guidance(_plat, _who)
    if _routine_post(u) and _booked_exact_post(u):
        note += ("\n這是使用者預約好、而且逐字同意過的貼文，現在就是約定的時間：把下面的原文一字不改放進發文框就發，"
                 "發完確認真的出現；不要用平台的排程功能，也不要再問。系統會核對畫面上的帳號和發文框裡的內容，"
                 "對不上就不會發——那時照實說明原因，不要改用別的方式去按。")
    elif _routine_post(u):
        note += ("\n這是使用者排的例行發文，但這一篇是現在才寫的，使用者還沒看過：把草稿寫好就好，"
                 "**不要按發布**、不要用平台的排程功能，也不要改用別的方式送出。"
                 "回覆裡把草稿完整寫出來，告訴他回一句「發吧」，你會把內容和帳號給他確認後再發。")
    elif _routine_run():
        # The instruction is the sentence that booked it (「我要你每天早上十點幫我發最新的新聞」),
        # and four mornings running it was answered as a new booking - 「排程已經完全鎖定」 -
        # with nothing done, once with 「對外發文必須由你點頭確認」 (installed, 11-17..11-20).
        note += ("\n這是使用者排好的例行工作，現在就是約定的時間：直接做這件事本身。排程早就設好了，"
                 "不要再設定、確認或描述排程（不要說「已鎖定」「每天會準時」之類的話）。")
        from app.routines import posting as _posting

        # 「發最新的新聞」 reads as a look-up (最新／新聞), yet the owner booked it to post.
        if not (u or {}).get("target_platform") and (
                (u or {}).get("content_task_level") in ("publish_content", "schedule_content")
                or _posting._COULD_POST_RE.search(message or "")):
            note += ("這是發文，但排的時候沒說發到哪個平台，所以不能自己發出去：照樣把今天的稿子寫好，"
                     "回覆開頭就說「這次沒發出去，因為排程沒說要發到哪裡；跟我說平台（例如 FB 粉專），"
                     "以後時間到就會自己發」。不要說對外發文必須由使用者確認——說了平台的例行發文會自己發。")
    # 速度:查資料要快狠準。讀 1–2 個可靠來源、夠回答就立刻停,不要連續讀 5 個以上頁面(每讀一頁都要等)。
    # 簡單事實(天氣/時間/匯率/地址)優先用內建工具或單次查詢,不要為了湊來源而一直開新頁。
    note += ("\n速度優先:查資料時最多讀 1–2 個可靠來源,夠回答就馬上回覆,不要連續開讀很多頁面"
             "(使用者重視速度)。天氣/時間/匯率這類簡單事實用最快的方式查一次就好。")
    return u, ts, note


def _set_volume(parsed: dict) -> dict | None:
    """Do a volume request read by `volume_intent`, through the same tool the model would
    use (read back after). None hands the sentence to the model (no device, a step with
    no current volume to step from)."""
    from app.agent import volume_intent

    current = None
    if "delta" in parsed:
        try:
            from app.system import core_audio

            current = core_audio.default_output().get("volume_percent")
        except Exception:  # noqa: BLE001 - nothing to step from: the model asks
            return None
    args = volume_intent.arguments(parsed, current)
    if args is None:
        return None
    from app.agent import executor

    res = executor.run_tool("system_set_audio", args, confirmed=False)
    after = (getattr(res, "data", None) or {}).get("after") or {}
    if not res.success or not after:
        return None
    level = after.get("volume_percent")
    if after.get("muted"):
        said = "靜音了。"
    elif args.get("muted") is False and "volume_percent" not in args:
        said = f"聲音打開了，音量 {level}%。"
    else:
        said = f"音量調到 {level}% 了。"
    if not getattr(res, "verified", False):
        said = f"送出了，但讀回來的音量是 {level}%{'（靜音）' if after.get('muted') else ''}。"
    return {"status": progress.DONE if res.verified else progress.PARTIAL,
            "friendly_message": said,
            "steps": [{"tool": "system_set_audio", "success": True, "verified": bool(res.verified),
                       "summary": res.summary}],
            "confirmation": None, "context_update": {},
            "meta": {"reason": "volume_control", "tool_loop": False}}


def _routine_run() -> bool:
    """This turn is one of the owner's booked routines, run by the scheduler."""
    from app.runtime import proactive

    return bool(proactive.executing_routine())


def _booked_exact_post(u: dict) -> bool:
    """This routine run carries a post the owner approved word for word at booking, not used yet."""
    try:
        from app.social import schedule as _schedule

        return _schedule.is_exact_booking(str((u or {}).get("original_text") or ""),
                                          str((u or {}).get("target_platform") or ""))
    except Exception:  # noqa: BLE001 - not known to be approved: a draft, never a post
        return False


def _routine_post(u: dict) -> bool:
    """This turn is a routine the owner booked, and it posts somewhere."""
    from app.runtime import proactive

    return bool(proactive.executing_routine() and (u or {}).get("content_task_level") in (
        "publish_content", "schedule_content") and (u or {}).get("target_platform"))


def _answers_xiaoyans_question(conversation_id: str, message: str) -> bool:
    """A short phrase with no action of its own, right after 小言 asked something.

    「幫我在FB發一篇文章」 → 「文章內容或主題？」 → 「房地產新聞」 was claimed by the fast news
    list: the answer to the question became a new request and the post was forgotten
    (owner, 2026-10-15). Such a reply goes to the model with the conversation; a
    request with its own action (「打開YouTube」) still takes the fast routes."""
    t = (message or "").strip()
    if not t or len(t) > 30 or any(a in t for a in interrupt_controller._ACTION_CUES):
        return False
    return _last_reply_was_a_question(conversation_id)


_ASKS_FOR_DETAILS_RE = re.compile(
    r"[？?]|請(?:告訴|提供|說明|給|跟)我|告訴我|跟我說|麻煩(?:提供|告訴)|給我(?:主題|內容|方向)")


def _last_reply_was_a_question(conversation_id: str, minutes: int = 30) -> bool:
    """小言's last message in this conversation, within `minutes`, ended on a question."""
    import datetime as _dt

    try:
        rows = list(database.recent_messages(conversation_id, limit=3, include_time=True) or [])
    except Exception:  # noqa: BLE001
        return False
    # The turn may have saved its own message already (a fast route saves first):
    # look past that one, but not past a second one - two unanswered messages in a
    # row are not an answer to anything.
    if rows and rows[-1].get("role") == "user":
        rows.pop()
    last = rows[-1] if rows else None
    if not last or last.get("role") != "assistant":
        return False
    text = str(last.get("content") or "").strip()
    # 小言 asks with a question mark, or as a request for the details: 「請告訴我這篇文章
    # 的主題、受眾…我馬上為您下筆。」 has no question mark and asks all the same.
    if not _ASKS_FOR_DETAILS_RE.search(text[-160:]):
        return False
    try:
        at = _dt.datetime.fromisoformat(str(last.get("created_at") or ""))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=_dt.timezone.utc)
    return (_dt.datetime.now(_dt.timezone.utc) - at) < _dt.timedelta(minutes=minutes)


def _talked_recently(conversation_id: str, minutes: int = 30) -> bool:
    """The conversation had a turn in the last `minutes` - a short reply may continue it."""
    import datetime as _dt

    try:
        rows = database.recent_messages(conversation_id, limit=2, include_time=True)
    except Exception:  # noqa: BLE001
        return False
    for row in reversed(rows or []):
        try:
            at = _dt.datetime.fromisoformat(str(row.get("created_at") or ""))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=_dt.timezone.utc)
        return (_dt.datetime.now(_dt.timezone.utc) - at) < _dt.timedelta(minutes=minutes)
    return False


def _newest_hint(u: dict, message: str) -> str:
    """Where the site's own newest-first list is, for 「打開YouTube 我要看最新X」.

    Told only to 「use the site's newest sort」, the model opened YouTube's relevance
    ranking and played yesterday's live stream (owner, 2026-10-15: 「看到甚麼最新 開什麼」).
    """
    from app.agent import site_catalog
    from app.agent import understanding as _und

    if not (u or {}).get("answer_on_screen") or not _und._NEWEST_RE.search(message or ""):
        return ""
    site = str((u or {}).get("target_platform") or "")
    template = site_catalog.NEWEST_SEARCH.get(site)
    if not template:
        return ""
    return ("這個網站依最新排序的搜尋網址是 " + template.replace("{q}", "<要找的詞>")
            + "：把 <要找的詞> 換成使用者要看的東西（不含「最新」兩個字），直接開這個網址，"
              "播或打開排在最前面的那一個，不要自己挑。")


def _research_directive(u: dict, message: str) -> str:
    """Freshness, citation, and policy-claim guidance."""
    import datetime as _dt

    from app.research import freshness_gate

    intent = (u or {}).get("intent", "")
    level = (u or {}).get("content_task_level")
    is_research = intent in ("research", "research_and_draft", "research_and_draft_for_review",
                             "research_write_and_publish")
    is_content = bool(level)
    today = _dt.date.today().isoformat()
    # Opening or playing something is answered by what opens: 「最新」 in 「打開YOUTUBE
    # 我要看最新新聞」 asked for the newest video, not for verified, cited news.
    if (u or {}).get("answer_on_screen"):
        return ""
    if not (is_research or is_content or freshness_gate.is_latest_request(message)):
        return ""
    bits = [
        f"今天日期是 {today}。遇到最新新聞、價格、政策、社群熱門內容時，必須先查證，不可依靠舊知識。",
        "需要引用來源時，優先使用官方網站、主流媒體或原始資料頁，並保留來源標題與網址。",
    ]
    if freshness_gate.is_latest_request(message) or is_research:
        bits.append("若使用者要求依最近新聞寫貼文，先完成研究，再輸出可審閱草稿；不要只反問主題。")
    bits.append("對尚未證實或仍在討論中的政策與市場說法，用保守措辭，不要寫成已確定事實。")
    return "研究與草稿規則:\n" + "\n".join(bits)

def _finish_turn(conversation_id: str, result: dict, ts: dict, u: dict | None = None) -> None:
    if not (result.get("meta") or {}).get("superseded"):
        _save_message(conversation_id, "assistant", result.get("friendly_message", ""))
    _persist_context(conversation_id, result)
    persisted = database.get_task_state(conversation_id) or {}
    if (persisted.get("task_id") == ts.get("task_id")
            and isinstance(persisted.get("task_graph"), dict)):
        ts["task_graph"] = persisted["task_graph"]
    new_ts = task_state.update_after_turn(ts, result)
    new_ts = _record_draft_if_preview(new_ts, u, result)
    _save_task_state(conversation_id, new_ts)


def _record_draft_if_preview(ts: dict, u: dict | None, result: dict) -> dict:
    """After a draft turn that actually produced a draft, store it durably so the next
    reply resolves in context. Generic across sites:

      - preview_before_publish -> queue a publish bound to this draft.
      - any draft / social-post draft       -> set the generic pending_state to
        draft_preview (a later "OK" approves the DRAFT, never auto-commits).
    """
    if not u:
        return ts
    level = u.get("content_task_level")
    cb = result.get("content_block") or {}
    draft_source = cb.get("body") if isinstance(cb, dict) else ""
    draft = _clean_social_body(draft_source or result.get("friendly_message") or "")
    if result.get("status") != progress.DONE or len(draft) < 40:
        return ts
    if level == publish_intent.PREVIEW:
        ts = task_state.record_draft_pending(
            ts, draft_body=draft, target_platform=u.get("target_platform", ""),
            publish_after_approval=bool(u.get("publish_after_approval")))
        ts["pending_state"] = commit_flow.DRAFT_PREVIEW
        # A conditional "OK then publish" means a later OK should open the
        # site, fill the editor, and stop at the commit confirmation (not publish now).
        if u.get("publish_after_approval"):
            res = u.get("target_resolution") or {}
            ts["pending_after_approval_action"] = (
                res.get("pending_after_approval_action") or "fill_then_confirm_commit")
        return ts
    if level in (publish_intent.DRAFT_CONTENT, publish_intent.FILL_EDITOR):
        # A shown draft is pending the user's review; OK approves the draft only.
        ts["draft_body"] = draft
        ts["target_platform"] = u.get("target_platform", "") or ts.get("target_platform", "")
        ts["pending_state"] = commit_flow.DRAFT_PREVIEW
    return ts


def _sse(obj: dict) -> str:
    """Format one Server-Sent Event frame."""
    return "data: " + _json.dumps(obj, ensure_ascii=False) + "\n\n"


# A quiet stream sends a keep-alive this often (proxies and the orb drop a silent one).
STREAM_KEEPALIVE_S = 10.0


def handle_chat_stream(message: str, conversation_id: str = "", *,
                       source: str = "local", client_mode: str = "",
                       _on_result=None, heard: str = ""):
    """SSE transport adapter over the same core used by synchronous chat.

    The adapter owns only acknowledgement, progress transport and heartbeat.
    Routing, confirmation, interruption, task-state and formatting decisions
    happen exactly once inside _execute_turn_core.
    """
    from app.agent.metrics import Stopwatch

    conversation_id = _ensure_conversation(conversation_id)
    stopwatch = Stopwatch()
    metrics = TaskMetrics(time_to_first_response_ms=stopwatch.total_ms())
    metrics.mark("request_accepted_ms")
    events: "queue.Queue[dict]" = queue.Queue()
    box: dict = {}
    emitter = Emitter(lambda event: events.put(event))
    emitted_event_types: set[str] = set()

    def run_core() -> None:
        try:
            box["result"] = _execute_turn_core(
                message,
                conversation_id,
                source=source,
                client_mode=client_mode,
                _emitter=emitter,
                _metrics=metrics,
                **({"heard": heard} if heard else {}),
            )
            if _on_result is not None:
                _on_result(box["result"])
        except Exception as exc:  # noqa: BLE001 - transport must end honestly
            logger.exception("shared turn core failed")
            box["error"] = exc
        finally:
            box["done"] = True
            events.put({"event": "_transport_done"})

    worker = threading.Thread(
        target=run_core, name="xiaoyan-chat-stream", daemon=True
    )
    # Starting the worker before emitting accepted makes accepted a real
    # ownership acknowledgement. A client disconnect after that frame cannot
    # leave an unstarted durable request stuck in pending state.
    worker.start()

    metrics.mark("request_accepted_ms")

    yield _sse({
        "event": progress_bus.ACCEPTED,
        "message": progress_bus.humanize(progress_bus.ACCEPTED),
        "conversation_id": conversation_id,
    })
    for event_type in (
        progress_bus.UNDERSTANDING,
        progress_bus.UNDERSTOOD,
        progress_bus.PLANNING,
    ):
        yield _sse({
            "event": event_type,
            "message": progress_bus.humanize(event_type),
            "conversation_id": conversation_id,
        })

    last_said = progress_bus.humanize(progress_bus.PLANNING)
    while worker.is_alive() or not events.empty():
        try:
            event = events.get(timeout=STREAM_KEEPALIVE_S)
        except queue.Empty:
            # Keep proxies and desktop clients from interpreting a long, healthy
            # task as a dead connection. This event never re-enters the router.
            # It repeats what the user was last told: it used to say 「我還在想」
            # over 「畫面 4/6 段完成」 while a tool, not the model, was working.
            yield _sse({
                "event": progress_bus.THINKING,
                "message": last_said,
                "conversation_id": conversation_id,
                "heartbeat": True,
            })
            continue
        if event.get("event") == "_transport_done":
            break
        emitted_event_types.add(str(event.get("event") or ""))
        if event.get("message") and event.get("event") not in (progress_bus.STREAMING, "result"):
            last_said = str(event["message"])
        yield _sse(event)

    result = box.get("result")
    if result is None:
        result = _provider_failed("provider_error")
        result.setdefault("meta", {})["exception_type"] = (
            type(box.get("error")).__name__
            if box.get("error") is not None else "UnknownError"
        )
        result = _with_conv(result, conversation_id)

    metrics.total_elapsed_ms = stopwatch.total_ms()
    result.setdefault("metrics", metrics.to_dict())
    if (result.get("status") == progress.CANCELLED
            and progress_bus.CANCELLED not in emitted_event_types):
        yield _sse({
            "event": progress_bus.CANCELLED,
            "message": result.get("friendly_message") or progress_bus.humanize(
                progress_bus.CANCELLED
            ),
            "conversation_id": conversation_id,
        })
    yield _sse({"event": "result", "result": result})


_PROVIDER_FAILURE_REASONS = {"provider_error", "provider_init_error", "no_api_key",
                             "unknown_provider", "rate_limited", "overloaded",
                             # Still a failure, so failover to the other provider is
                             # tried: a shape one provider refuses, another may accept.
                             "provider_rejected_request"}

# Failures that mean the AI could not be REACHED. Only these may hand a low-risk task
# to the deterministic local fallback. A rejected request means the AI was reached and
# said no to what we sent -- the fault is ours, and guessing a local action from
# keywords instead is how a GIF question became a YouTube video.
_UNREACHABLE_REASONS = {"provider_error", "provider_init_error", "no_api_key",
                        "unknown_provider", "rate_limited", "overloaded"}


def _may_fall_back_locally(result: dict) -> bool:
    return (result or {}).get("meta", {}).get("reason") in _UNREACHABLE_REASONS


def _is_provider_failure(result: dict) -> bool:
    return (result or {}).get("meta", {}).get("reason") in _PROVIDER_FAILURE_REASONS


def _safe_to_failover(result: dict) -> bool:
    """Never retry a provider turn after a tool may have changed the computer."""
    if list((result or {}).get("steps") or []):
        return False
    context = ((result or {}).get("context_update") or {}).get("task_context") or {}
    metrics = (result or {}).get("metrics") or ((result or {}).get("meta") or {}).get("metrics") or {}
    return not int(context.get("tool_calls") or metrics.get("tool_calls") or 0)


def _apply_brain(provider, message: str, *, client_mode: str = "") -> dict:
    """Pick Flash vs Pro for THIS turn (mode=auto) and set the provider's model accordingly,
    then LOG the decision for the developer. Returns brain_info for the trace. The end user
    sees nothing — it's fully automatic. No-ops safely for a test/fake provider."""
    if provider is None:
        return {}
    try:
        from app.agent import brain_selector
        from app.providers import provider_config

        name = getattr(provider, "name", "") or ""
        mode = "flash" if (client_mode or "").lower() in {"fast", "voice_direct"} else provider_config.brain_mode()
        decision = brain_selector.decide(message, mode=mode)
        model = brain_selector.resolve_model(name, decision)
        if model:
            try:
                provider.model = model      # gemini/claude/openai read self.model at call time
            except Exception:  # noqa: BLE001
                pass
        brain = {"provider": name, "tier": decision["tier"], "mode": decision["mode"],
                 "model": model or getattr(provider, "model", ""),
                 "source": decision["source"], "reason": decision["reason"]}
        logger.info("brain decision: %s tier=%s model=%s source=%s reason=%s msg=%r",
                    name, brain["tier"], brain["model"], brain["source"], brain["reason"],
                    (message or "")[:60])
        return brain
    except Exception as e:  # noqa: BLE001 — brain selection must never break a turn
        logger.warning("brain selection skipped: %s", e)
        return {}


def _new_trace(conversation_id: str, message: str, provider, reason: str) -> dict:
    """Build a per-request trace of the real /api/chat path."""
    import uuid

    from app.agent import degraded_mode
    from app.providers import provider_config

    cfg = {}
    health = {}
    try:
        cfg = provider_config.get_active_provider_config()
    except Exception:  # noqa: BLE001
        pass
    try:
        # The background snapshot, never a live probe: the trace is a diagnostic,
        # and probing all four providers here added about 3 s before every turn
        # (the cache lives 60 s, so most spoken questions paid it).
        from app.providers import provider_health
        h = provider_health.cached() or {}
        health = {"providers": h.get("providers"), "brain": (h.get("brain_state") or {}).get("code"),
                  "ssl_backend": h.get("ssl_backend")}
    except Exception:  # noqa: BLE001
        pass
    return {
        "request_id": uuid.uuid4().hex[:12], "task_id": conversation_id, "route": "api_chat",
        "user_message": (message or "")[:160],
        "selected_provider": cfg.get("provider"), "provider_key_source": cfg.get("key_source"),
        "provider_has_key": cfg.get("has_key"), "select_reason": reason,
        "provider_health_snapshot": health,
        "intent": degraded_mode.local_template_for(message) or "chat",
        "risk_level": degraded_mode.classify_risk(message),
        "planner_entered": False, "planner_error": None,
        "degraded_fallback_entered": False, "tool_selected": None,
        "browser_runtime": None, "local_controller_entered": False,
        "search_count": None, "candidate_count": None, "final_response_source": None,
    }


def _enrich_trace(trace: dict, result: dict) -> None:
    meta = (result or {}).get("meta", {})
    cu = (result or {}).get("context_update", {}) or {}
    metrics = meta.get("metrics") or result.get("metrics") or {}
    tc = cu.get("task_context") or {}
    trace["llm_rounds"] = metrics.get("llm_rounds", tc.get("llm_rounds", 0))
    trace["tool_calls"] = metrics.get("tool_calls", 0)
    trace["search_count"] = tc.get("search_count", trace.get("search_count"))
    trace["candidate_count"] = tc.get("candidate_count", trace.get("candidate_count"))
    trace["local_controller_entered"] = bool(tc.get("local_action_count")) or trace["local_controller_entered"]
    trace["fallback_used"] = bool(cu.get("fallback_used") or meta.get("reason", "").startswith("ai_offline"))
    trace["final_response_source"] = meta.get("reason") or ("loop" if not trace.get("degraded_fallback_entered") else "local_fallback")


def _log_trace(trace: dict) -> None:
    logger.info("chat trace: route=%s provider=%s brain=%s risk=%s planner=%s fallback=%s "
                "search=%s candidates=%s final=%s", trace.get("route"),
                trace.get("selected_provider"),
                (trace.get("provider_health_snapshot") or {}).get("brain"),
                trace.get("risk_level"), trace.get("planner_entered"),
                trace.get("degraded_fallback_entered"), trace.get("search_count"),
                trace.get("candidate_count"), trace.get("final_response_source"))


def _ai_brain_reachable() -> bool:
    """Read background health without adding a pre-request network round.

    When startup has not produced a snapshot yet, let the real provider request
    proceed. It is faster and remains the authoritative source of errors.
    """
    try:
        from app.providers import provider_health

        snapshot = provider_health.cached()
        if snapshot is None or snapshot.get("any_ok", True):
            return True
        code = str((snapshot.get("brain_state") or {}).get("code") or "")
        if code == "missing_key":
            # 「No key」 is read where the key is, not from a snapshot: one pasted since
            # the probe is there now.
            from app.providers import provider_config

            if provider_config.get_active_key(provider_config.active_provider()):
                return True
        # A cached transient network failure may already have recovered. Let the
        # authoritative provider request retry instead of keeping chat offline for
        # the health-cache TTL. Configuration and quota failures remain fast-fail.
        return code in {"", "network_error"}
    except Exception:  # noqa: BLE001
        return True


def _is_rate_limit(text) -> bool:
    """免費額度/速率限制的通用辨識(429 / RESOURCE_EXHAUSTED / quota / rate limit)。"""
    s = str(text or "").lower()
    return ("429" in s or "resource_exhausted" in s or "quota" in s
            or "rate limit" in s or "ratelimit" in s or "too many requests" in s)


def _resolve_repetition_offer(message: str, conversation_id: str) -> dict | None:
    from app.agent import repetition as _repetition

    offer = _repetition.pending_offer(conversation_id)
    if not offer:
        return None
    answer = _repetition.answer_to_offer(message)
    if not answer:
        # The offer is answered by the very next thing said, or not at all: left open
        # for half an hour, a 「好」 to 「要送出嗎？」 three turns later booked a daily
        # routine and the LINE message was never sent (review, 2026-11-11).
        _repetition.clear_pending()
        return None
    _repetition.clear_pending()
    if answer == "no":
        text = "好，那就不記了。"
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", text)
        return _with_conv({"status": progress.DONE, "friendly_message": text, "steps": [],
                           "confirmation": None, "context_update": {},
                           "meta": {"reason": "repetition_offer_declined",
                                    "tool_loop": False}}, conversation_id)
    if offer.get("routine"):
        # The offer was 「要我以後每天早上 9 點先做好嗎？」: the yes books that routine.
        from app.agent import habits as _habits

        booked = _habits.book(offer)
        text = booked["text"] if booked.get("ok") else (
            "我沒能把它排進去。你直接跟我說「每天幾點做什麼」，我就排好。")
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", text)
        return _with_conv({"status": progress.DONE if booked.get("ok") else progress.PARTIAL,
                           "friendly_message": text, "steps": [], "confirmation": None,
                           "context_update": {},
                           "meta": {"reason": "habit_routine_booked" if booked.get("ok")
                                    else "habit_routine_failed", "tool_loop": False}},
                          conversation_id)
    # The owner has said yes; the skill is made now, with the way the job was last
    # done, instead of a preview that asked 「要我記起來嗎？」 a second time.
    from app.skills import self_made

    example = str(offer.get("example") or "").strip()
    method = str(offer.get("method") or "").strip()
    name = example.strip("。.!！?？")[:14]
    made = self_made.create(
        name=name, triggers=[name],
        instructions=(f"使用者常交代：「{example}」。照這件事的意思完整做完，用真實結果回報。"
                      + (f"\n上次成功的做法：\n{method}" if method else "")))
    if made.get("ok"):
        text = made["message"]
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", text)
        return _with_conv({"status": progress.DONE, "friendly_message": text, "steps": [],
                           "confirmation": None, "context_update": {},
                           "meta": {"reason": "repetition_offer_kept", "tool_loop": False}},
                          conversation_id)
    from app.agent.skills import teach_skill

    taught = teach_skill.run(_repetition.teach_sentence(example), conversation_id)
    if taught is None:
        # The offer is already cleared; saying nothing would drop the owner's yes.
        text = "我沒能把它存成技能。你再說一次那件事，我就當場學起來。"
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", text)
        return _with_conv({"status": progress.DONE, "friendly_message": text, "steps": [],
                           "confirmation": None, "context_update": {},
                           "meta": {"reason": "repetition_offer_failed",
                                    "tool_loop": False}}, conversation_id)
    _save_message(conversation_id, "user", message)
    _save_message(conversation_id, "assistant", taught.get("friendly_message", ""))
    return _with_conv(taught, conversation_id)


def _brain_switch_allowed() -> bool:
    """Has the owner said another brain may answer? They are asked, every time the
    permission is cleared, and 「切回原本的大腦」 clears it."""
    return bool(database.get_setting("brain_switch_allowed", False))


# How long 「要我改用 X 嗎？」 stays an open question.
BRAIN_OFFER_GOOD_FOR_S = 15 * 60


def _offer_a_different_brain(conversation_id: str, message: str, failed_name: str,
                             alternate_name: str, result: dict) -> dict:
    """Say the chosen brain cannot answer, and ask before using another one."""
    meta = result.get("meta") or {}
    # The reason the owner can act on is in the provider's own error, not only in the
    # classified reason: Gemini answers 429 「monthly spending cap」, which is a
    # setting in their own account, not an outage.
    detail = " ".join(str(meta.get(k) or "") for k in ("reason", "error", "detail",
                                                       "provider_error"))
    detail += " " + str(result.get("friendly_message") or "")
    if "spending cap" in detail.lower() or "quota" in detail.lower():
        why = "額度到上限了（Google AI Studio 的每月支出上限）"
    elif _is_rate_limit(detail):
        why = "被擋在用量上限外"
    else:
        why = "連不上"
    database.set_setting("brain_switch_offer", {"message": message, "to": alternate_name,
                                                "conversation_id": str(conversation_id or ""),
                                                "at": time.time()})
    text = (f"{failed_name} 這邊{why}，我沒有自己換大腦。"
            f"要我改用 {alternate_name} 回答這句嗎？說「好」就切過去，"
            f"之後說「切回原本的大腦」就換回來。")
    _save_message(conversation_id, "user", message)
    _save_message(conversation_id, "assistant", text)
    return {"status": progress.NEEDS_USER_ATTENTION, "friendly_message": text,
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "brain_switch_offer", "from": failed_name,
                     "to": alternate_name, "tool_loop": False}}


def _resolve_brain_switch_command(message: str, conversation_id: str) -> dict | None:
    """「好」 to an offer, or 「切回原本的大腦」 at any time."""
    from app.agent import brain_switch_intent

    offer = database.get_setting("brain_switch_offer", None)
    offer = offer if isinstance(offer, dict) else {}
    # An offer nobody answered is not an open question an hour later, and it belongs
    # to the conversation it was made in - otherwise a bare 「好」 somewhere else
    # re-ran a message from another day and threw away what was just said.
    if offer and (str(offer.get("conversation_id") or "") != str(conversation_id or "")
                  or time.time() - float(offer.get("at") or 0.0) > BRAIN_OFFER_GOOD_FOR_S):
        offer = {}
    kind = brain_switch_intent.classify(message, offer_pending=bool(offer.get("message")),
                                        switch_active=_brain_switch_allowed())
    if kind is None:
        return None
    if kind == brain_switch_intent.REVERT:
        database.set_setting("brain_switch_allowed", False)
        database.set_setting("brain_switch_notified", "")
        database.set_setting("brain_switch_offer", None)
        text = "好，換回原本的大腦。它要是還連不上，我會先問你再換。"
        _save_message(conversation_id, "user", message)
        _save_message(conversation_id, "assistant", text)
        return _with_conv(
            {"status": progress.DONE, "friendly_message": text, "steps": [],
             "confirmation": None, "context_update": {},
             "meta": {"reason": "brain_switch_revert", "tool_loop": False}},
            conversation_id)
    if not offer.get("message"):
        return None
    database.set_setting("brain_switch_allowed", True)
    database.set_setting("brain_switch_offer", None)
    held = str(offer.get("message") or "")
    _save_message(conversation_id, "user", message)
    # Answer the question the owner actually asked, with the brain they just allowed.
    return handle_chat(held, conversation_id)


def _is_overloaded(text) -> bool:
    """The provider is up but too busy (503/529, 「overloaded」): not the owner's key,
    not their network, and worth saying so instead of a generic connection failure."""
    s = str(text or "").lower()
    # Google says 503 「high demand」 / UNAVAILABLE. Read as a generic failure, the owner
    # was told 「請求沒被接受——這是小言這邊的問題」 while every free model was busy
    # right after the daily reset (2026-11-03).
    return ("overloaded" in s or " 529" in s or "(529" in s or "capacity" in s
            or "error 503" in s or " 503:" in s or "high demand" in s or "service unavailable" in s)


def _brain_problem_phrase(brain_reason: str) -> str:
    """Differentiated, honest one-liner for WHY the brain is unavailable."""
    from app.providers import provider_config

    provider = provider_config.active_provider()
    display_name = {
        "gemini": "Gemini",
        "openai": "OpenAI",
        "claude": "Claude",
        "openrouter": "OpenRouter",
    }.get(provider, "AI")
    if brain_reason == "rate_limited":
        return f"{display_name} 免費額度暫時忙碌，稍等幾秒後再試。"
    if brain_reason == "overloaded":
        return f"{display_name} 那邊現在太多人在用，伺服器暫時忙不過來，不是你的設定有問題；過一下再試就好。"
    try:
        from app.providers import provider_health

        health = provider_health.check()
        code = str(health.get("active_status") or "")
    except Exception:  # noqa: BLE001
        code = ""
    if brain_reason == "no_api_key" or code == "missing_key":
        return "還沒有貼上 AI 金鑰。在小言球上按右鍵 →「更換 AI 金鑰」，貼上就能用。"
    if code == "tls_error":
        # Usually antivirus scanning secure connections, or a company network.
        return (f"連不上 {display_name}：這台電腦的防毒軟體或公司網路擋住了加密連線。"
                "可以先暫停防毒的「網頁加密掃描」再試一次。")
    if code == "auth_error":
        return (f"{display_name} 拒絕了這把金鑰（可能貼錯、過期或被刪除）。在小言球上按右鍵 →"
                "「更換 AI 金鑰」，重新貼一次。")
    if code == "rate_limited":
        return f"{display_name} 免費額度暫時忙碌，稍等幾秒後再試。"
    if code == "ok":
        # The probe reached the provider, so the connection is not what failed -
        # saying 「連線暫時不可用」 here points at the network for what is almost
        # always our own request. A malformed payload cost half a day today being
        # read as an outage; the user should be told which side to look at.
        return (f"{display_name} 連得上，但這次的請求沒被接受——這是小言這邊的問題，"
                "不是你的金鑰或網路。我先停下來，沒有假裝完成。")
    return f"{display_name} 連線暫時不可用。"


# 「有人打電話說我的包裹卡在海關，要我先繳關稅才能領」 was answered 「Gemini 免費額度暫時忙碌…
# 這個任務需要 AI 判斷，我先停止」 (five-jobs benchmark, 2026-11-15) - while the scam check
# is local and needs no model. Someone asking 「is this a scam」 must get an answer then.
_ASKS_ABOUT_A_SCAM_RE = re.compile(
    r"詐騙|是真的嗎|是不是真的|可信嗎|可以信嗎|可以匯嗎|要不要匯|該不該匯|可以加嗎|"
    r"要我(?:先)?(?:匯|轉帳|付|繳|操作|加)|這(?:封|則|個)(?:簡訊|訊息|信|連結|網站)")


def _scam_check_without_the_brain(message: str, brain_reason: str) -> dict | None:
    if not _ASKS_ABOUT_A_SCAM_RE.search(message or ""):
        return None
    from app.agent import scam_check

    result = scam_check.analyse(message)
    if not result.get("checked"):
        return None
    text = ("AI 現在忙不過來，我先用本機的詐騙規則幫你看了一下：\n\n" + scam_check.summarise(result))
    return {"status": progress.DONE, "friendly_message": text, "steps": [],
            "confirmation": None, "context_update": {"fallback_used": True},
            "meta": {"reason": "ai_offline_scam_check", "risk": result.get("risk"),
                     "brain_reason": brain_reason}}


def _degraded_handle(message: str, conversation_id: str, *, brain_reason: str = "") -> dict | None:
    """AI-offline degraded execution.

    Low-risk tasks may use deterministic local fallback. High-risk or external side
    effects stop honestly until the AI brain is reachable again.
    """
    from app.agent import degraded_mode

    scam = _scam_check_without_the_brain(message, brain_reason)
    if scam is not None:
        return scam
    dm = degraded_mode.decide(ai_available=False, text=message)
    if dm["mode"] == "local_fallback" and dm["template"] == "play_media":
        from app.agent import planner_contract
        from app.browser import media_entry

        q = planner_contract.extract_media_query(message)
        tc = media_entry.play(q, task_id=conversation_id)
        ok = tc.get("result") == "success"
        from app.agent import response_composer
        msg = response_composer.compose_final_user_message(tc, query=q)
        return {"status": progress.DONE if ok else progress.PARTIAL,
                "friendly_message": msg, "steps": [], "confirmation": None,
                "context_update": {"task_context": tc, "fallback_used": True},
                "meta": {"reason": "ai_offline_local_fallback", "task_context": tc,
                         "fallback_used": True}}
    if dm["mode"] == "local_fallback":
        return {"status": progress.PARTIAL, "steps": [], "confirmation": None,
                "friendly_message": (f"{_brain_problem_phrase(brain_reason)} 這個本機任務目前沒有可靠的離線執行器，"
                                     "所以我先停下來，沒有假裝完成。"),
                "context_update": {"fallback_used": True, "risk": dm["risk"]},
                "meta": {"reason": "ai_offline_local_partial", "risk": dm["risk"]}}
    if dm["mode"] == "stop_confirm":
        status = (progress.WAITING_CONFIRMATION
                  if dm["risk"] in (degraded_mode.EXTERNAL_COMMIT, degraded_mode.DESTRUCTIVE)
                  else progress.PARTIAL)
        why = _brain_problem_phrase(brain_reason)
        if dm["risk"] in (degraded_mode.EXTERNAL_COMMIT, degraded_mode.DESTRUCTIVE):
            msg = f"{why} 這是外部送出或高風險操作，我先停止，沒有執行。"
        else:
            msg = f"{why} 這個任務需要 AI 判斷，我先停止，沒有假裝完成。"
        return {"status": status, "friendly_message": msg, "steps": [],
                "confirmation": None,
                "context_update": {"fallback_used": True, "risk": dm["risk"]},
                "meta": {"reason": "ai_offline_stop_confirm", "risk": dm["risk"]}}
    return None


def _provider_failed(reason: str) -> dict:
    friendly = _PROVIDER_REASON_FRIENDLY.get(reason) or "目前無法使用 AI 服務。"
    if reason == "spend_cap":
        from app.agent.providers.gemini import SPEND_CAP_MESSAGE

        friendly = SPEND_CAP_MESSAGE
    if reason == "daily_quota":
        try:
            from app.agent import quota_notice

            friendly = quota_notice.spent_message()       # the exact time it comes back
        except Exception:  # noqa: BLE001 - the fixed wording still says roughly when
            pass
    return {
        "status": progress.FAILED,
        "friendly_message": friendly,
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": reason},
    }


def _understanding_clarification(understanding_result: dict) -> dict | None:
    """Hard gate for genuinely missing information before any tool can run.

    High-risk execution confirmation remains owned by safety/confirmation. This gate
    only handles an understanding result that already contains a concrete question or
    named missing field, preventing the router from ignoring its own intent verdict.
    """
    u = understanding_result or {}
    if not u.get("clarification_required"):
        return None
    question = str(u.get("clarify_question") or "").strip()
    missing = [str(x).strip() for x in (u.get("missing_information") or []) if str(x).strip()]
    if not question and not missing:
        return None
    if not question:
        question = f"我還需要確認「{missing[0]}」，請告訴我後再繼續。"
    return {
        "status": progress.NEEDS_USER_ATTENTION,
        "friendly_message": question,
        "steps": [],
        "confirmation": None,
        "context_update": {"awaiting_clarification": True,
                           "missing_information": missing,
                           "original_goal": u.get("goal", "")},
        "meta": {"reason": "understanding_clarification_required",
                 "clarify_reason": u.get("clarify_reason", "")},
    }


def _subjectless_lookup_clarification(message: str) -> dict | None:
    """Fast pre-provider gate for a 查/找 request with no object."""
    if not understanding.lookup_subject_missing(message):
        return None
    return {
        "status": progress.NEEDS_USER_ATTENTION,
        "friendly_message": "你想查什麼？請告訴我主題或關鍵字。",
        "steps": [],
        "confirmation": None,
        "context_update": {
            "awaiting_clarification": True,
            "missing_information": ["查詢主題"],
        },
        "meta": {"reason": "missing_lookup_subject", "tool_loop": False},
    }


_PROPERTY_WORD_RE = re.compile(r"坪|房價|房子|實價|透天|公寓|大樓|華廈|成交價|單價")
_PRICE_CLAIM_RE = re.compile(r"\d[\d,.]*\s*(?:萬|億)|每?坪\s*\d|\d[\d,.]*\s*元")


def _say_where_the_numbers_came_from(envelope: dict) -> None:
    """Prices read off search snippets are not the official register, and the reply
    said so nowhere: 「透天總價約 1,600 萬」 was presented as fact after the official
    實價登錄 query had failed. With source links the reader can check; without them
    the reply says plainly that nothing was verified."""
    if envelope.get("sources"):
        return
    steps = envelope.get("steps") or []
    if not any(isinstance(s, dict) and s.get("tool") == "web_search" and s.get("success")
               for s in steps):
        return
    text = str(envelope.get("friendly_message") or "")
    if not _PRICE_CLAIM_RE.search(text) or "網路搜尋" in text:
        return
    # The note named 實價登錄 on every answer, so an exchange rate came back 「沒有在官方
    # 實價登錄頁面上核對過」. The register is only the right source for property prices.
    where = "官方實價登錄頁面上" if _PROPERTY_WORD_RE.search(text) else "官方或原始來源"
    envelope["friendly_message"] = text.rstrip() + (
        f"\n\n（這些數字來自網路搜尋到的摘要，我沒有在{where}核對過，"
        "可能不是最新或不準確。）")


_CLAIMED_VOICE_OFF_RE = re.compile(
    r"(?:語音常駐|常駐語音|麥克風|聆聽|收音)[^。！\n]{0,12}(?:已經?|確認已)?(?:關閉|關掉|停止)"
    r"|(?:關閉|關掉|停用)[^。！\n]{0,8}(?:語音常駐|常駐語音|麥克風)[^。！\n]{0,6}(?:了|完成)")


def _never_claim_a_switch_it_did_not_flip(envelope: dict) -> None:
    """「我要她關閉自己的語音長駐 但是他沒有關閉」: the sentence had two parts, the local
    switch never matched, and the model answered 「語音常駐功能已經關閉」 while the
    microphone stayed on. Only the fixed route or the voice_switch tool flips it; a
    reply that claims otherwise is corrected rather than believed."""
    meta = envelope.get("meta") or {}
    if meta.get("voice_input_action"):
        return
    text = str(envelope.get("friendly_message") or "")
    if not text or not _CLAIMED_VOICE_OFF_RE.search(text):
        return
    envelope["friendly_message"] = text.rstrip() + (
        "\n\n（更正：我其實沒有關掉語音常駐，那個開關不在這次的動作裡。"
        "請直接說「關閉語音常駐」，或在球上按右鍵關掉。）")


_POINTED_FILE_RE = re.compile(
    r"[A-Za-z]:\\[^\s`「」『』\"'<>|*?（）()，。、；\n]+?"
    r"\.(?:mp4|mov|mp3|wav|m4a|png|jpe?g|gif|webp|pdf|docx|xlsx|pptx|csv|txt|md|zip)\b",
    re.IGNORECASE)


_SAYS_A_FILE_IS_THERE_RE = re.compile(
    r"(?:已經?|已)(?:經)?\s*(?:幫你|為你|為您|幫您)?\s*(?:存|儲存|另存|保存|輸出|匯出|放|放置|做|做好|建立|產生|生成|完成)"
    r"|存好|做好|在這裡|就在|位於|存放在|檔案在|放在|saved|created|exported|is at|is in", re.I)
_NOT_THERE_RE = re.compile(r"沒有|沒能|未能|尚未|還沒|不在|失敗|無法|not\b|failed", re.I)


_AT_THE_PATH_RE = re.compile(r"在\s*[`「『\"(（]?\s*$")


def _claims_file_is_there(text: str, start: int, end: int) -> bool:
    """Whether the sentence holding text[start:end] says a file IS at that path: 「做好了：…」,
    「影片在 …」, 「已另存成 …」 - not 「檔名欄是 …」 and not 「…還沒有存出來」."""
    stops = "。！？!?\n"
    left = max((text.rfind(ch, 0, start) for ch in stops), default=-1)
    right = min((i for i in (text.find(ch, end) for ch in stops) if i != -1), default=len(text))
    sentence, before = text[left + 1:right], text[left + 1:start]
    if _NOT_THERE_RE.search(sentence):
        return False
    return bool(_AT_THE_PATH_RE.search(before) or _SAYS_A_FILE_IS_THERE_RE.search(sentence))


def _never_point_at_a_file_that_is_not_there(envelope: dict) -> None:
    """The same edit asked for twice in one conversation was answered 「這支影片先前已為您
    處理並輸出完成…檔案就在您的桌面上」 from the conversation's memory - and the file had
    been deleted in between. A reply that points at a file is checked against the disk;
    one that is not there is said so, never left standing as done."""
    text = str(envelope.get("friendly_message") or "")
    if not text or "\\" not in text:
        return
    gone = []
    for match in _POINTED_FILE_RE.finditer(text):
        path = match.group(0)
        # Only a path the reply says a file IS at - saved, made, put there. A path mentioned as
        # what was being attempted (「檔名欄是 …\修改.txt」, 「要存成 …」) claims nothing, and a
        # reply that said the file was NOT made was 「corrected」 with 「可能已被移動或刪除」
        # (visual live test 9705e83f, 2026-12-03).
        if not _claims_file_is_there(text, match.start(), match.end()):
            continue
        try:
            if not os.path.exists(path) and path not in gone:
                gone.append(path)
        except (OSError, ValueError):
            continue
    if not gone:
        return
    names = "、".join(os.path.basename(p) for p in gone[:4])
    envelope["friendly_message"] = text.rstrip() + (
        f"\n\n（更正：{names} 現在不在我說的位置，可能已被移動或刪除，"
        "這次並沒有做出新的檔案。要的話我重新做一次。）")


# 「檔案已經存放在你的桌面了」 said of a deck saved in 小言's own folder (a new install,
# 2026-11-15): the owner would look on the Desktop and not find it.
_SAID_SAVED_IN_RE = re.compile(
    r"(?:存|放|儲存|保存|放置)(?:放)?(?:在|到|於|進)(?:了)?(?:你的|您的)?"
    r"(桌面|下載|文件|圖片|影片|音樂)(?:資料夾)?")
_NAMED_THEN_FOLDER_RE = re.compile(
    r"([^\n（]{1,200}?\.(?:pptx|docx|xlsx|pdf|png|jpe?g|mp4|mp3|wav|csv|txt|zip))"
    r"（存在\s*([A-Za-z]:\\[^）\n]+)）", re.IGNORECASE)
_FOLDER_OF_WORD = {"桌面": "Desktop", "下載": "Downloads", "文件": "Documents", "圖片": "Pictures",
                   "影片": "Videos", "音樂": "Music"}


def _never_say_a_made_file_is_somewhere_else(envelope: dict) -> None:
    """A file made this turn said to be in an everyday folder it is not in is put right,
    naming the folder it IS in (from the making step's own summary)."""
    text = str(envelope.get("friendly_message") or "")
    said = _SAID_SAVED_IN_RE.search(text)
    if not said:
        return
    made = []
    for step in envelope.get("steps") or []:
        if step.get("success") and step.get("saved_file") is not False:
            summary = str(step.get("summary") or "")
            made += [m.group(0) for m in _POINTED_FILE_RE.finditer(summary)]
            # office._where: 「台灣夜市.pptx（存在 C:\…\generated）」
            for m in _NAMED_THEN_FOLDER_RE.finditer(summary):
                folder, before = m.group(2).strip(), m.group(1)
                # The name may hold 「：」「、」 (「台灣夜市：必吃、必逛.pptx」): the longest
                # ending of what comes before that is a file in that folder.
                made += [os.path.join(folder, before[i:]) for i in range(len(before))
                         if os.path.isfile(os.path.join(folder, before[i:]))][:1]
    made = [p for p in made if os.path.exists(p)]
    if not made:
        return
    try:
        from app.files import known_folders

        places = [os.path.normcase(str(p)) for p in known_folders.all_places(_FOLDER_OF_WORD[said.group(1)])]
    except Exception:  # noqa: BLE001 - not knowing the folder: leave the reply
        return
    if any(os.path.normcase(os.path.abspath(p)).startswith(place + os.sep) for p in made for place in places):
        return
    where = os.path.dirname(made[0])
    envelope["friendly_message"] = text.rstrip() + (
        f"\n\n（更正：檔案不在{said.group(1)}，實際存在「{where}」。）")


_CLAIMED_INSTALL_RE = re.compile(
    r"(?:已|已經|正式|開始|正在|為您|幫您)[^。！\n]{0,12}(?:啟動|開始|進行)?[^。！\n]{0,6}安裝"
    r"(?!嗎|前|的話|之前|需要|會)|安裝(?:程序|作業)?(?:已|已經)?(?:啟動|開始|完成|好了)")


def _never_claim_an_install_it_did_not_start(envelope: dict) -> None:
    """「好，現在開始安裝」 was answered 「我已正式在背景為您啟動圖片 AI 引擎安裝程序…完成時
    我會第一時間回報」 - no install tool ran (it was not even offered that turn). An
    install is claimed only when a step that installs actually succeeded, or the
    engine really is installing / installed."""
    text = str(envelope.get("friendly_message") or "")
    # An offer is a question (「請確認是否現在開始安裝？」), not a claim.
    claims = [s for s in re.findall(r"[^。！？!?\n]+[。！？!?]?", text)
              if _CLAIMED_INSTALL_RE.search(s) and not s.rstrip().endswith(("？", "?"))
              and not re.search(r"是否|要不要|可以嗎|好嗎", s)]
    if not claims:
        return
    for step in envelope.get("steps") or []:
        if "install" in str(step.get("tool") or "") and step.get("success"):
            return
    try:
        from app.media import image_ai

        if image_ai.install_status().get("state") in ("running", "ready"):
            return
    except Exception:  # noqa: BLE001
        pass
    envelope["friendly_message"] = text.rstrip() + (
        "\n\n（更正：這次其實還沒有開始安裝任何東西，剛剛沒有執行安裝的動作。"
        "請再說一次「安裝圖片 AI 引擎」，我會先請你確認，再真的開始安裝。）")


def _clause_text(message: str, action: str) -> str:
    """The shortest clause of `message` that carries this voice-control action."""
    for part in voice_control_intent._SPLIT_RE.split(message or ""):
        if part.strip() and voice_control_intent.classify(part) == action:
            return part.strip()
    return message


def _release_topic_locks(conversation_id: str) -> None:
    """清掉綁在對話上的主題鎖(例:實價登錄官方頁鎖)。中性招呼/換題時呼叫,
    免得舊主題鎖卡住下一個任務。never raises。"""
    try:
        from app.browser import official_page_lock as opl
        opl.unlock(conversation_id)
    except Exception:  # noqa: BLE001
        pass


def _assistant_wake_names() -> list[str]:
    """Current configured wake names; custom user name must not keep old defaults active."""
    from app.voice import wake_names

    return [wake_names.configured_name()]


def _persist_message_artifacts(conversation_id: str, artifact_ids: list) -> None:
    """把產出檔案的 artifact ids 記在『最新一則 assistant 訊息』的 meta 上,
    讓面板重開後從歷史補畫面時,下載點還原得回來(真機 bug:歷史重載後下載 chip 消失)。"""
    try:
        from app.db.models import Message

        with database.get_session() as s:
            from sqlmodel import select as _select
            row = s.exec(_select(Message)
                         .where(Message.conversation_id == conversation_id,
                                Message.role == "assistant")
                         .order_by(Message.id.desc()).limit(1)).first()
            if row is not None:
                row.meta = _json.dumps({"artifacts": list(artifact_ids)}, ensure_ascii=False)
                s.add(row)
                s.commit()
    except Exception as e:  # noqa: BLE001 — meta 寫不進去不影響本次回覆
        logger.warning("message artifact meta skipped: %s", e)


def _makes_a_file(tool: str) -> bool:
    from app.agent import completion_claim

    return completion_claim.makes_a_file(tool)


def _ensure_handout_file(envelope: dict, conversation_id: str, message: str) -> None:
    """A thing meant to be printed comes back as a file, not as text to copy.

    The loop is told to make the file, and sometimes does not — a prompt nudge is
    advice, not a mechanism. Asked for 「給長輩看的防詐講義，一頁就好」 it wrote a
    good handout and ended with 「您可以直接複製列印出來」, which is asking the owner
    to do the last step by hand.

    Only when the turn asked for a handout, finished, and produced no file already.
    Best-effort throughout: a missing document is a disappointment, never a reason to
    lose an answer that is otherwise good.
    """
    try:
        from app.agent import document_output, loop as agent_loop

        if envelope.get("status") != progress.DONE:
            return
        if (envelope.get("context_update") or {}).get("artifacts"):
            return
        # A file was made this turn by a tool: 「幫我做一張活動海報…」 was drawn by
        # create_image, and the reply text was ALSO saved as 活動海報.docx beside it.
        if any(s.get("success") and _makes_a_file(str(s.get("tool") or ""))
               for s in envelope.get("steps") or []):
            return
        if not agent_loop._wants_a_handout(message or ""):
            return
        body = (envelope.get("friendly_message") or envelope.get("display_text") or "")
        if len(body.strip()) < 80:
            return
        made = document_output.make_handout(body, conversation_id, request=message)
        if not made.get("ok") or not made.get("artifact_id"):
            return
        ctx = envelope.setdefault("context_update", {})
        ctx.setdefault("artifacts", []).append(made["artifact_id"])
    except Exception as exc:  # noqa: BLE001 - never lose a good answer over a file
        logger.warning("handout file not produced: %s", exc)


def _attach_artifacts(envelope: dict, conversation_id: str) -> None:
    """Attach Artifact metadata and a task-completion notification."""
    try:
        from app.artifacts import service as artifact_service

        ids = (envelope.get("context_update") or {}).get("artifacts") or []
        arts = [artifact_service.public_view(a) for a in
                (artifact_service.get(i) for i in ids) if a is not None]
        if arts:
            envelope["artifacts"] = arts
            _persist_message_artifacts(conversation_id, ids)
        status = envelope.get("status", "")
        envelope["notification"] = {
            "task_id": conversation_id,
            "outcome": ("completed" if status == progress.DONE else
                        "needs_confirmation" if status == progress.WAITING_CONFIRMATION else
                        "needs_user_attention" if status == progress.NEEDS_USER_ATTENTION else
                        "cancelled" if status == progress.CANCELLED else
                        "failed" if status == progress.FAILED else "done"),
            "summary": (envelope.get("friendly_message", "") or "")[:120],
            "artifact_count": len(arts),
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("artifact attach skipped: %s", e)

def _zh_translator():
    """A best-effort 'translate to Traditional Chinese (Taiwan)' callable via the active
    provider, or None when none/no key. Used only when a user-facing string came out in
    English; never on the normal Chinese path. Safe: returns None on any error."""
    try:
        from app.agent.providers import select_provider

        provider, _reason = select_provider()
        if provider is None:
            return None

        def _t(text: str) -> str:
            sys_p = ("你是翻譯器。把使用者文字翻成自然的台灣繁體中文，只回譯文本身，"
                     "不要加任何說明、引號或英文。")
            resp = provider.generate(provider.build_initial_messages(sys_p, text), [])
            return (resp.text or "").strip()

        return _t
    except Exception:  # noqa: BLE001
        return None


_ASKS_FOREIGN_REPLY_RE = re.compile(
    r"(?:翻成|翻譯成|譯成|用|以|改用|換成)\s*(?:英文|英語|日文|日語)|in english", re.IGNORECASE)


def _wants_foreign_reply(asked_text: str) -> bool:
    """Did the user ask, this turn or as a kept preference, to be answered in another
    language?  「以後回答我都用英文」 was kept, the model answered in English, and this
    guard translated it straight back into Chinese."""
    if _ASKS_FOREIGN_REPLY_RE.search(asked_text or ""):
        return True
    try:
        return user_memory.reply_language(database.list_user_memories()) in ("英文", "日文")
    except Exception:  # noqa: BLE001
        return False


def _force_zh_hant(envelope: dict, *, asked_text: str = "") -> None:
    """Make every user-visible string Traditional Chinese (A). Internal log/trace fields
    are left untouched. Never raises. A reply the user asked to have in another
    language is theirs to have."""
    if _wants_foreign_reply(asked_text):
        return
    try:
        from app.agent import language

        translate = None
        # only build a translator if something actually looks English (avoid a needless call)
        candidates = [envelope.get("display_text"), envelope.get("status_message"),
                      envelope.get("speakable_text")]
        candidates += [b.get("body") or b.get("text") for b in (envelope.get("content_blocks") or [])]
        if any(language.is_english_dominant(c or "") for c in candidates):
            translate = _zh_translator()
        for k in ("display_text", "status_message", "speakable_text", "friendly_message"):
            if envelope.get(k):
                envelope[k] = language.ensure_zh_hant(envelope[k], translate=translate)
        def _convert_visible(value, key: str = ""):
            # Never alter links, ids, paths, tokens or machine-readable metadata.
            if key.lower() in {"url", "href", "preview_url", "download_url", "url_value",
                               "id", "artifact_id", "local_path", "path", "token"}:
                return value
            if isinstance(value, str):
                return language.ensure_zh_hant(value, translate=translate)
            if isinstance(value, list):
                return [_convert_visible(item, key) for item in value]
            if isinstance(value, dict):
                return {k: _convert_visible(v, k) for k, v in value.items()}
            return value

        envelope["content_blocks"] = _convert_visible(envelope.get("content_blocks") or [],
                                                       "content_blocks")
        if envelope.get("sources"):
            envelope["sources"] = _convert_visible(envelope["sources"], "sources")
        if envelope.get("news"):
            envelope["news"] = _convert_visible(envelope["news"], "news")
    except Exception as e:  # noqa: BLE001
        logger.warning("zh-hant guard skipped: %s", e)


# Set where the user's words still exist; read after the loop, where they do not.
_NAMED_SERVICE_TURNS: dict[str, dict] = {}


_PLAY_STEPS = ("browser_verify_media", "browser_click_candidate", "browser_click_visual_target",
               "browser_media_control", "media_control")


_ASKS_TO_PLAY_RE = re.compile(r"播|放|聽|看|音樂|歌|影片|play|listen|watch", re.IGNORECASE)


def _tried_to_play(envelope: dict) -> bool:
    """The turn pressed or checked something playable in the browser - or the YouTube
    shortcut opened a video to autoplay (its only step is the navigation)."""
    if str((envelope.get("meta") or {}).get("reason") or "") == "youtube_play" and any(
            st.get("success") for st in envelope.get("steps") or []):
        return True
    return any(str(st.get("tool") or "") in _PLAY_STEPS for st in envelope.get("steps") or [])


def _playing_now(envelope: dict | None = None) -> bool:
    """One more look at whether the page is playing (see the media claim check).

    The video just opened is first looked for in the tab strip: Chrome marks the tab
    making sound. 2026-10-23: 「幫我打開YouTube播放今天的新聞」 opened the video in 3 s
    and the reply came at 25 s - the full check (page reading, the player, frames)
    ran first. That check is kept for when the tab does not say so."""
    title = str(((envelope or {}).get("meta") or {}).get("playing_title") or "")
    if title:
        try:
            from app.agent import media_control

            if media_control.tab_playing_titled(title):
                return True
        except Exception:  # noqa: BLE001 - the full check below still decides
            pass
    # The second look is quiet and bounded. 2026-11-02, a free key on another computer:
    # 「打開youtube 我想看新聞直播」 opened the live stream, and the reply never came - the
    # full check asked the vision model (a free key's busy models hold a request for a
    # minute or more), fronted the browser for frames and pressed K. A video opened by
    # navigation often autoplays MUTED on a fresh profile, so the tab never says it makes
    # sound, and K would pause it. Frames and the audio session only, no key, no model.
    import threading

    box: dict = {}
    # The look runs in a thread of its own, FOR this turn: it reads the window this turn
    # works in. A thread with no task of its own used to get 「the window in use」 of the whole
    # program; no window is handed from one task to another any more (P0d W1).
    turn = cancellation.mine()

    def _look() -> None:
        try:
            from app.agent import executor

            def check() -> bool:
                return bool(executor.run_tool(
                    "browser_verify_media", {"want_vision": False, "allow_key_toggle": False},
                    confirmed=False).verified)

            if turn:
                with cancellation.joined(turn):
                    box["verified"] = check()
            else:
                box["verified"] = check()
        except Exception:  # noqa: BLE001 - not knowing keeps the correction
            box["verified"] = False

    worker = threading.Thread(target=_look, daemon=True, name="play-second-look")
    worker.start()
    worker.join(PLAY_SECOND_LOOK_S)
    if "verified" not in box:
        # A check that cannot answer in time must not hold the reply. When the YouTube
        # shortcut's own step opened the video page, that open stands; otherwise the
        # claim stays unbacked, as before.
        opened = str(((envelope or {}).get("meta") or {}).get("reason") or "") == "youtube_play" and any(
            st.get("success") for st in (envelope or {}).get("steps") or [])
        logger.info("play second look: no answer in %.0fs, reply not held (opened=%s)",
                    PLAY_SECOND_LOOK_S, opened)
        return opened
    return box["verified"]


PLAY_SECOND_LOOK_S = 12.0


def _with_conv(envelope: dict, conversation_id: str, understanding: dict | None = None) -> dict:
    envelope["conversation_id"] = conversation_id
    # A fixed reply from a rule-driven route is said in 小言's own words; the rule's
    # facts are checked to survive, else the fixed sentence stands (natural_reply).
    try:
        from app.agent import natural_reply

        natural_reply.naturalize(envelope)
    except Exception:  # noqa: BLE001 - a rewrite must never cost the reply
        pass
    # Privacy-safe hint consumed at the single HTTP boundary by quality telemetry.
    # Never include user text/entities here. Early deterministic routes may return
    # before understanding runs, so use their fixed internal reason as the intent.
    meta = envelope.setdefault("meta", {})
    if not meta.get("not_for_me"):
        from app.agent import task_brains as _brains

        _brains.note_reply(conversation_id, str(meta.get("reason") or ""))
    quality_intent = (understanding or {}).get("intent") or meta.get("reason")
    if quality_intent:
        meta["quality_intent"] = str(quality_intent)
    if (envelope.get("meta") or {}).get("fallback_used") or \
            ((envelope.get("meta") or {}).get("reason") or "").startswith("ai_offline"):
        envelope.setdefault("context_update", {})["fallback_used"] = True
    # The plan belongs to the TURN, not to the loop. Attaching it inside the loop
    # meant a turn that failed before the first round - provider unavailable - showed
    # no plan at all, which is exactly when someone wants to see where it stopped.
    _say_what_was_set_aside(conversation_id, envelope)
    try:
        from app.agent import lessons, reply_surface

        learned = lessons.collect(conversation_id)
        if learned:
            reply_surface.append_note(envelope, f"我記下了，以後照這樣做：{learned}")
            envelope.setdefault("meta", {})["lesson_learned"] = learned
        from app.voice import learned_words

        heard_right = learned_words.collect(conversation_id)
        if heard_right:
            reply_surface.append_note(envelope, heard_right)
            envelope.setdefault("meta", {})["word_learned"] = True
    except Exception:  # noqa: BLE001
        pass
    if not (envelope.get("context_update") or {}).get("task_plan"):
        _plan = task_graph.public_steps((understanding or {}).get("task_graph") or {})
        if _plan:
            envelope.setdefault("context_update", {})["task_plan"] = _plan
    # Noticing, which is the part that makes an assistant feel like one: the same
    # job asked three times earns one offer to keep it. Only on a turn that went
    # well - suggesting a routine right after failing at something is a sales pitch.
    if envelope.get("status") == progress.DONE:
        from app.agent import repetition as _repetition
        # Imported here too: the import further down makes _surface local to this
        # whole function, so the third identical ask on a direct route crashed with
        # UnboundLocalError instead of getting the offer.
        from app.agent import reply_surface as _surface
        from app.agent import habits as _habits

        # The same job on three different DAYS, in any conversation (habits). Asked by the
        # clock it earns 「要我以後每天九點先做好嗎？」 - said before this conversation's own
        # keep-it offer, because a job done at nine every morning wants a routine, not a
        # skill to say at nine every morning.
        _line, _habit = ("", {}) if envelope.get("confirmation") else _habits.notice(
            conversation_id, envelope,
            message=str((understanding or {}).get("original_text") or ""))
        _asked = str((understanding or {}).get("original_text") or "")
        # One job is offered once, whichever of the two noticed it: after the routine
        # offer (taken or not) the same job earned 「要我把它記成一個技能嗎？」 on its next
        # ask, and the other way round (review, 2026-11-11).
        suggestion = "" if (_habit.get("routine") or _habits.was_offered(_asked)) \
            else _repetition.suggestion_for(conversation_id)
        if suggestion:
            _habits.mark_offered(_asked)
            _surface.append_note(envelope, suggestion)
            # What the offer is about, so that 「好」 next turn keeps THAT request.
            try:
                _repetition.remember_pending(
                    conversation_id, _repetition.find_habit(
                        database.recent_messages(conversation_id, limit=60)),
                    steps=envelope.get("steps"))
            except Exception:  # noqa: BLE001 - an offer must never break the reply
                pass
        elif _line:
            _surface.append_note(envelope, _line)
            _habits.offered(_habit)
            _repetition.remember_pending(conversation_id, _habit, steps=envelope.get("steps"))
            envelope.setdefault("meta", {})["habit_offer"] = (
                "routine" if _habit.get("routine") else "skill")

    _ensure_handout_file(envelope, conversation_id,
                         str((understanding or {}).get("original_text") or ""))
    _attach_artifacts(envelope, conversation_id)
    # Surface real research source links (title + url) collected by the loop so the
    # composer can render them as CLICKABLE sources instead of bare site names.
    if "sources" not in envelope:
        srcs = (envelope.get("context_update") or {}).get("sources") or []
        if srcs:
            envelope["sources"] = srcs
    _say_where_the_numbers_came_from(envelope)
    # A switch the model flipped with voice_switch reaches the client the same way
    # the fixed route's does: as reply meta the orb / web page applies.
    from app.tools import voice_switch as _voice_switch

    _switched = _voice_switch.meta_from_steps(envelope.get("steps"))
    if _switched:
        envelope.setdefault("meta", {}).update(_switched)
    # The same for a conversation cleared with conversation_start_fresh: the client empties
    # its panel (or reloads it, after an undo).
    from app.tools import conversation_fresh as _conversation_fresh

    _fresh = _conversation_fresh.meta_from_steps(envelope.get("steps"))
    if _fresh:
        envelope.setdefault("meta", {}).update(_fresh)
    _never_claim_a_switch_it_did_not_flip(envelope)
    _never_point_at_a_file_that_is_not_there(envelope)
    _never_say_a_made_file_is_somewhere_else(envelope)
    _never_claim_an_install_it_did_not_start(envelope)
    # 「共有以下 6 個：」 over eight listed files (2026-11-05): the count is the list's own.
    from app.agent import list_count as _list_count

    if isinstance(envelope.get("friendly_message"), str):
        envelope["friendly_message"] = _list_count.correct_stated_count(envelope["friendly_message"])
        # The 稱呼 once in a while, not as every reply's opener (persona.spare_the_title).
        envelope["friendly_message"] = persona_mod.spare_the_title(envelope["friendly_message"])
    # Natural reply layer: attach display_text + speakable_text so the
    # UI can show a human reply and a future voice channel can speak the short form.
    try:
        from app.agent import tone_planner

        persona = persona_mod.load(database.get_setting("persona", None))
        pref = database.get_setting("persona_preference", None) or {}
        tone = tone_planner.plan((understanding or {}),
                                 user_text=(understanding or {}).get("original_text", ""),
                                 status=envelope.get("status"), preference=pref)
        composed = response_composer.compose(envelope, persona=persona,
                                             understanding=understanding, tone_metadata=tone)
        envelope["display_text"] = composed["display_text"]
        envelope["content_blocks"] = composed.get("content_blocks", [])
        envelope["actions"] = composed.get("actions", [])
        envelope["status_message"] = composed.get("status_message")
        envelope["speakable_text"] = composed["speakable_text"]
        envelope["read_aloud"] = composed.get("read_aloud")   # 朗讀模式 plan for the voice channel
        # The loop may already have spoken the opening sentence so the reply starts out
        # loud rather than after a silent pause. Tell the client what is LEFT to say, so
        # it neither repeats that line nor drops the rest.
        _plan = envelope.get("read_aloud")
        _preview = str((envelope.get("context_update") or {}).get("spoken_preview") or "")
        if isinstance(_plan, dict) and _preview:
            from app.agent import read_aloud as _ra

            _plan["spoken_preview"] = _preview
            _plan["continuation_text"] = _ra.continuation_from(
                str(_plan.get("speak_text") or ""), _preview)
        envelope["emotion"] = composed["emotion"]
        envelope["tone_metadata"] = composed.get("tone_metadata")  # test/analysis only
        # (A) Force Traditional Chinese on everything the USER reads — whatever provider
        # produced it (Gemini/Claude/OpenAI). Safe-degrades when no translator.
        # A scam check must not be paraphrased into a guarantee. The tool reports
        # 「no signals found」; the model turned that into 「這封簡訊看起來是安全的」 and
        # then explained why it was safe. The person is deciding whether to trust
        # something, and a wrong reassurance from their own assistant is worse than no
        # answer at all — so the claim is removed wherever the check actually ran.
        # A reply that says a file now exists, when nothing ran and nothing was
        # produced, is a fabricated completion. The English deliverable gap that
        # produced one is closed, but the shape recurs whenever a phrasing is not
        # matched, so the contradiction is corrected rather than trusted.
        from app.agent import completion_claim as _file_claim

        _made_files = bool((envelope.get("context_update") or {}).get("artifacts")
                           or envelope.get("artifacts")
                           or any(_file_claim.step_made_a_file(st) for st in (envelope.get("steps") or [])))
        # Both corrections go through reply_surface: the UI renders content_blocks and
        # only falls back to display_text when there are none, so the earlier versions
        # of these two guards were written and never seen.
        from app.agent import reply_surface as _surface

        # A named service that was not used has to be disclosed, and the note goes on
        # BOTH surfaces for the same reason the two guards above do.
        from app.agent import ai_tool_router as _ai_router

        _named = _NAMED_SERVICE_TURNS.pop(conversation_id, None)
        if _named:
            _used_browser = any("browser" in str(st.get("tool") or "")
                                for st in (envelope.get("steps") or []))
            _note = _ai_router.substitution_note(
                _named, str(envelope.get("display_text") or ""),
                used_browser=_used_browser)
            _surface.append_note(envelope, _note)

        # A claim that music is playing is checked the same way as a claim that a
        # file exists. Measured on a real session: the user asked for work music
        # four times and was told each time it was starting. Nothing played. A
        # promise repeated is worse than a refusal - they kept waiting.
        _media_verified = any(
            bool(st.get("verified")) and any(
                word in str(st.get("tool") or "")
                for word in ("media", "play", "youtube"))
            for st in (envelope.get("steps") or []))
        if not _media_verified and _tried_to_play(envelope):
            # Checked once more before calling the reply untrue: the turn's own check ran
            # right after the click, while YouTube was still showing an ad / buffering -
            # a real-estate news video was playing and the reply was told it was not.
            _media_verified = _playing_now(envelope)
        # Only on a turn that was about playing: one that tried to, or was asked to.
        # 「原本那一首關閉」 was answered with what was still playing, and the reply got
        # 「更正：我其實沒有真的播出來」 appended (installed log, 2026-11-14).
        _about_playing = _tried_to_play(envelope) or bool(_ASKS_TO_PLAY_RE.search(
            str((understanding or {}).get("original_text") or "")))
        if not _media_verified and _about_playing:
            from app.agent import completion_claim as _play_claim

            _surface.apply_to_text(
                envelope,
                lambda text: _play_claim.correct_unbacked_play(text, media_verified=False))

        # And a claim that a skill is now installed. 「幫我安裝客服回覆助理」 was
        # answered 「我已經為您準備好「客服回覆助理」了！」 in 1.6 seconds with no tool
        # call, and nothing was installed - so the capability was missing the next
        # time it was relied on.
        from app.agent import completion_claim as _skill_claim

        _asked_text = str((understanding or {}).get("original_text") or "")
        # A claim of having noted or scheduled something, checked like the others.
        if _skill_claim.asks_to_note_something(_asked_text):
            # A durable fact is backing too, and for 「記住我不吃辣」 it is the RIGHT
            # backing. Counting only a scheduled routine made the corrector append
            # 「我沒有真的記下來」 to a turn that had just stored the fact and could
            # recall it in the next breath - faking a failure, which is the mirror
            # of faking success. extract is pure and is the same computation that
            # decided what capture() stored earlier in this turn.
            _remembered = bool(user_memory.extract(_asked_text).get("facts"))
            # So is a booking or memory write the LOOP made: 「幫我把下週三下午兩點的牙醫排
            # 進行事曆，前30分鐘提醒我」 went through calendar_add_event and was then told
            # 「（更正：這件我沒有真的記下來…）」.
            from app.agent import completion_claim as _kept_claim

            _booked = any(_kept_claim.step_kept_something(st)
                          for st in (envelope.get("steps") or []))
            _scheduled = _remembered or _booked or bool(
                (envelope.get("meta") or {}).get("routine")
                or str((envelope.get("meta") or {}).get("reason") or "").startswith(
                    ("one_off", "routine")))
            if not _scheduled:
                _surface.apply_to_text(
                    envelope,
                    lambda text: _skill_claim.correct_unbacked_note(
                        text, scheduled=False, asked_to_note=True))

        if _skill_claim.asks_to_install_a_skill(_asked_text):
            _skill_installed = any(
                bool(st.get("verified")) and "skill" in str(st.get("tool") or "")
                for st in (envelope.get("steps") or []))
            if not _skill_installed:
                _surface.apply_to_text(
                    envelope,
                    lambda text: _skill_claim.correct_unbacked_skill(
                        text, skill_installed=False, asked_for_skill=True))

        if not _made_files:
            from app.agent import completion_claim as _claim

            _surface.apply_to_text(
                envelope,
                lambda text: _claim.correct_unbacked_claim(
                    text, produced_files=False, steps=envelope.get("steps") or []))
        _published = any(str(step.get("tool") or "") in ("browser_commit_action",)
                         and step.get("verified") for step in (envelope.get("steps") or []))
        from app.agent import completion_claim as _pub_claim

        _surface.apply_to_text(
            envelope, lambda text: _pub_claim.correct_unbacked_publish(text, publication_verified=_published))
        _sent = _pub_claim.message_was_sent(envelope.get("steps") or [])
        _surface.apply_to_text(
            envelope, lambda text: _pub_claim.correct_unbacked_message(text, sent=_sent))
        _scam_steps = [step for step in (envelope.get("steps") or [])
                       if str(step.get("tool") or "") == "check_scam_signals"]
        if _scam_steps:
            from app.agent import scam_check as _scam

            _found = any(ev.startswith("scam_risk:") and not ev.endswith(("no_signals_found", "unknown"))
                         for st in _scam_steps for ev in (st.get("verification_evidence") or []))
            _surface.apply_to_text(
                envelope, lambda text: _scam.soften_safety_claim(text, signals_found=_found))
        if any(str(step.get("tool") or "") in ("security_scan", "security_check")
               for step in (envelope.get("steps") or [])):
            from app.system import defender as _defender

            _surface.apply_to_text(envelope, _defender.soften_clean_claim)
        _force_zh_hant(envelope, asked_text=_asked_text)
        # (B) Voice says WHAT WAS DONE, not the whole text: when there's an on-screen
        # card (or a long reply), speak a short action/result summary and point to the
        # screen — the text area still shows the full content.
        from app.agent import voice_response_planner as _vrp
        _blocks = envelope.get("content_blocks") or []
        _has_card = any((b.get("type") in ("article", "style_analysis", "content"))
                        for b in _blocks)
        if _has_card or len(envelope.get("display_text") or "") > 160:
            envelope["speakable_text"] = _vrp.for_voice(_vrp.spoken_source(envelope["display_text"], _blocks),
                                                        has_card=_has_card)
        # A briefing is meant to be heard: 「給我晨報」 by voice was answered 「共 4 項，
        # 清單在畫面上」. A turn that used a heard-in-full tool speaks the whole reply.
        if any(str(st.get("tool") or st.get("name") or "") in _vrp.HEARD_IN_FULL_TOOLS
               for st in envelope.get("steps") or [] if isinstance(st, dict)):
            _whole = _vrp.read_whole(envelope)
            if _whole:
                envelope["speakable_text"] = _whole
        # 「念給我聽」: the whole text is meant to be heard, not a summary pointing at the
        # screen (read_it_aloud); the orb lifts its own cut for this reply.
        from app.agent import read_it_aloud as _read_aloud_ask

        if _read_aloud_ask.asks_to_read_aloud(_asked_text or ""):
            _whole_text = _read_aloud_ask.whole(envelope)
            if _whole_text:
                envelope["speakable_text"] = _whole_text
                envelope.setdefault("meta", {})["read_whole"] = True
        # A route that knows how its answer should be HEARD says so (a catalogue is not
        # 「共 14 項」).
        if (envelope.get("meta") or {}).get("spoken"):
            envelope["speakable_text"] = str(envelope["meta"]["spoken"])
        composed["speakable_text"] = envelope["speakable_text"]  # feed the spoken plan below
        # The orb said the first sentence early (its spoken form); this is the rest.
        _said = str((envelope.get("context_update") or {}).get("spoken_preview") or "")
        if _said:
            from app.agent import read_aloud as _ra

            envelope["voice_continuation"] = _ra.continuation_from(
                str(envelope.get("speakable_text") or ""), _vrp.spoken_sentence(_said))
        # Draft-preview gate: for a "show draft first, publish after OK" task, verify the draft is actually visible before calling it done.\n        # Never say published or filled when the user has seen nothing.
        try:
            level = (understanding or {}).get("content_task_level")
            if level in ("preview_before_publish", "draft_content",
                         "research_and_draft_for_review"):
                from app.agent import draft_preview_gate
                ev = draft_preview_gate.draft_evidence_from_reply(
                    envelope.get("friendly_message", ""), composed.get("content_blocks"))
                gate = draft_preview_gate.evaluate(
                    ["research", "compose", "show_preview"],
                    draft_composed=ev["draft_composed"],
                    draft_preview_rendered=ev["draft_preview_rendered"],
                    draft_visible_to_user=ev["draft_visible_to_user"])
                envelope["draft_preview"] = {"goal_completed": gate.get("goal_completed"),
                                             "next_action": gate.get("next_action"),
                                             "publish_authorized": False, **ev}
        except Exception as e:  # noqa: BLE001
            logger.warning("draft preview gate skipped: %s", e)
        # Spoken plan: the short speakable form, split into
        # full-sentence chunks at the user's chosen rate so the frontend plays them
        # back-to-back (never word-by-word, never the whole article/markdown/URLs).
        from app.voice import tts_manager

        vsettings = database.get_setting("voice_settings", None)
        vplan = tts_manager.plan(composed["display_text"],
                                 speakable_text=composed["speakable_text"], settings=vsettings,
                                 status=envelope.get("status"), tone_metadata=tone)
        envelope["voice"] = {"speakable_text": vplan["speakable_text"],
                             "speak": composed["speak"], "language": composed["language"],
                             "chunks": vplan["chunks"], "rate": vplan["rate"],
                             "sapi_rate": vplan["sapi_rate"], "emotion": vplan["emotion"]}
    except Exception as e:  # noqa: BLE001 composition must never break the reply
        # This block is ~100 lines and one exception skips ALL of it, including the
        # honesty corrections at the end. A NameError in code added here cost four
        # rounds of blind debugging: the guard was written, silently skipped, and the
        # log line said only 「skipped」. Say what was lost, with a traceback.
        logger.warning("response composition skipped: %s: %s — display_text and the "
                       "honesty corrections after it were NOT applied",
                       type(e).__name__, e, exc_info=True)
    return envelope
