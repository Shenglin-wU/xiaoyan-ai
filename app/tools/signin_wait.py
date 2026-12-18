"""Hand a sign-in over to the owner, then carry on (app/browser/runtime_router.py).

A site asking for a login, a one-time code or a captcha ended the turn: 「請先登入，
登入後跟我說」. `browser_wait_for_signin` fronts the browser, tells the owner what it is
waiting for, and reads the page (accessibility only, no model calls) until the wall is
gone; the turn then goes on from where it was. 小言 never types a password or a code.
"""

from __future__ import annotations

from app.browser import runtime_router
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

MAX_WAIT_S = 300.0


def _available() -> bool:
    try:
        from app.browser import windows_uia_bridge

        return windows_uia_bridge.full_tree_available()
    except Exception:  # noqa: BLE001
        return False


def _report(text: str) -> None:
    try:
        from app.agent import progress_bus

        progress_bus.report(text)
    except Exception:  # noqa: BLE001
        pass


def _cancelled() -> bool:
    try:
        from app.agent import cancellation

        return cancellation.active_cancelled()
    except Exception:  # noqa: BLE001
        return False


_WALLS = {"login_required": "登入", "two_factor_required": "兩步驟驗證碼", "captcha_detected": "機器人驗證"}


def _wait(payload: dict) -> ToolResult:
    timeout = max(30.0, min(float(payload.get("timeout_s") or 240), MAX_WAIT_S))
    site = str(payload.get("site") or "").strip()[:30]
    _report(f"請在瀏覽器{('的 ' + site) if site else ''}完成登入，我不會碰你的帳號密碼；好了我會自己接著做")
    r = runtime_router.wait_for_owner_signin(timeout_s=timeout, report=_report, is_cancelled=_cancelled)
    waited = float(r.get("waited_s") or 0)
    data = {"waited_s": waited, "wall": r.get("wall", "")}
    if r.get("success"):
        if r.get("note") == "no_wall":
            return results.ok("頁面上沒有看到登入或驗證畫面，可以直接繼續。", data, executed=True, verified=True,
                              verification_evidence=["no_sign_in_wall"])
        what = _WALLS.get(str(r.get("wall")), "登入")
        return results.ok(f"使用者已經完成{what}（等了 {int(waited)} 秒），頁面已經離開登入畫面，接著做原本的事。",
                          data, executed=True, verified=True, verification_evidence=["sign_in_wall_gone"])
    if r.get("error_type") == "signin_timeout":
        out = results.fail("signin_timeout",
                           f"等了 {int(waited)} 秒，登入畫面還在。跟使用者說：登入好之後再叫我一次，我就從這裡接著做。",
                           data=data)
        out.executed = True
        return out
    return results.fail(r.get("error_type") or "wait_failed", r.get("error_message") or "沒辦法等待登入。",
                        data=data)


def _map(args: dict) -> dict:
    return {"timeout_s": args.get("timeout_s"), "site": args.get("site") or ""}


register(ToolSpec(
    name="browser_wait_for_signin", capability_category="browser",
    description=("網頁要求登入、輸入驗證碼或機器人驗證時用：把瀏覽器移到前面、告訴使用者去完成登入，"
                 "然後一直看頁面（不花 AI 額度），登入畫面消失就回來，接著做原本的事。"
                 "小言絕不輸入帳號、密碼或驗證碼。snapshot 的 obstruction 是 login_required / "
                 "two_factor_required / captcha_detected，或工具回 login_required 時，就呼叫這個，"
                 "不要直接結束、也不要叫使用者登入後再說一次。"),
    parameters_schema={"type": "object", "properties": {
        "site": {"type": "string", "description": "要登入的網站名稱，例如 Facebook"},
        "timeout_s": {"type": "integer", "description": "最多等幾秒（預設 240，最多 300）"}}},
    handler=_wait, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
))
