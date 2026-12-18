"""Provider tool-use adapters — neutral interface + capability matrix.

The loop stays neutral and only ever uses the BaseAgentProvider interface; each
provider serializes its own message format. Capabilities are split honestly
(text vs tool_use vs streaming vs vision) — never one "supported" flag.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Optional

# Single source of truth for capabilities.
CAPABILITIES: dict[str, dict[str, bool]] = {
    # Brain adapters currently expose text + client-side tool use.  Vision is a
    # separate specialist path owned by vision_observer (Gemini), so switching
    # the brain never pretends these adapters can accept image turns.
    "claude": {"text_generation": True, "tool_use": True, "streaming": True, "vision": False},
    "openai": {"text_generation": True, "tool_use": True, "streaming": True, "vision": False},
    "gemini": {"text_generation": True, "tool_use": True, "streaming": True, "vision": True},
    "openrouter": {"text_generation": True, "tool_use": True, "streaming": True, "vision": False},
    # Reserved capability row. It remains unavailable until a real local
    # tool-use adapter is wired and integration-tested.
    "local": {"text_generation": False, "tool_use": False, "streaming": False, "vision": False},
}


def capabilities(provider: str) -> dict[str, bool]:
    result = dict(CAPABILITIES.get(
        provider, {"text_generation": False, "tool_use": False, "streaming": False, "vision": False}
    ))
    result["text"] = bool(result.get("text_generation"))
    return result


def tool_use_supported(provider: str) -> bool:
    return bool(CAPABILITIES.get(provider, {}).get("tool_use"))


class ToolCall:
    """Neutral tool call: name + parsed arguments(dict) + call_id.

    `arguments_invalid` is True when the provider streamed arguments that do not
    parse (typically cut off by the output-token limit). Such a call must never run
    with `{}` standing in for what the model meant to send."""

    def __init__(self, name: str, arguments: Optional[dict] = None, call_id: str = "",
                 *, arguments_invalid: bool = False) -> None:
        self.id = call_id or ""
        self.name = name
        self.arguments = arguments or {}
        self.arguments_invalid = bool(arguments_invalid)

    def signature(self) -> str:
        try:
            return f"{self.name}:{json.dumps(self.arguments, sort_keys=True, ensure_ascii=False)}"
        except Exception:  # noqa: BLE001
            return f"{self.name}:{self.arguments}"


# Stop/finish reasons that mean a NORMAL, complete end of a model turn (allow-list).
# Anything else non-empty means the turn ended early/abnormally and the visible text
# may be a half sentence — Gemini 'MAX_TOKENS'/'SAFETY'/'RECITATION'/'OTHER'/
# 'MALFORMED_FUNCTION_CALL', OpenAI 'length', Claude 'max_tokens', etc.
_NORMAL_STOP_REASONS = frozenset({
    "", "stop", "end_turn", "tool_use", "tool_calls", "stop_sequence", "function_call",
})


def is_incomplete_stop(stop_reason: str) -> bool:
    """Provider-neutral: True if a stop/finish reason is NOT a normal completion
    (truncated by a token limit, or ended on safety/recitation/other). Used so the
    loop never shows a truncated half-sentence as if it were a finished answer."""
    return (stop_reason or "").strip().lower() not in _NORMAL_STOP_REASONS


# A STREAMED turn that ended without the provider's terminal signal (Claude's
# message_delta stop_reason, OpenAI's finish_reason, Gemini's finishReason) was cut
# off - the connection dropped or the server gave up mid-answer. "" stays a normal
# reason for providers that do not report one at all (scripted/test providers);
# a streaming adapter that never saw its terminal signal reports THIS instead.
STREAM_INCOMPLETE = "stream_incomplete"


class ProviderStreamError(RuntimeError):
    """The provider reported an error INSIDE an HTTP-200 stream.

    Carries an HTTP-like `status_code`/`code` so the router's existing
    classification (429 -> rate limited, else provider error) and the retry policy
    read it the same way as an HTTP error. `kind` is the honest category:
    rate_limited / overloaded / provider_error."""

    def __init__(self, provider: str, kind: str, status_code: int, message: str = "") -> None:
        self.provider = provider
        self.kind = kind
        self.status_code = int(status_code)
        self.code = self.status_code
        super().__init__(f"{provider} stream error ({kind}, {status_code}): {message}"[:600])


_RATE_WORDS = ("rate_limit", "rate limit", "resource_exhausted", "quota", "too_many_requests")
_OVERLOAD_WORDS = ("overloaded", "unavailable", "capacity")
# What each provider NAMES its in-stream error (the `type` / `code` / `status` field): read
# first; the words above are for a payload that names nothing.
_NAMED_RATE = {"rate_limit_error", "rate_limit_exceeded", "insufficient_quota", "resource_exhausted",
               "too_many_requests"}
_NAMED_OVERLOAD = {"overloaded_error", "unavailable", "server_overloaded", "service_unavailable"}
_NAMED_REFUSED = {"invalid_request_error": 400, "authentication_error": 401, "permission_error": 403,
                  "not_found_error": 404, "request_too_large": 413, "invalid_argument": 400,
                  "permission_denied": 403, "not_found": 404, "invalid_api_key": 401}


def stream_error(provider: str, error: Any) -> ProviderStreamError:
    """Classify an in-stream error payload (dict or string) honestly."""
    if isinstance(error, dict):
        # Anthropic wraps it once more: {"type": "error", "error": {"type": "overloaded_error", …}}
        inner = error.get("error") if isinstance(error.get("error"), dict) else error
        raw_code = inner.get("code") if inner.get("code") is not None else inner.get("status")
        words = " ".join(str(inner.get(k) or "") for k in ("type", "status", "code", "message"))
        named = {str(inner.get(k) or "").strip().lower() for k in ("type", "code", "status")} - {""}
        if named & _NAMED_RATE:
            return ProviderStreamError(provider, "rate_limited", 429, words)
        if named & _NAMED_OVERLOAD:
            return ProviderStreamError(provider, "overloaded",
                                       raw_code if raw_code in (503, 529) else 529, words)
        refused = next((_NAMED_REFUSED[n] for n in named if n in _NAMED_REFUSED), None)
        if refused:
            # A refusal the provider named is not 「busy」 however its message is worded.
            return ProviderStreamError(provider, "provider_error", refused, words)
    else:
        raw_code, words = None, str(error or "")
    low = words.lower()
    code = raw_code if isinstance(raw_code, int) else None
    if code is None and isinstance(raw_code, str) and raw_code.isdigit():
        code = int(raw_code)
    if code == 429 or any(w in low for w in _RATE_WORDS):
        return ProviderStreamError(provider, "rate_limited", 429, words)
    if code in (503, 529) or any(w in low for w in _OVERLOAD_WORDS):
        return ProviderStreamError(provider, "overloaded", code or 529, words)
    return ProviderStreamError(provider, "provider_error",
                               code if code and code >= 400 else 500, words)


def usable_history(history: Optional[list[dict]]) -> list[dict]:
    """Stored turns a provider can replay: user/assistant with real text, never
    opening on an assistant turn (a history window cut from the middle of a
    conversation can start with one, and Claude/Gemini expect a user turn first)."""
    items = [{"role": h["role"], "content": h["content"]} for h in (history or [])
             if isinstance(h, dict) and h.get("role") in ("user", "assistant")
             and isinstance(h.get("content"), str) and h["content"].strip()]
    while items and items[0]["role"] != "user":
        items.pop(0)
    return items


# Per-request state lives on the THREAD that runs the request, not on the provider
# instance. The loop runs each provider call on its own worker thread and may
# abandon it after a stall; with the cancel event stored on the instance, the next
# call replaced it, so the abandoned stream never saw its cancellation and kept
# writing into the shared provider (Gemini's model / call names). A thread-local
# binding gives each request its own event, timeout, deadline and tool policy.
_REQUEST = threading.local()


def ping_waiting(alive) -> None:
    """Tell the loop a request is waiting on purpose (a told wait, a walk to another
    model) - kept apart from the model sending something: the pings of a walk past spent
    models were taken for the model talking, so a silent model the walk ended on was never
    raced (five-jobs benchmark, 2026-11-15)."""
    if alive is None:
        return
    try:
        alive(waiting=True)
    except TypeError:
        try:
            alive()
        except Exception:  # noqa: BLE001 - progress must not break the call
            pass
    except Exception:  # noqa: BLE001
        pass


def bind_request(*, cancel_event: Optional[threading.Event] = None,
                 timeout_s: Optional[float] = None, deadline_at: Optional[float] = None,
                 forbid_tool_calls: bool = False) -> None:
    """Bind per-request state to the current thread (called on the worker thread)."""
    _REQUEST.cancel_event = cancel_event
    _REQUEST.timeout_s = timeout_s
    _REQUEST.deadline_at = deadline_at
    _REQUEST.forbid_tool_calls = bool(forbid_tool_calls)


def clear_request() -> None:
    for name in ("cancel_event", "timeout_s", "deadline_at", "forbid_tool_calls"):
        if hasattr(_REQUEST, name):
            delattr(_REQUEST, name)


# Each provider names its token counts differently. Consumers all read the
# Anthropic spelling, so Gemini's usageMetadata (promptTokenCount /
# candidatesTokenCount) counted as zero everywhere - the metrics panel has been
# reporting no tokens for Gemini turns, and the spend ledger recorded nothing at
# all. Normalised once, here, where the response is constructed.
_USAGE_ALIASES = {
    "input_tokens": ("input_tokens", "prompt_tokens", "promptTokenCount"),
    "output_tokens": ("output_tokens", "completion_tokens", "candidatesTokenCount"),
    "cache_read_input_tokens": ("cache_read_input_tokens", "cached_tokens",
                                "cachedContentTokenCount"),
}


def normalise_usage(usage: Optional[dict]) -> dict:
    """Canonical token counts alongside whatever the provider sent."""
    if not usage:
        return {}
    out = dict(usage)
    for canonical, names in _USAGE_ALIASES.items():
        if out.get(canonical):
            continue
        for name in names:
            value = usage.get(name)
            if value:
                try:
                    out[canonical] = int(value)
                except (TypeError, ValueError):
                    pass
                break
    return out


class ProviderResponse:
    """Neutral response: assistant text + 0..N tool calls + raw (for replay)."""

    def __init__(self, text: str = "", tool_calls: Optional[list[ToolCall]] = None,
                 raw: Any = None, stop_reason: str = "", usage: Optional[dict] = None) -> None:
        self.text = text or ""
        self.tool_calls = tool_calls or []
        self.raw = raw
        self.stop_reason = stop_reason
        self.usage = normalise_usage(usage)

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)

    @property
    def is_incomplete(self) -> bool:
        """True if the turn was truncated / ended abnormally (see is_incomplete_stop)."""
        return is_incomplete_stop(self.stop_reason)


def to_openai_tools(schemas: list[dict]) -> list[dict]:
    """Convert the neutral registry schema to OpenAI function tools."""
    return [{
        "type": "function",
        "function": {
            "name": item["name"],
            "description": item.get("description", ""),
            "parameters": item.get("parameters_schema")
            or {"type": "object", "properties": {}},
        },
    } for item in (schemas or [])]


def to_claude_tools(schemas: list[dict]) -> list[dict]:
    """Convert the neutral registry schema to Anthropic client tools."""
    return [{
        "name": item["name"],
        "description": item.get("description", ""),
        "input_schema": item.get("parameters_schema")
        or {"type": "object", "properties": {}},
    } for item in (schemas or [])]


class BaseAgentProvider:
    name = "base"
    model = ""

    @property
    def supports_tools(self) -> bool:
        return tool_use_supported(self.name)

    def request_timeout_s(self, fallback: float = 30.0) -> float:
        """Per-turn timeout assigned by the one agent loop."""
        value = getattr(_REQUEST, "timeout_s", None)
        if value is None:
            value = getattr(self, "_request_timeout_s", fallback)
        try:
            return max(0.1, float(value))
        except (TypeError, ValueError):
            return float(fallback)

    def request_cancelled(self) -> bool:
        event = getattr(_REQUEST, "cancel_event", None)
        if event is None:
            event = getattr(self, "_request_cancel_event", None)
        if event is not None and event.is_set():
            return True
        # Called on the turn's own thread (the router's helper calls, a rewording): the
        # turn this thread drives was asked to stop - no request is sent for it (P0,
        # 2026-12-04). The loop's own calls run on a worker that drives no task; the loop
        # abandons those itself (cancel_event above).
        try:
            from app.agent import cancellation

            return cancellation.mine_cancelled()
        except Exception:  # noqa: BLE001 - not knowing is not a stop
            return False

    def request_seconds_left(self) -> Optional[float]:
        """Seconds until the turn's hard deadline, or None when none is bound."""
        deadline = getattr(_REQUEST, "deadline_at", None)
        return None if deadline is None else deadline - time.monotonic()

    def tool_calls_forbidden(self) -> bool:
        """True for a wrap-up request: tools are declared (a history holding tool
        calls needs them) but the model must answer in words."""
        return bool(getattr(_REQUEST, "forbid_tool_calls", False))

    # ── waiting, for the one retry policy (providers/retry.py) ──────────────────────
    def wait_budget_s(self, started_at: float, *, kept_alive: bool = False) -> float:
        """How long this request may still wait without the turn giving up on it.

        With the loop told the request is alive while it waits (`kept_alive`), the wait
        is bounded by the turn's hard deadline, leaving room for the answer itself.
        Otherwise it must fit inside the stall window (nothing streams while waiting)."""
        timeout = self.request_timeout_s(getattr(self, "TIMEOUT", 30.0))
        left = self.request_seconds_left()
        if kept_alive and left is not None:
            return left - min(30.0, timeout) - 1.0
        budget = timeout - (time.monotonic() - started_at) - 1.0
        if left is not None:
            budget = min(budget, left - 1.0)
        return budget

    def sleep_alive(self, seconds: float, alive=None) -> None:
        """Wait in short slices so a stop / abandoned turn ends the wait at once; `alive`
        tells the loop the request is waiting on purpose, not stuck."""
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            if self.request_cancelled():
                raise TimeoutError("provider request cancelled")
            ping_waiting(alive)
            step = min(0.25, remaining)
            time.sleep(step)
            remaining -= step
        if self.request_cancelled():
            raise TimeoutError("provider request cancelled")

    def set_system_prompt(self, system: str) -> None:
        """Restore the system prompt on a rebuilt provider (confirmation resume).
        Providers that keep it inside the message list need nothing here."""
        if hasattr(self, "_system"):
            self._system = system or ""

    def system_prompt(self, messages: Optional[list[dict]] = None) -> str:
        """The system prompt this conversation runs under, wherever it is kept."""
        if hasattr(self, "_system"):
            return str(getattr(self, "_system") or "")
        for message in messages or []:
            if isinstance(message, dict) and message.get("role") == "system":
                return str(message.get("content") or "")
        return ""

    def build_initial_messages(self, system: str, user: str,
                               history: Optional[list[dict]] = None) -> list[dict]:
        raise NotImplementedError

    def generate(self, messages: list[dict], tools: list[dict],
                 on_delta: "Optional[Callable[[str], None]]" = None,
                 on_activity: "Optional[Callable[[], None]]" = None) -> ProviderResponse:
        """Produce the next turn.

        `on_activity()` — called for ANY streamed progress, including tool-argument
        chunks that carry no user-visible text. The stall timeout needs to know the
        provider is alive; on_delta cannot serve that purpose because feeding it
        tool-call JSON would put that JSON on screen and into the spoken preview.

        `on_delta(text_piece)` — if given AND the provider
        streams — is called with each text fragment AS it arrives, so the caller can show
        a live reply and start speaking the first sentence early. Providers that don't
        stream simply ignore it and return the full response as before."""
        raise NotImplementedError

    def append_assistant(self, messages: list[dict], resp: ProviderResponse) -> None:
        """Append the model's turn. An EMPTY turn (no text, no tool call) is not
        appended: every API rejects an assistant message with nothing in it."""
        raise NotImplementedError

    def append_tool_results(self, messages: list[dict], outcomes: list[dict]) -> None:
        raise NotImplementedError

    def append_user_nudge(self, messages: list[dict], text: str) -> None:
        """Append a plain user-role nudge after a text-only assistant turn.

        Used by the loop's completion gate to keep an unverified publish task
        going instead of accepting an early 'done'. A plain string user message
        is valid for every wired provider as long as it never lands between a
        tool call and its result - the loop appends nudges only after every call
        of the turn has been answered."""
        messages.append({"role": "user", "content": text})
