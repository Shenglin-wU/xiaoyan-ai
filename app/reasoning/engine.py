"""Ask a model to understand something, with every guard in one place (M8-A).

    result = ask(Task(...), mode="simulated" | "ai")

`simulated`: the task's own stand-in answers the very request a model would get. Recorded
in the budget ledger as simulated (no cost), labelled 模擬 everywhere.
`ai`: the existing provider layer (app/agent/providers, built through
app/social/ai_writer._real_provider so the tests' stand-in and the pinned-model rule are
the same as the writer's), the owner's ONE provider + model from the budget settings,
never walking to another model, never sent unless app/runtime/ai_budget accepts the worst
case (prompt + the provider's whole output allowance) within today's and this month's
limits. Real AI is off and both limits are 0 by default - so `ai` is refused with a reason
until the owner switches it on.

Whatever happens the caller gets a Result: ok with validated data, or not ok with a
reason and a message in plain Chinese. Never raises for a model's misbehaviour.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

SIMULATED, AI = "simulated", "ai"


class InvalidAnswer(ValueError):
    """The model answered, but not in the agreed shape (raised by a task's validator)."""


@dataclass
class Task:
    name: str                                  # e.g. "social_editor"; the ledger's purpose
    system: str
    user: str
    validate: Callable[[dict], dict]           # cleaned data, or raise InvalidAnswer
    stand_in: Callable[[str, str], str]        # (system, user) -> answer text, for `simulated`
    ref: str = ""                              # what it is about, for the ledger
    schema: Optional[dict] = None              # the answer's shape, for providers with a native JSON mode
    # M10-K: a lower output allowance than the provider's own, for a short structured answer. It
    # lowers the worst case the budget reserves; the provider is asked for no more than this.
    max_output_tokens: Optional[int] = None


@dataclass
class Result:
    ok: bool
    data: dict = field(default_factory=dict)
    reason: str = ""
    message: str = ""
    meta: dict = field(default_factory=dict)
    raw: str = ""


def tokens(text: str) -> int:
    from app.social import ai_writer

    return ai_writer.tokens(text)


REPAIRS_ZH = {"code_fence": "去掉了包住 JSON 的 ``` 標記", "surrounding_text": "去掉了 JSON 前後多出來的文字",
              "raw_newlines": "字串裡有沒跳脫的換行，照原樣讀成換行"}


def read_json_repaired(text: str) -> tuple[dict, list[str]]:
    """(the answer's JSON object, the repairs made). Only repairs that cannot change what
    the answer says (M8-C): a ``` fence around it, text before or after the object, and line
    breaks typed straight into a string (M8-B, W2) - read as the line breaks they are.
    Anything else that does not parse is InvalidAnswer, with the reason."""
    repairs: list[str] = []
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
        repairs.append("code_fence")
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise InvalidAnswer("回答不是約定的 JSON 格式")
    if m.group(0) != raw.strip():
        repairs.append("surrounding_text")
    body = m.group(0)
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        if not exc.msg.startswith("Invalid control character"):
            raise InvalidAnswer(f"回答的 JSON 讀不出來（{exc.msg}）") from None
        try:
            data = json.loads(body, strict=False)          # newlines / tabs inside strings, nothing else
        except json.JSONDecodeError as exc2:
            raise InvalidAnswer(f"回答的 JSON 讀不出來（{exc2.msg}）") from None
        repairs.append("raw_newlines")
    if not isinstance(data, dict):
        raise InvalidAnswer("回答不是一個 JSON 物件")
    return data, repairs


def read_json(text: str) -> dict:
    return read_json_repaired(text)[0]


def worst_case_usd(model: str, system: str, user: str, output_cap: int) -> Optional[float]:
    """The most one request could cost: the prompt plus the whole output allowance."""
    from app.runtime import ai_budget

    return ai_budget.cost(model, tokens(system + user), output_cap)


class _StandInProvider:
    name, model, simulated = "simulated", "simulated-ai", True

    def __init__(self, answer: Callable[[str, str], str]) -> None:
        self._answer = answer

    def build_initial_messages(self, system: str, user: str, history=None) -> list[dict]:
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def generate(self, messages: list[dict], tools: list[dict], on_delta=None, on_activity=None):
        from app.agent.providers.base import ProviderResponse

        system = str(messages[0].get("content") or "")
        user = str(messages[-1].get("content") or "")
        text = self._answer(system, user)
        return ProviderResponse(text=text, usage={"input_tokens": tokens(system + user), "output_tokens": tokens(text)})


def limit_output(provider: Any, cap: int, wanted: Optional[int]) -> int:
    """The output allowance for this request: the task's own, when lower than the provider's.
    Set on THIS provider object only (the attribute the provider reads when it builds a request)."""
    if not isinstance(wanted, int) or wanted <= 0 or wanted >= cap:
        return cap
    for attr in ("MAX_OUTPUT_TOKENS", "MAX_TOKENS"):
        if isinstance(getattr(provider, attr, None), int):
            setattr(provider, attr, wanted)
            return wanted
    return cap


def ask(task: Task, *, mode: str) -> Result:
    from app.runtime import ai_budget
    from app.social import ai_writer

    est_in = tokens(task.system + task.user)
    meta: dict[str, Any] = {"mode": mode, "simulated": mode == SIMULATED, "input_tokens_est": est_in}
    if task.schema:
        # M10-J: a response schema the service would refuse is never sent - not in a real
        # request, and not in a simulated one either (a rehearsal must fail where a run would).
        from app.agent.providers import gemini_schema

        found = gemini_schema.problems(task.schema)
        if found:
            meta["schema_problems"] = found[:5]
            return Result(False, reason="response_schema_invalid", meta=meta,
                          message="要求 AI 回答的格式定義不合規定，這個請求沒有送出")
    if mode == SIMULATED:
        provider: Any = _StandInProvider(task.stand_in)
        provider_name, model = "simulated", provider.model
    elif mode == AI:
        s = ai_budget.settings()
        provider_name, model = str(s.get("provider") or ""), str(s.get("model") or "")
        meta.update(provider=provider_name, model=model)
        if not provider_name or not model:
            return Result(False, reason="no_model_pinned", meta=meta,
                          message="還沒有在預算設定選定 AI 的服務和模型，AI 判斷沒有進行")
        verdict = ai_budget.check(model, est_in, 0)
        if not verdict["ok"]:
            return Result(False, reason=verdict["reason"], message=verdict["message"], meta=meta)
        try:
            provider = ai_writer._real_provider(provider_name, model)
        except ai_writer.WriterError as exc:
            return Result(False, reason=exc.reason, message=exc.message, meta=meta)
        cap = ai_writer._output_cap(provider)
        if cap is None:
            return Result(False, reason="cost_unknown", meta=meta,
                          message=f"{provider_name} 沒有輸出長度上限，費用無法事先控制，所以沒有發出請求")
        cap = limit_output(provider, cap, task.max_output_tokens)
        meta["output_cap"] = cap
        verdict = ai_budget.check(model, est_in, cap)
        meta["worst_case_usd"] = verdict.get("est_usd")
        if not verdict["ok"]:
            return Result(False, reason=verdict["reason"], message=verdict["message"], meta=meta)
    else:
        return Result(False, reason="no_ai", message="這個工作沒有開啟 AI 判斷", meta=meta)
    if task.schema and hasattr(provider, "response_schema"):
        provider.response_schema = task.schema           # native JSON mode where the provider has one
    messages = provider.build_initial_messages(task.system, task.user)
    from app.agent.providers.gemini_schema import ResponseSchemaInvalid

    try:
        response = provider.generate(messages, [])
    except ResponseSchemaInvalid as exc:            # refused on this computer: nothing was sent
        meta["schema_problems"] = exc.problems[:5]
        return Result(False, reason="response_schema_invalid", meta=meta,
                      message="要求 AI 回答的格式定義不合規定，這個請求沒有送出")
    except Exception as exc:  # noqa: BLE001 - a failing service is a reason, not a crash
        if mode == AI:
            ai_budget.record(provider=provider_name, model=model, usage=None, purpose=task.name,
                             est_input_tokens=est_in, est_output_tokens=0, ref=task.ref)
        return Result(False, reason="ai_failed", meta=meta, message=f"AI 服務這次沒有回應（{type(exc).__name__}）")
    text = str(getattr(response, "text", "") or "")
    actual = str(getattr(provider, "model", model) or model)
    entry = ai_budget.record(provider=provider_name, model=actual, usage=dict(getattr(response, "usage", None) or {}),
                             purpose=task.name, simulated=(mode == SIMULATED), est_input_tokens=est_in,
                             est_output_tokens=tokens(text), ref=task.ref,
                             stand_in=bool(getattr(provider, "stand_in", False)))
    meta.update(model=actual, input_tokens=entry["input_tokens"], output_tokens=entry["output_tokens"],
                usd=entry["usd"], estimated=entry["estimated"])
    if mode == AI and actual != model:
        return Result(False, reason="model_changed", meta=meta, raw=text,
                      message=f"AI 服務改用了別的模型（{actual}），不是你核准的 {model}；這次的判斷不採用")
    try:
        parsed, repairs = read_json_repaired(text)
        meta["repairs"] = [REPAIRS_ZH[r] for r in repairs]
        data = task.validate(parsed)
    except InvalidAnswer as exc:
        return Result(False, reason="ai_invalid", meta=meta, raw=text,
                      message=f"AI 的回答不能用：{exc}。這次改用規則判斷")
    except (KeyError, TypeError, ValueError, AttributeError) as exc:      # an odd shape the validator tripped on
        return Result(False, reason="ai_invalid", meta=meta, raw=text,
                      message=f"AI 的回答格式不對（{type(exc).__name__}）。這次改用規則判斷")
    return Result(True, data=data, meta=meta, raw=text)
