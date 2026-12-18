"""Google Gemini (generativelanguage API) tool-use provider — brain.

Gemini's request shape differs from OpenAI's (system_instruction / contents / parts /
functionCall / functionResponse, key as a query param), so this provider keeps the
conversation in Gemini's NATIVE format. It rides the SAME urllib + http_client_factory
TLS path as openai_compat — no Google SDK dependency. The loop stays neutral; it only
ever uses the BaseAgentProvider interface, so Gemini slots in beside Claude / OpenAI /
OpenRouter without changing the loop.
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from typing import Optional

from app.agent import model_facts, model_router

logger = logging.getLogger(__name__)
from app.agent.providers import gemini_errors
from app.agent.providers.base import (
    STREAM_INCOMPLETE,
    BaseAgentProvider,
    ProviderStreamError,
    ProviderResponse,
    ToolCall,
    stream_error,
    usable_history,
)

_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# (How long a rate limit is waited for, and how often, is the one retry policy every
# provider shares: providers/retry.py.)
# Characters of a refusal's body kept on the exception. A free key's refusal for Pro names
# four quotas and runs to 3,846 characters (measured 2026-11-10); cut short, its fields
# cannot be read and only the words are left.
_ERROR_BODY_KEPT = 6000


# What a refusal says is read in ONE place (gemini_errors: Google's own fields first, the
# words as the fallback). These names stay for the callers that ask one question.
def _daily_allowance_spent(err_text: str) -> bool:
    """A 429 that is the DAY's free allowance, not the minute's. Google still says
    「Please retry in 35s」 on it, so waiting and retrying only failed again: a free
    user's every request stalled ~40 s and then failed for the rest of the day."""
    return gemini_errors.read(429, err_text).per_day


def spend_cap_reached(err_text: str) -> bool:
    """A 429 that is the PROJECT's monthly spending cap the owner set in AI Studio: every
    model of the key answers it, so walking to another model or waiting only spends time
    (2026-10-26: the brain walked six models and the video tools reported 「沒聽到有人說話」)."""
    return gemini_errors.read(429, err_text).spend_cap


# Google words it 「temporarily rate-limited to prevent exceeding its monthly spending cap」:
# close to the cap, not past it, and it lifted a minute later (2026-11-20 22:27-22:28) -
# 「停用到下個月」 had told the owner the key was gone for the month.
SPEND_CAP_MESSAGE = ("Google 暫時擋下了這把金鑰：你這個月的 AI 花費已經到了、或快到你在 Google AI Studio 設的上限。"
                     "稍等一兩分鐘再說一次可能就能用；要確定不再被擋，到 ai.studio/spend 把上限調高，"
                     "或等下個月 1 號重新計算。")


def _size_of(body) -> int:
    """Bytes the request body takes on the wire (what Gemma's per-minute cap counts)."""
    try:
        return len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    except Exception:  # noqa: BLE001
        return 0


def _next_free_model(current: str, skip=(), *, helper: bool = False, request_bytes: int = 0) -> str:
    """The next free-tier model whose daily allowance is not spent - never `current`,
    nor one already tried this turn (`skip`). Gemma comes only after every Gemini model
    (however lately it answered), and never for a helper."""
    try:
        from app.agent import model_availability

        gone = set(model_availability.unusable("gemini"))
        chain = model_availability.walk_order("gemini", model_router.free_tier_chain("gemini"))
    except Exception:  # noqa: BLE001
        gone, chain = set(), list(model_router.free_tier_chain("gemini"))
    last = [m for m in chain if model_router.brain_only(m)]
    if helper or (request_bytes and not model_router.fits_brain_only(request_bytes)):
        last = []                         # too big for Gemma's minute, or a helper
    chain = [m for m in chain if not model_router.brain_only(m)] + last
    out = minute_used_up()
    for m in [m for m in chain if m not in out] + [m for m in chain if m in out]:
        if m != current and m not in gone and m not in skip:
            return m
    return ""


# Models whose minute's allowance Google refused this minute, and when it comes back. It
# was known only inside one call: every next turn began on the same model, was refused
# again and walked again - three turns in a row on a free key (accuracy benchmark,
# 2026-11-09). A model is asked again once Google's own 「retry in Ns」 has passed.
_MINUTE_OUT: dict[str, float] = {}


def note_minute_used_up(model: str, back_at: float) -> None:
    if model:
        _MINUTE_OUT[model] = max(back_at, _MINUTE_OUT.get(model, 0.0))


def minute_used_up() -> set[str]:
    now = time.time()
    for m in [m for m, t in _MINUTE_OUT.items() if t <= now]:
        _MINUTE_OUT.pop(m, None)
    return set(_MINUTE_OUT)


# Models that refuse a thinking budget (400) - asked without one from then on. Learned from
# the model's own refusal and KEPT (model_facts): as a set in this module's memory it was
# learned again by every process after every start - one refused request each.
_NO_THINKING_BUDGET = model_facts.Learned("gemini", model_facts.NO_THINKING_BUDGET)


def try_without_budget(model: str) -> None:
    """This model refused a request that carried a thinking budget: ask without one for
    now. Kept only once that request is answered (`budget_refusal_proved`)."""
    getattr(_NO_THINKING_BUDGET, "try_out", _NO_THINKING_BUDGET.add)(model)


def budget_refusal_proved(model: str) -> None:
    confirm = getattr(_NO_THINKING_BUDGET, "confirm", None)
    if confirm is not None:
        confirm(model)
DEEP_THINKING_BUDGET = 2048


def thinking_config(model: str, *, deep_budget: int = DEEP_THINKING_BUDGET) -> Optional[dict]:
    """generationConfig.thinkingConfig for this model, or None to send none: how it is asked
    to think is model_router's choice; a model that refused a budget is asked without one.
    For the brain and for every helper that builds its own request."""
    mode = model_router.thinking_mode("gemini", model)
    if mode == model_router.THINK_MINIMAL:
        return {"thinkingLevel": "minimal"}
    if model in _NO_THINKING_BUDGET:
        return None
    return {"thinkingBudget": 0 if mode == model_router.THINK_OFF else int(deep_budget)}


