# KEEP (stage-2 deep_deadcode_review): general strategy-switch controller (composes
# strategy_planner + execution_budget). Retained pending a planner integration; the live
# path uses the worker's action_recovery + media_task_flow. Not on the formal path yet.
"""Strategy Controller (開發指令 §2, §14).

The brief's concrete complaint: when an action repeats without progress the agent
USED to stop with 「重複嘗試同一動作仍未成功，先停下來。你可以換個說法再試一次。」
— pushing a technical problem back onto a user who already stated the goal.

This controller turns a repeated/failed action into a STRATEGY decision instead:
mark the failing candidate/strategy dead, re-observe the stage, switch
selector/frame/dialog/channel (and, when an authorized official API exists,
switch to it). It only stops when every reasonable strategy is exhausted.

Composes strategy_planner (the ladder) + execution_budget (the limits). Pure +
offline-testable. A hint to the loop; the LLM stays the decision maker.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agent import strategy_planner

# Decision actions the loop/model can take.
RETRY_RECOVER = "retry_with_recovery"     # let the worker's generic recovery try alternatives
REOBSERVE = "reobserve_stage"             # snapshot / inspect dialogs again, re-derive stage
SWITCH_STRATEGY = "switch_strategy"       # move to the next channel/strategy on the ladder
SWITCH_API = "switch_to_official_api"     # an authorized official API is available
STOP = "stop"                             # every reasonable strategy is exhausted


def decide_next(*, plan_state: dict[str, Any], switches_done: int,
                repeated: bool, candidate_failed: bool,
                budget_stop: bool = False,
                official_api_available: bool = False,
                last_error: str = "") -> dict[str, Any]:
    """Decide the next move after an action failed or repeated.

    Returns {action, strategy, stop, reason, message} where `message` is an
    honest, user-friendly line (never 「換個說法」)."""
    plan_state = plan_state or {}

    # Hard budget exhaustion is the only place we genuinely stop on limits.
    if budget_stop and strategy_planner.exhausted(plan_state, switches_done):
        return _d(STOP, None, True, "budget_and_strategies_exhausted",
                  "我已經用了幾種方式都沒能完成，先停下來，避免一直空轉。")

    # An authorized official API beats fighting a blocked UI.
    if (repeated or candidate_failed) and official_api_available:
        return _d(SWITCH_API, strategy_planner.OFFICIAL_STRUCTURED, False,
                  "switch_to_official_api",
                  "這條路卡住了，我改用比較可靠的官方資料來源繼續。")

    # First failure of a candidate: re-observe and let generic recovery try
    # alternatives (wait overlay / scroll / keyboard / dom-dispatch) — NOT a 3rd
    # identical click.
    if candidate_failed and not repeated:
        return _d(RETRY_RECOVER, plan_state.get("primary_strategy"), False,
                  "recover_then_reobserve",
                  "剛剛那一下被擋住了，我換個方式再試一次。")

    # Repeated without progress → switch strategy if the ladder has a next rung.
    nxt = strategy_planner.next_strategy(plan_state, switches_done)
    if nxt is not None:
        return _d(SWITCH_STRATEGY, nxt, False, "switch_to_next_strategy",
                  "這個方法一直卡住，我換另一種做法繼續。")

    # No more strategies but we have not blown the budget → re-observe once more.
    if not strategy_planner.exhausted(plan_state, switches_done):
        return _d(REOBSERVE, plan_state.get("primary_strategy"), False,
                  "reobserve_stage", "我先重新看一下目前的狀態，再決定下一步。")

    return _d(STOP, None, True, "all_strategies_exhausted",
              "我試了幾種可行的方法都沒能完成，先停下來，沒有假裝成功。")


def _d(action: str, strategy: Optional[str], stop: bool, reason: str,
       message: str) -> dict[str, Any]:
    return {"action": action, "strategy": strategy, "stop": stop,
            "reason": reason, "message": message}
