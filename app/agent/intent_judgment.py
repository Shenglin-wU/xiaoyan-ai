"""Semantic intent judgment — let the MODEL decide what the user really wants.

The deterministic keyword classifier (publish_intent) false-positives read-only
tasks as publishing: 「去FB讀我的發文，記錄我的發文風格」contains the noun 發文
(posts) and gets misread as the verb 發文 (publish). Adding more keyword rules
just moves the failure to the next unseen phrasing. So intent is decided by the
model from the WHOLE sentence's meaning — not by string matching.

judge() asks the model for a small structured judgment:
  - goal:                    one sentence, the model's own words
  - has_external_side_effect: does completing this need publish/send/pay/mail?
  - expected_outcome:        what the user expects to SEE when done

It is honest and offline-safe: with no provider/key it returns source="unavailable"
and the caller keeps the deterministic behavior (no fabricated judgment). The model
call is injectable for tests. The prompt gives the model a CONCEPT to reason with
(reading existing content vs creating-and-publishing new content), never a keyword
list to match.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional

from app.logging_setup import get_logger

logger = get_logger("app.agent.intent_judgment")

_PROMPT = (
    "你是意圖判斷器。讀使用者這句話，判斷他『這一次』真正想達成什麼，"
    "以及完成這件事需不需要做出會造成外部後果的動作（對外發布、送出、寄送、付款等）。"
    "請從整句的語意判斷，不要只看單一字詞——同一個詞在不同語境意義不同。"
    "核心區分：『讀取／檢視／分析既有的內容』是想得到一份結果，本身不需要對外發布；"
    "『產生並對外送出新的內容』才需要。只輸出 JSON，格式：\n"
    "{\"goal\":\"用一句話描述使用者真正想要的（你自己的話）\","
    "\"has_external_side_effect\":true 或 false,"
    "\"expected_outcome\":\"完成時使用者預期看到什麼（例如一份分析結果，或一篇已發布的貼文）\"}\n"
    "使用者這句話：「{message}」"
)


def parse_judgment(text: str) -> Optional[dict[str, Any]]:
    """Extract + validate the model's JSON judgment. Pure. None if unparseable."""
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return None
    if "has_external_side_effect" not in data:
        return None
    se = data.get("has_external_side_effect")
    if isinstance(se, str):
        se = se.strip().lower() in ("true", "1", "yes", "是", "需要")
    return {
        "goal": str(data.get("goal", "")).strip(),
        "has_external_side_effect": bool(se),
        "expected_outcome": str(data.get("expected_outcome", "")).strip(),
    }


JUDGE_TIMEOUT_S = 4.0


def make_caller(provider) -> Callable[[str], Optional[str]]:
    """Adapt an agent provider into a one-shot prompt->text caller for judge().

    The caller goes through the SAME provider object the agent loop uses, so test
    suites that neutralise the provider also neutralise the intent judgment (no
    stray network calls), and a transient error just yields None (unavailable)."""

    def _call(prompt: str) -> Optional[str]:
        if provider is None:
            return None
        # A yes/no reading of one sentence, asked of the LIGHT model with a short wait: on
        # the brain model it took 2.3 s median before every posting turn started (speed
        # review; owner chose speed, 2026-11-07). No answer in time = unavailable, and
        # the keyword reading stands - as it always did on a failure.
        from app.agent import model_router
        from app.agent.providers import base as _base

        before = getattr(provider, "model", None)
        try:
            light = model_router.light_model(str(getattr(provider, "name", "") or ""))
        except Exception:  # noqa: BLE001
            light = None
        names = ("cancel_event", "timeout_s", "deadline_at", "forbid_tool_calls")
        bound = {n: getattr(_base._REQUEST, n) for n in names if hasattr(_base._REQUEST, n)}
        try:
            if light and before is not None:
                provider.model = light
            _base.bind_request(timeout_s=JUDGE_TIMEOUT_S)
            resp = provider.generate(provider.build_initial_messages("", prompt, []), [])
            return getattr(resp, "text", None)
        except Exception as e:  # noqa: BLE001
            logger.info("intent judgment call failed: %s", e)
            return None
        finally:
            _base.clear_request()
            for n, v in bound.items():           # whatever the turn had bound stays bound
                setattr(_base._REQUEST, n, v)
            if light and before is not None:
                provider.model = before

    return _call


def judge(message: str, *, llm_call: Optional[Callable[[str], Optional[str]]] = None) -> dict[str, Any]:
    """Return {goal, has_external_side_effect, expected_outcome, source}.

    The caller MUST supply the model (llm_call) — there is no implicit default, so
    understand() never makes a network call on its own and the offline test suite
    stays offline. Production passes ``default_llm_call``; tests inject a stub. With
    no caller, or no usable reply, returns source="unavailable" (the caller then
    keeps the deterministic behavior — never a fabricated judgment)."""
    text = (message or "").strip()
    unavailable = {"goal": "", "has_external_side_effect": None, "expected_outcome": "",
                   "source": "unavailable"}
    if not text or llm_call is None:
        return unavailable
    raw = llm_call(_PROMPT.replace("{message}", text))  # replace (not format): prompt has JSON braces
    parsed = parse_judgment(raw or "")
    if parsed is None:
        return unavailable
    parsed["source"] = "model"
    return parsed