def _timed_out(exc: BaseException) -> bool:
    """A read / connect timeout (urllib wraps a socket timeout in URLError)."""
    import socket

    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(exc).lower()


def _note_free_tier(err_text) -> None:
    """Google names a free-tier quota in its 429: remember the key is a free one."""
    refusal = err_text if isinstance(err_text, gemini_errors.Refusal) else gemini_errors.read(429, err_text)
    if refusal.free_tier:
        try:
            from app.agent import model_availability

            model_availability.mark_free_key("gemini")
        except Exception:  # noqa: BLE001
            pass


# A new install's first sentence took 134 s on a free key (measured 2026-11-15, fresh
# data folder): gemini-3.8-flash held the request 60 s, the round stepped to 3.7-flash,
# which held it 60 s more, and only then a third model wrote the answer. The same minute
# both of those models did not answer 「1+1」 in 25 s either, while four others did in
# 1-8 s. Nothing in a silent connection tells a model that is writing a long tool call
# from one that is not there - but one word does: the same model asked 「1+1」 answers
# in a second when it is alive.
ALIVE_TIMEOUT_S = 4.0
AWAKE_TIMEOUT_S = 3.5


def answers_now(model: str, key: str, timeout: float = ALIVE_TIMEOUT_S) -> Optional[bool]:
    """Ask THIS model one word. True: it answered. False: it did not in `timeout`, or
    said it is busy. None: no verdict (no key, a quota or another refusal, offline)."""
    import json
    import urllib.error
    import urllib.request

    from app.providers import http_client_factory

    if not model or not key:
        return None
    config = {"maxOutputTokens": 8, "temperature": 0}
    thinking = thinking_config(model)
    if thinking:
        config["thinkingConfig"] = thinking
    body = json.dumps({"contents": [{"role": "user", "parts": [{"text": "1+1="}]}],
                       "generationConfig": config}).encode("utf-8")
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=body, method="POST", headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=http_client_factory.urllib_context()) as r:
            r.read()
        return True
    except urllib.error.HTTPError as exc:
        return False if exc.code in (500, 502, 503, 504, 529) else None
    except Exception as exc:  # noqa: BLE001
        return False if _timed_out(exc) else None


def learn_whether_free(key: str, timeout: float = 15.0) -> Optional[bool]:
    """Whether a key is a free one, learned once when it is saved: the paid-only model is
    asked one word, and a free key's refusal names a free-tier quota (「limit: 0」).

    A new user's key was known to be free only after its first free-tier 429, so the
    first sentences of a new install waited on silent models without racing another one
    (measured 2026-11-15: 12.9 s for a scam check that took 2.1 s once the key was known).
    True: free (remembered). False: the paid model answered. None: no verdict."""
    import json
    import urllib.error
    import urllib.request

    from app.providers import http_client_factory

    model = model_router.select_model("gemini", model_router.REASONING, mode=model_router.MODE_QUALITY)
    if not key or not model:
        return None
    body = json.dumps({"contents": [{"role": "user", "parts": [{"text": "1+1="}]}],
                       "generationConfig": {"maxOutputTokens": 8}}).encode("utf-8")
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=body, method="POST", headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=http_client_factory.urllib_context()) as r:
            r.read()
        return False
    except urllib.error.HTTPError as exc:
        if exc.code != 429:
            return None
        text = exc.read().decode("utf-8", "replace")
        refusal = gemini_errors.read(429, text)
        if refusal.free_tier:
            _note_free_tier(refusal)
            return True
        return None
    except Exception:  # noqa: BLE001 - offline: learned later from the first refusal
        return None


def awake_among(models: list, key: str, timeout: float = AWAKE_TIMEOUT_S) -> tuple[str, list]:
    """Ask several models one word at once: (the first that answered, those that did not
    answer in time). "" when none did."""
    from concurrent import futures

    models = [m for m in models if m]
    if not models or not key:
        return "", []
    pool = futures.ThreadPoolExecutor(max_workers=len(models), thread_name_prefix="xiaoyan-awake")
    asked = {pool.submit(answers_now, m, key, timeout): m for m in models}
    first, silent = "", []
    try:
        for done in futures.as_completed(asked, timeout=timeout + 1.5):
            verdict = done.result()
            if verdict is True and not first:
                first = asked[done]
                _answered(first)
                break
            if verdict is False:
                silent.append(asked[done])
    except Exception:  # noqa: BLE001 - nobody answered in time
        pass
    finally:
        pool.shutdown(wait=False)
    return first, silent


def _answered(model: str) -> None:
    """Note that this model answered, so a later walk tries it early."""
    try:
        from app.agent import model_availability

        model_availability.mark_answered("gemini", model)
    except Exception:  # noqa: BLE001 - bookkeeping must not fail a good answer
        pass


def _alive(on_activity) -> None:
    """Tell the loop the request is still in hand (waiting on purpose, or asking another model)."""
    from app.agent.providers.base import ping_waiting

    ping_waiting(on_activity)


def _helper_call_seen(model: str, status: int, answer: Optional[dict] = None) -> None:
    """A helper's request (footage watching, speech, screen reading) in the log and the
    usage ledger. They spend the same free daily allowance as the brain and were
    invisible: another computer's log showed four models already spent at their first
    visible request of the day (2026-11-02)."""
    import logging

    logging.getLogger(__name__).info("helper call model=%s status=%s", model, status)
    if answer and isinstance(answer.get("usageMetadata"), dict):
        from app.runtime import api_usage

        u = answer["usageMetadata"]
        api_usage.record("gemini", model, {"input_tokens": u.get("promptTokenCount"),
                                           "output_tokens": u.get("candidatesTokenCount")})


def _without_thinking_budget(body: bytes) -> bytes:
    """The same request with no thinking budget (a model that refuses one, 400)."""
    import json

    try:
        data = json.loads(body.decode("utf-8"))
    except Exception:  # noqa: BLE001 - not ours to rewrite
        return body
    cfg = data.get("generationConfig") if isinstance(data, dict) else None
    tc = cfg.get("thinkingConfig") if isinstance(cfg, dict) else None
    if not isinstance(tc, dict) or "thinkingBudget" not in tc:
        return body
    tc.pop("thinkingBudget")
    if not tc:
        cfg.pop("thinkingConfig")
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def generate_once(model: str, body: bytes, key: str, timeout: float = 90.0) -> dict:
    """One generateContent call for the helpers outside the brain (watching footage,
    hearing speech) that walks on like the brain does: a model whose free daily
    allowance is spent is remembered and the next free model asked; one a key cannot
    call at all (404, a free 「limit: 0」) is remembered too; a busy one hands over once.
    Returns Google's JSON answer; raises the last refusal."""
    import json
    import urllib.request

    from app.agent import model_availability
    from app.providers import http_client_factory

    from app.agent import cancellation

    if cancellation.mine_cancelled():
        # The task this helper works for was stopped: nothing is sent (P0, 2026-12-04).
        raise TimeoutError("provider request cancelled")
    tried: list[str] = []
    if model in set(model_availability.unusable("gemini")):
        # Known busy / spent / not callable: go straight to one that answers.
        model = _next_free_model(model, helper=True) or model
    retried_without_budget = ""
    while model and model not in tried and len(tried) < 6:
        tried.append(model)
        sent = _without_thinking_budget(body) if model in _NO_THINKING_BUDGET else body
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            data=sent, method="POST", headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=http_client_factory.urllib_context()) as r:
                answer = json.loads(r.read().decode("utf-8"))
            _answered(model)
            if retried_without_budget == model:
                budget_refusal_proved(model)
            _helper_call_seen(model, 200, answer)
            return answer
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                detail = ""
            _helper_call_seen(model, e.code)
            refusal = gemini_errors.read(e.code, detail)       # the same reading the brain uses
            if e.code == 429:
                _note_free_tier(refusal)
            if refusal.kind == gemini_errors.SPEND_CAP:
                raise urllib.error.HTTPError(e.url, e.code, f"{e.reason} {detail[:400]}", e.headers, None) from None
            if refusal.kind == gemini_errors.SPENT_TODAY:
                # `skip=tried`: without it the walk handed back a model already asked this
                # call (its minute was used), the loop ended, and a footage look failed
                # 「no free model left」 with four models unasked (review, 2026-11-11).
                model_availability.mark_spent_today("gemini", model)
                model = _next_free_model(model, skip=tried, helper=True)
                continue
            if refusal.kind == gemini_errors.NOT_CALLABLE:
                model_availability.mark_unusable("gemini", model, "not_callable_with_this_key")
                model = _next_free_model(model, skip=tried, helper=True)
                continue
            if refusal.kind == gemini_errors.MINUTE_USED:
                # Remembered like the brain's, so the next helper call starts past it.
                note_minute_used_up(model, time.time() + min(60.0, refusal.retry_after_s or 60.0))
            if refusal.kind == gemini_errors.NO_THINKING_BUDGET and model not in _NO_THINKING_BUDGET \
                    and retried_without_budget != model and sent != _without_thinking_budget(sent):
                # gemini-3.5-flash-lite refuses a thinking budget with a bare 「invalid argument」.
                # The brain remembered that; the helpers walked onto it and every footage look
                # and caption answered 400 (free key, stability check 2026-11-03). Same model,
                # without the budget, and remembered for every later call once it answers.
                try_without_budget(model)
                retried_without_budget = model
                tried.remove(model)
                continue
            if e.code == 400 and retried_without_budget == model:
                _NO_THINKING_BUDGET.discard(model)   # refused without it too: not the reason
            if e.code == 503:
                model_availability.mark_busy("gemini", model)
            if e.code == 429 or (e.code in (500, 502, 503, 504) and len(tried) == 1):
                model = _next_free_model(model, skip=tried, helper=True)     # this minute's allowance / busy
                continue
            raise urllib.error.HTTPError(e.url, e.code, f"{e.reason} {detail[:400]}", e.headers, None) from None
        except (TimeoutError, OSError) as e:
            # Nothing came back in time: on a free key Google held gemini-3.8-flash / 3.7-flash
            # requests for 90 s while other free models answered in seconds, and one film's
            # footage look and speech waited ~8 minutes on them (2026-10-29). Skip it for a
            # while and ask the next model.
            if not _timed_out(e):
                raise
            model_availability.mark_busy("gemini", model)
            nxt = _next_free_model(model, skip=tried, helper=True)
            if not nxt:
                raise
            model = nxt
    raise urllib.error.HTTPError("", 429, "no free model left today", None, None)


def _retry_after_seconds(err_text: str) -> Optional[float]:
    """從 Gemini 429 錯誤訊息抽出建議等待秒數:'Please retry in 37.3s' 或 'retryDelay":"37s'。"""
    # (Read from RetryInfo.retryDelay when the body is Google's JSON; 「19h53m」 - the day's
    # quota - could not be read at all before and fell through to the short retries.)
    return gemini_errors.read(0, err_text).retry_after_s


# Gemini's function-declaration `parameters` only accept an OpenAPI-subset Schema and
# REJECT (whole request -> HTTP 400) several JSON-Schema shapes Claude/OpenAI tolerate:
# an OBJECT with no `properties`, an ARRAY with no `items`, and an ARRAY whose items
# are an OBJECT with no `properties`. The registry's tool schemas use all three (e.g.
# no-arg tools, data_analyze.groups, make_table.rows/records). `_sanitize_schema`
# below repairs each into an accepted shape — building NEW dicts so the shared
# registry schema is never mutated (Claude/OpenAI keep the original, untouched).
_KEEP_KEYS = ("description", "enum")


def _sanitize_schema(schema: object) -> Optional[dict]:
    """Return a Gemini-valid copy of `schema`, or None if it cannot be represented
    (so the parent drops it). Never mutates the input."""
    if not isinstance(schema, dict):
        return None
    t = schema.get("type")
    if t == "array":
        items = schema.get("items")
        child = _sanitize_schema(items) if isinstance(items, dict) else None
        if isinstance(items, dict) and child is None:
            # items were an unrepresentable object (free-form) -> drop the whole array.
            return None
        out = {"type": "array", "items": child or {"type": "string"}}
        _carry(schema, out)
        return out
    if t == "object" or (t is None and schema.get("properties")):
        props = schema.get("properties") or {}
        clean: dict = {}
        for key, value in props.items():
            cv = _sanitize_schema(value)
            if cv is not None:
                clean[key] = cv
        if not clean:
            return None  # free-form / empty object: unrepresentable as a Gemini property
        out = {"type": "object", "properties": clean}
        req = [r for r in (schema.get("required") or []) if r in clean]
        if req:
            out["required"] = req
        _carry(schema, out)
        return out
    if t in ("string", "integer", "number", "boolean"):
        out = {"type": t}
        _carry(schema, out)
        return out
    return None  # unknown / typeless leaf -> drop


def _carry(src: dict, dst: dict) -> None:
    for k in _KEEP_KEYS:
        if src.get(k) in (None, ""):
            continue
        if k == "enum" and not all(isinstance(v, str) for v in (src.get(k) or [])):
            # Gemini accepts only STRING enums, and one non-string enum anywhere makes
            # it reject the whole tool list (HTTP 400, every declaration) -- so a single
            # integer enum on one tool took down every turn that offered tools. The
            # handler still validates the value; dropping the hint here costs nothing.
            continue
        dst[k] = src[k]


def _sanitize_parameters(schema: object) -> Optional[dict]:
    """Top-level `parameters` for one declaration. A no-arg / empty-object schema
    returns None so the declaration omits `parameters` entirely (a valid no-arg
    function), rather than sending an OBJECT-without-properties that Gemini rejects."""
    if not isinstance(schema, dict) or schema.get("type", "object") == "object":
        props = (schema or {}).get("properties") or {} if isinstance(schema, dict) else {}
        clean: dict = {}
        for key, value in props.items():
            cv = _sanitize_schema(value)
            if cv is not None:
                clean[key] = cv
        if not clean:
            return None
        out = {"type": "object", "properties": clean}
        req = [r for r in (schema.get("required") or []) if r in clean]
        if req:
            out["required"] = req
        return out
    return _sanitize_schema(schema)


def to_gemini_tools(schemas: list[dict]) -> list[dict]:
    """Registry schema -> Gemini function_declarations (one tools entry), sanitized
    so every declaration is a shape Gemini accepts (see `_sanitize_schema`)."""
    decls = []
    for t in (schemas or []):
        decl = {"name": t["name"], "description": t.get("description", "")}
        params = _sanitize_parameters(t.get("parameters_schema"))
        if params is not None:
            decl["parameters"] = params  # omitted entirely for a no-arg tool
        decls.append(decl)
    return [{"function_declarations": decls}] if decls else []


def _new_acc() -> dict:
    # `sigs` holds the per-functionCall thoughtSignature (Gemini 3+ requires it to be echoed back
    # on the next turn, else the follow-up call 400s "missing a thought_signature").
    return {"text": [], "calls": [], "finish": "", "usage": {}, "names": {}, "sigs": []}


def _apply_chunk(data: dict, acc: dict, on_delta=None) -> None:
    """Fold ONE streamed Gemini chunk into the accumulator, calling on_delta with each
    text fragment as it arrives. Pure + offline-testable (no network).

    An `{"error": ...}` chunk inside the 200 stream is raised as a classified
    ProviderStreamError: what streamed before it is not a finished answer."""
    if data.get("error"):
        err = stream_error("gemini", data.get("error"))
        err.raw = data.get("error")          # Google's own object: its quota / retry fields
        raise err
    cand = (data.get("candidates") or [{}])[0]
    for p in (cand.get("content") or {}).get("parts") or []:
        if p.get("text") and not p.get("thought"):
            # (A thought part is the model's reasoning - Gemma 4 sends it in English
            # whatever the setting; it is never the answer.)
            acc["text"].append(p["text"])
            if on_delta is not None:
                try:
                    on_delta(p["text"])
                except Exception:  # noqa: BLE001 progress must not break the call
                    pass
        fc = p.get("functionCall")
        if fc:
            cid = f"call_{len(acc['calls'])}_{fc.get('name', '')}"
            acc["names"][cid] = fc.get("name", "")
            acc["calls"].append(ToolCall(fc.get("name", ""), fc.get("args") or {}, cid))
            # Gemini 3+: keep the thought_signature that rides on this functionCall part, so we can
            # echo it back next turn (REST returns it as camelCase `thoughtSignature`).
            acc["sigs"].append(p.get("thoughtSignature") or p.get("thought_signature"))
    if cand.get("finishReason"):
        acc["finish"] = cand["finishReason"]
    if data.get("usageMetadata"):
        acc["usage"] = data["usageMetadata"]


def _function_name(call_id: str) -> str:
    """The real function name inside a synthesized id (call_<n>_<name>)."""
    match = re.match(r"^call_\d+_(.+)$", call_id or "")
    return match.group(1) if match else ""


def _finalize(acc: dict) -> ProviderResponse:
    full = "".join(acc["text"])
    raw_parts: list[dict] = ([{"text": full}] if full else [])
    sigs = acc.get("sigs") or []
    for i, c in enumerate(acc["calls"]):
        part: dict = {"functionCall": {"name": c.name, "args": c.arguments}}
        sig = sigs[i] if i < len(sigs) else None
        if sig:                          # echo Gemini 3+ thought_signature back next turn
            part["thoughtSignature"] = sig
        raw_parts.append(part)
    # No finishReason: the stream ended before the model finished (connection
    # dropped / server gave up) - honestly incomplete, never a finished answer.
    return ProviderResponse(text=full, tool_calls=acc["calls"],
                            raw={"role": "model", "parts": raw_parts or [{"text": full}]},
                            stop_reason=acc["finish"] or STREAM_INCOMPLETE, usage=acc["usage"])


def _another_model(current: str, skip=()) -> str:
    """A different Gemini model to try once when `current` cannot answer now: the
    fast tier, the vision tier, then the known-good list - never `current`, never one
    already found dead, never one this turn already walked past (`skip`). Without the
    last, a 500 / 502 / 504 from every model - which marks none busy - went round two
    models with no pause until the turn's time ran out (review, 2026-11-11: 40 requests
    in a probe, none slept)."""
    try:
        from app.agent import model_availability

        dead = set(model_availability.unusable("gemini"))
        pool = [model_router.select_model("gemini", model_router.FAST) or "",
                model_router.select_model("gemini", model_router.VISION) or ""]
        pool += model_availability.candidates("gemini", "fast", pool[0])
    except Exception:  # noqa: BLE001 - no list is no second model, never a crash
        return ""
    return next((m for m in pool if m and m != current and m not in dead and m not in skip), "")


class GeminiAgentProvider(BaseAgentProvider):
    name = "gemini"
    TIMEOUT = 30           # fail honestly instead of holding a user task for minutes
                           # 180s timeout is now surfaced honestly (NOT retried ×3)
    # Explicit output budget (thinking + visible for 2.5 models) + a bounded thinking
    # budget so 'thinking' can't starve the visible answer. ~6k+ visible tokens are
    # guaranteed even if thinking maxes out — far more than any normal chat reply.
    MAX_OUTPUT_TOKENS = 8192
    # Halved (使用者:速度再快一點). 2048 thinking tokens still gives Pro real reasoning depth on
    # writing/analysis/publish while cutting ~1.5–2s of latency per Pro turn vs 4096. Flash keeps
    # thinking fully OFF (budget 0). Measured: Pro upgrade made tool turns noticeably slower.
    THINKING_BUDGET = 2048

    def __init__(self, api_key: str, model: Optional[str] = None) -> None:
        self._key = api_key
        # Model ids live only in model_router (rule: no hardcoded model names).
        self.model = model or model_router.default_model("gemini")
        self._system = ""
        self._call_names: dict[str, str] = {}  # synthesized call_id -> function name
        self._fell_back = False  # 免費層打不動 Pro → 本次已自動退回 flash(避免無限循環)
        self._walked: set = set()   # free models walked past this turn (spent minute / day)
        # Asking one model a question about ITSELF (the weekly probe of a new free model):
        # no walking to another model - its answer would prove nothing about this one and
        # would spend that model's allowance.
        self.stay_on_model = False
        # M8-C: an answer that must be JSON of a known shape (the standing assignments' writer
        # and editor) asks Gemini's own JSON mode; None for every other request.
        self.response_schema: Optional[dict] = None

    def _may_walk(self, limit: int) -> bool:
        return not self.stay_on_model and len(self._walked) < limit

    def _stream_endpoint(self) -> str:
        # 金鑰走 x-goog-api-key header,絕不放 URL——例外/log/回應訊息才不可能夾帶金鑰。
        return f"{_BASE}/{self.model}:streamGenerateContent?alt=sse"

    def build_initial_messages(self, system: str, user: str, history=None) -> list[dict]:
        self._system = system or ""
        contents: list[dict] = [{"role": "model" if h["role"] == "assistant" else "user",
                                 "parts": [{"text": h["content"]}]}
                                for h in usable_history(history)]
        contents.append({"role": "user", "parts": [{"text": user}]})
        return contents

    def _generation_config(self, *, with_thinking: bool) -> dict:
        """Explicit output budget so a reply is never silently truncated, and a
        BOUNDED thinking budget so 2.5 'thinking' can't eat the whole output budget
        (problem 1: gemini-2.5-pro burned ~1000+ thinking tokens and cut the visible
        answer mid-word). `maxOutputTokens` covers thinking + visible for 2.5 models,
        so the cap guarantees room for the visible answer."""
        cfg: dict = {"maxOutputTokens": self.MAX_OUTPUT_TOKENS}
        if with_thinking:
            # Flash is fast precisely because we DISABLE its thinking pass; Pro keeps a
            # bounded budget for deep work; Gemma takes a level. Which model gets which is
            # model_router.thinking_mode; a model that refused its budget is asked without.
            thinking = thinking_config(self.model or "", deep_budget=self.THINKING_BUDGET)
            if thinking:
                cfg["thinkingConfig"] = thinking
        return cfg

    def _build_body(self, messages: list[dict], tools: list[dict], *,
                    with_thinking: bool) -> dict:
        body: dict = {"contents": messages,
                      "generationConfig": self._generation_config(with_thinking=with_thinking)}
        if self._system:
            body["system_instruction"] = {"parts": [{"text": self._system}]}
        gtools = to_gemini_tools(tools)
        if self.response_schema and not gtools:
            # M10-J: Gemini refused an empty enum value with a 400 after the request was sent.
            # A schema it would refuse never leaves this computer (raised before any connection).
            from app.agent.providers import gemini_schema

            gemini_schema.check(self.response_schema)
            body["generationConfig"]["responseMimeType"] = "application/json"
            body["generationConfig"]["responseSchema"] = self.response_schema
        if gtools:
            body["tools"] = gtools
            # A wrap-up keeps the declarations (the history holds function calls)
            # but asks for words only.
            mode = "NONE" if self.tool_calls_forbidden() else "AUTO"
            body["tool_config"] = {"function_calling_config": {"mode": mode}}
        return body

    def generate(self, messages: list[dict], tools: list[dict],
                 on_delta=None, on_activity=None) -> ProviderResponse:
        if self.stay_on_model:
            return self._generate(messages, tools, with_thinking=True, on_delta=on_delta,
                                  on_activity=on_activity)
        try:
            from app.agent import model_availability

            if self.model in set(model_availability.unusable("gemini")):
                # Spent today or busy just now: every turn asked it once more and lost
                # a request and a few seconds (free key, 2026-10-29).
                # (Gemma only when this request fits its minute's tokens; a film turn does
                # not, and then the spent model's own answer says the day is used up.)
                # (Sized as it is sent - the system prompt counts toward Gemma's minute.)
                self.model = _next_free_model(
                    self.model,
                    request_bytes=_size_of(self._build_body(messages, tools, with_thinking=True))) or self.model
            # A free key does not start on a model that held its last request (another
            # computer, 2026-11-02: each turn began on gemini-3.8-flash once its busy
            # spell ran out and waited 45 s on it again).
            self.model = model_availability.start_model(
                "gemini", self.model, model_router.free_tier_chain("gemini")) or self.model
            if self.model in minute_used_up():
                # (Sized as it is sent - the system prompt counts toward Gemma's minute.)
                self.model = _next_free_model(
                    self.model,
                    request_bytes=_size_of(self._build_body(messages, tools, with_thinking=True))) or self.model
        except Exception:  # noqa: BLE001 - not knowing keeps the chosen model
            pass
        return self._generate(messages, tools, with_thinking=True, on_delta=on_delta,
                              on_activity=on_activity)

    def step_aside_from_a_stalled_model(self) -> str:
        """The loop gave up waiting on this model with nothing back (a free key's
        gemini-3.8-flash held requests 19-90 s and then answered 503 「high demand」,
        2026-10-29). Remember it as busy for a while and switch to another model the key
        can use; returns the new model, or "" when there is none."""
        from app.agent import model_availability

        stuck = self.model
        model_availability.mark_busy("gemini", stuck)
        self._walked.add(stuck)
        # The next model in line may be just as silent (3.7-flash after 3.8-flash, on
        # every free key measured): the next few are asked one word at once and the round
        # goes to one that answers.
        line, skip = [], set(self._walked)
        for _ in range(4):
            cand = _next_free_model(stuck, skip=skip)
            if not cand or cand in skip:
                break
            skip.add(cand)
            if not model_router.brain_only(cand):
                line.append(cand)
        awake, silent = awake_among(line, getattr(self, "_key", "")) if len(line) > 1 else ("", [])
        for model in silent:
            model_availability.mark_busy("gemini", model)
            self._walked.add(model)
        nxt = awake or _next_free_model(stuck, skip=self._walked) or _another_model(stuck, self._walked)
        if not nxt or nxt == stuck:
            return ""
        if awake:
            logger.info("stalled model left for one that answers now: %s -> %s", stuck, awake)
        self.model = nxt
        return nxt

    def hedge(self) -> Optional["GeminiAgentProvider"]:
        """A copy of this provider on another free model that answers now, to race a round
        this model sits silent on; None when there is none.

        A new install on a free key (2026-11-15): two rounds waited 20 s and 60 s on
        gemini-3.8-flash / 3.7-flash - each answered the one-word check, so the wait went
        on, and then sent nothing - while the next model wrote the same round in 2 s. Free
        key only: on a paid key a long silence is the brain writing a long tool call, and a
        second, lighter model would only write it again, and maybe worse."""
        import copy

        from app.agent import model_availability

        if self.stay_on_model or not model_availability.is_free_key("gemini"):
            return None
        line, skip = [], set(self._walked) | {self.model}
        for _ in range(3):
            cand = _next_free_model(self.model, skip=skip)
            if not cand or cand in skip:
                break
            skip.add(cand)
            if not model_router.brain_only(cand):
                line.append(cand)
        if not line:
            logger.info("silent round not raced: no other free model to ask")
            return None
        awake = awake_among(line, getattr(self, "_key", ""))[0] if len(line) > 1 else line[0]
        if not awake:
            logger.info("silent round not raced: none of %s answers now", line)
            return None
        rival = copy.copy(self)          # the call names and walked models stay shared
        rival.model = awake
        return rival

    def stalled_model_is_alive(self, timeout: float = ALIVE_TIMEOUT_S) -> Optional[bool]:
        """The model this round waits on, asked one word (see answers_now)."""
        return answers_now(self.model, getattr(self, "_key", ""), timeout)

    def _generate(self, messages: list[dict], tools: list[dict], *,
                  with_thinking: bool, on_delta=None, on_activity=None,
                  started_at: Optional[float] = None) -> ProviderResponse:
        """Stream the reply via streamGenerateContent (SSE). Streaming means: text fragments
        reach `on_delta` as they arrive (live reply + early first-sentence for TTS), and there
        is NO single whole-response timeout — the read timeout applies per chunk, so a long
        reply never read-timeouts as long as tokens keep flowing (root-cause fix for the
        multi-minute freeze). The full ProviderResponse is still assembled and returned, so
        the loop is unchanged."""
        import httpx

        from app.agent.providers import retry
        from app.providers import http_client_factory

        body = self._build_body(messages, tools, with_thinking=with_thinking)
        # Per-chunk read timeout (not whole-response): a healthy stream resets it on every
        # chunk; only a real mid-stream stall of TIMEOUT seconds raises (then surfaced honestly).
        request_timeout = self.request_timeout_s(self.TIMEOUT)
        to = httpx.Timeout(connect=min(8.0, request_timeout), read=request_timeout,
                           write=min(20.0, request_timeout), pool=min(8.0, request_timeout))
        started = {"v": False}   # did THIS attempt emit/parse content (→ never retry, no dupes)
        started_at = time.monotonic() if started_at is None else started_at

        def _call() -> ProviderResponse:
            started["v"] = False
            if self.request_cancelled():
                # The turn is over (stopped / abandoned after a stall): never send.
                raise TimeoutError("provider request cancelled")
            acc = _new_acc()
            with http_client_factory.make_httpx_client(timeout=to) as client:
                with client.stream("POST", self._stream_endpoint(), json=body,
                                   headers={"Content-Type": "application/json",
                                            "x-goog-api-key": self._key}) as resp:
                    if resp.status_code != 200:
                        detail = resp.read().decode("utf-8", "replace").strip()
                        # Preserve .code so retry classifies 4xx as non-transient; the key
                        # travels in a header (never URL/message), so this can't leak it.
                        # (Kept long enough to hold Google's whole error object: cut at
                        # 800 characters its quota and retry fields were lost and only the
                        # words in the message could be read.)
                        raise urllib.error.HTTPError(
                            "gemini:streamGenerateContent", resp.status_code,
                            (detail[:_ERROR_BODY_KEPT] or f"HTTP {resp.status_code}"), None, None)
                    for line in resp.iter_lines():
                        if self.request_cancelled():
                            raise TimeoutError("provider request cancelled")
                        if not line or not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if not payload or payload == "[DONE]":
                            continue
                        try:
                            data = json.loads(payload)
                        except Exception:  # noqa: BLE001 — skip a malformed keep-alive line
                            continue
                        try:
                            _apply_chunk(data, acc, on_delta)
                        except ProviderStreamError as se:
                            # 「This model is currently experiencing high demand」 arrives as
                            # an error event inside a 200 stream as often as a 503. Before
                            # anything was said it is the same answer, and gets the same walk
                            # to a free model; it was retried on the busy model and the turn
                            # failed with the finished search thrown away (free-key benchmark,
                            # 2026-11-05).
                            if started["v"] or acc["text"] or acc["calls"]:
                                raise
                            raw = getattr(se, "raw", None)
                            said = (json.dumps({"error": raw}, ensure_ascii=False)
                                    if isinstance(raw, dict) else str(se))
                            raise urllib.error.HTTPError(
                                "gemini:streamGenerateContent", se.status_code,
                                said[:_ERROR_BODY_KEPT], None, None) from se
                        if on_activity is not None:
                            try:
                                on_activity()
                            except Exception:  # noqa: BLE001 progress must not break the call
                                pass
                        if acc["text"] or acc["calls"]:
                            started["v"] = True
            if not self.request_cancelled():
                # Shared bookkeeping is written only by a request whose turn is still
                # live; an abandoned stream must not overwrite the next one's. Tool
                # results also recover the name from the id itself (_function_name).
                self._call_names.update(acc["names"])
                _answered(self.model)
                if getattr(self, "_dropped_thinking_for", "") == self.model:
                    budget_refusal_proved(self.model)     # answered without the budget
                    self._dropped_thinking_for = ""
            return _finalize(acc)

        # Retry ONLY a transient failure that happened BEFORE any content streamed (so a
        # partially-streamed reply is never re-emitted as a duplicate). A read timeout is
        # non-retryable (re-waiting is pointless) and surfaces honestly via the loop.
        attempt = 0
        # Models whose MINUTE's allowance ran out during this call, and when they answer
        # again. Right after the 16:00 reset every free model was either busy (503) or
        # out of this minute's 5 requests, and the walk ended on a busy model, backing
        # off on it until the turn failed - while a minute-limited one would have
        # answered within the minute (free-key check, 2026-11-03).
        minute_limited: dict[str, float] = {}
        while True:
            try:
                return _call()
            except urllib.error.HTTPError as e:
                if self.request_cancelled():
                    # This request was given up on (the round went to another model, or
                    # the owner stopped it): `self.model` is no longer the model it asked,
                    # and its late 503 / 429 / 404 would be written against the new one
                    # (review, 2026-11-11).
                    raise
                code = getattr(e, "code", None)
                # A model that doesn't support thinkingConfig 400s on it — retry ONCE
                # without thinking (maxOutputTokens still applies).
                # gemini-3.5-flash-lite answers a thinkingBudget it does not take with a bare
                # 「Request contains an invalid argument」 (measured on a free key, 2026-10-29) -
                # the person was told 「請求沒被接受」. The model is remembered and asked again
                # without it; other models keep their setting.
                # What the refusal says, read once (gemini_errors: Google's own fields first).
                refusal = gemini_errors.of(e)
                if with_thinking and refusal.kind == gemini_errors.NO_THINKING_BUDGET \
                        and self.model not in _NO_THINKING_BUDGET and not started["v"]:
                    try_without_budget(self.model)
                    self._dropped_thinking_for = self.model
                    body = self._build_body(messages, tools, with_thinking=with_thinking)
                    continue
                if code == 400 and getattr(self, "_dropped_thinking_for", "") == self.model:
                    # Refused without it too: the setting was not the reason - keep it.
                    _NO_THINKING_BUDGET.discard(self.model)
                    self._dropped_thinking_for = ""
                # 免費層打不動 Pro/Preview(429 quota)→ 自動退回 flash 再試一次,讓免費也能用,
                # 不讓整個任務失敗。付費有 Pro 額度者則正常用 Pro,不受影響。
                # A model a free key cannot call at all answers 404 (not found for this
                # key) as well as 429 (a free-tier limit of 0); a busy one answers 503
                # 「currently experiencing high demand」 - measured on gemini-3.8-flash, the
                # brain, with a new AQ. key, while 3.5-flash answered at once. Each goes
                # once to ANOTHER model: the fast tier is often the same model as the
                # brain, so 「fall back to fast」 had nowhere to go.
                if code == 429:
                    _note_free_tier(refusal)
                if refusal.kind == gemini_errors.SPEND_CAP:
                    raise                     # the whole key is paused: no other model will answer
                if refusal.kind == gemini_errors.SPENT_TODAY:
                    # Today's free allowance on this model is spent: remember it until
                    # the reset and walk on to the next free model, no waiting.
                    from app.agent import model_availability

                    model_availability.mark_spent_today("gemini", self.model)
                    self._walked.add(self.model)
                    nxt = _next_free_model(self.model, skip=self._walked, request_bytes=_size_of(body))
                    if nxt and not started["v"] and not self.request_cancelled() and self._may_walk(7):
                        self.model = nxt
                        body = self._build_body(messages, tools, with_thinking=with_thinking)
                        _alive(on_activity)
                        continue
                    raise
                if refusal.kind == gemini_errors.MINUTE_USED and not started["v"] and not self.request_cancelled():
                    # This minute's allowance on this model is used (a free key gets 5 a
                    # minute per model): the next free model has its own - no 60 s wait.
                    minute_limited[self.model] = time.time() + min(
                        60.0, refusal.retry_after_s or 60.0)
                    note_minute_used_up(self.model, minute_limited[self.model])
                    self._walked.add(self.model)
                    nxt = _next_free_model(self.model, skip=self._walked, request_bytes=_size_of(body))
                    if nxt and self._may_walk(7):
                        self.model = nxt
                        body = self._build_body(messages, tools, with_thinking=with_thinking)
                        _alive(on_activity)
                        continue
                if code == 429 and model_router.brain_only(self.model):
                    # The last resort refused (its minute's tokens): every Gemini model was
                    # already spent, so neither falling back nor waiting can help.
                    raise
                busy = refusal.kind == gemini_errors.BUSY
                if code in (503, 529):
                    from app.agent import model_availability

                    model_availability.mark_busy("gemini", self.model)
                model_unavailable = refusal.kind == gemini_errors.NOT_CALLABLE
                if model_unavailable:
                    # Pro on a free key answers 「limit: 0」 every time: remembered, so the
                    # next turn does not spend a request finding out again.
                    from app.agent import model_availability

                    model_availability.mark_unusable("gemini", self.model, "not_callable_with_this_key")
                # A plain per-minute 429 keeps its old rule (flash once, else wait the
                # seconds Google names); only busy or closed models go to ANOTHER model.
                flash = model_router.select_model("gemini", model_router.FAST)
                if busy or model_unavailable:
                    # The whole free chain first: on a free key whose usual models were
                    # spent or busy, `_another_model` found nothing, Pro (「limit: 0」) was
                    # retried four times and a plain writing request failed while
                    # 3-flash-preview, the lite models and Gemma still had allowance
                    # (free-key stability check, 2026-11-03).
                    self._walked.add(self.model)
                    other = (_next_free_model(self.model, skip=self._walked, request_bytes=_size_of(body))
                             or _another_model(self.model, self._walked))
                else:
                    other = flash if code == 429 and self.model != flash else ""
                # A busy model walks on as far as the chain goes (each is marked busy, so
                # none is asked twice): one hop only left the turn backing off on the
                # second busy model while others were free (2026-11-03).
                if (other and not started["v"]
                        and (not self._fell_back or model_unavailable or busy) and not self.request_cancelled()
                        and self._may_walk(8)):
                    self._fell_back = True
                    self.model = other
                    body = self._build_body(messages, tools, with_thinking=with_thinking)
                    _alive(on_activity)
                    continue
                if model_unavailable:
                    raise                     # this key cannot call it: retrying cannot help
                if busy and minute_limited and not started["v"] and not self.request_cancelled():
                    # Nothing left to walk to and this one is busy: wait for the model whose
                    # minute comes back first rather than back off on a busy one.
                    back_model, back_at = min(minute_limited.items(), key=lambda kv: kv[1])
                    wait = max(1.0, back_at - time.time())
                    if (wait <= retry.MAX_TOLD_WAIT_S + 15
                            and wait + 0.5 <= self.wait_budget_s(started_at, kept_alive=on_activity is not None)):
                        minute_limited.pop(back_model, None)
                        self.sleep_alive(wait + 0.5, alive=on_activity)
                        self.model = back_model
                        body = self._build_body(messages, tools, with_thinking=with_thinking)
                        continue
                # 429 免費層(每分鐘上限,如 flash 5 req/min):Google 會在錯誤裡給「retry in Xs」。
                # 多步驟任務(navigate→snapshot→…)一分鐘內就會超過 5 次 → 若不等,整個任務就斷。
                # 所以【尊重伺服器建議的等待秒數】等一次(上限 retry.MAX_TOLD_WAIT_S 避免無限久),
                # 讓 per-minute 額度回補後把任務接著跑完。付費/額度足夠者根本不會進這裡。
                # The wait is taken only when it fits inside what the turn can still
                # afford; otherwise the 429 is raised as what it is (a rate limit), not
                # left to surface as 「想太久」 when the stall timer fires mid-sleep,
                # and no retry is sent after the turn has already answered.
                # No other model to go to: the one retry policy every provider shares decides
                # (providers/retry.py) - the wait Google names for a minute's 429, backoff for
                # a busy server, nothing once anything has streamed - with the delay read from
                # Google's own RetryInfo.
                failure = retry.classify(e, retry_after_s=refusal.retry_after_s)
                wait = retry.decide(failure, attempt=attempt, started=started["v"],
                                    budget_s=self.wait_budget_s(started_at, kept_alive=on_activity is not None))
                if wait is None:
                    raise
                retry.note_retry(self.name, self.model, failure, wait, attempt)
                attempt += 1
                self.sleep_alive(wait, alive=on_activity)
                continue
            except Exception as e:  # noqa: BLE001
                failure = retry.classify(e)
                wait = retry.decide(failure, attempt=attempt, started=started["v"],
                                    budget_s=self.wait_budget_s(started_at))
                if wait is None:
                    raise
                retry.note_retry(self.name, self.model, failure, wait, attempt)
                attempt += 1
                self.sleep_alive(wait)

    def append_assistant(self, messages: list[dict], resp: ProviderResponse) -> None:
        raw = resp.raw if isinstance(resp.raw, dict) and resp.raw.get("parts") else None
        if raw is None:
            parts = ([{"text": resp.text}] if resp.text else []) + [
                {"functionCall": {"name": c.name, "args": c.arguments}} for c in resp.tool_calls]
            raw = {"role": "model", "parts": parts}
        # An empty text part is rejected; a model turn with nothing in it is not
        # appended at all.
        parts = [p for p in raw.get("parts") or []
                 if not (set(p) <= {"text", "thoughtSignature", "thought_signature"}
                         and not str(p.get("text") or "").strip())]
        if not parts:
            return
        messages.append({**raw, "parts": parts})

    def append_tool_results(self, messages: list[dict], outcomes: list[dict]) -> None:
        parts: list[dict] = []
        for o in outcomes:
            call_id = str(o.get("call_id") or "")
            # The real function name: from the outcome, from this instance's record,
            # or from the synthesized id itself - a provider rebuilt for a
            # confirmation resume has no record, and the id carried the raw
            # 'call_0_file_write' into functionResponse.name.
            name = (str(o.get("name") or "") or self._call_names.get(call_id, "")
                    or _function_name(call_id) or call_id)
            content = o.get("content", "")
            try:
                resp_obj = json.loads(content) if isinstance(content, str) else content
            except Exception:  # noqa: BLE001
                resp_obj = {"result": content}
            if not isinstance(resp_obj, dict):
                resp_obj = {"result": resp_obj}
            parts.append({"functionResponse": {"name": name, "response": resp_obj}})
        if parts:
            # Gemini REST sends function responses back under a user turn.
            messages.append({"role": "user", "parts": parts})

    def append_user_nudge(self, messages: list[dict], text: str) -> None:
        messages.append({"role": "user", "parts": [{"text": text}]})
