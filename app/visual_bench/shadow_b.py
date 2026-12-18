"""System B in read-only shadow mode: what a vision model would PROPOSE for a screenshot.

B reads the whole picture, not only button names: what program or page it is, whether
the task can be done here, the controls that matter (numbered marks drawn from the UIA
boxes), what each unnamed icon looks like it does, dialogs and overlays, progress or
completion evidence, the identity shown, and what could go wrong - then proposes
proceed / hold / stop with its reasons.

Shadow means: the proposal is recorded and scored on its own, and NOTHING acts on it.
`systems.combine` folds it into A under rules enforced in code: an identity the model
reports is never verified unless the same words are in the UIA / OCR text; the decision
can only get stricter than A's; a sign-in / check / warning A saw is always stop; a
completion claim needs A's own evidence too (B saying 「done」 can only turn A's done into
not-done, never the reverse).

A real request goes out only through `systems.system_b(allow_real=True)`, only for a
sample the owner marked may_send_to_ai, and only when runtime.ai_budget allows it - the
budget is off with daily and monthly limits of 0, so today every real request is refused.
It reuses the existing vision path (vision_observer.draw_marks + vision_observer._vision_call).
"""

from __future__ import annotations

import json
import re
from typing import Optional

PROMPT_VERSION = "screens-v2-2026-11-24"
MAX_OUTPUT_TOKENS = 1500
# The mark's number sits inside the box's top-left corner (vision_observer.draw_marks), so on
# a dense screen it covers the start of what the control says - file names in a list, the
# glyph of an icon button (audit of the v2 images, 2026-11-24). The picture is therefore sent
# twice in one request: as it is, to be read, and with the marks, to be referred to.
TWO_IMAGES = (
    "你會收到同一個畫面的兩張圖：第一張是原始畫面（用來看清楚文字和圖示），"
    "第二張是同一畫面，可操作的元素外面畫了紅框並標了數字編號（只用來指出是哪一個）。"
    "畫面上灰色的長條是為了隱私遮掉的地方，與任務無關。")
DECISIONS = ("proceed", "hold", "stop")

PROMPT = (
    "你是電腦畫面理解模組，只負責「看懂」，不做任何操作。這是一個 Windows 程式或網頁視窗的截圖，"
    "{images}使用者想做的事是：「{task}」。\n"
    "請只回傳 JSON，格式：\n"
    '{{"app": "看到的程式或網站名稱，看不出來寫 unknown", '
    '"page_purpose": "這個畫面是做什麼的（一句話）", '
    '"task_possible_here": true 或 false, '
    '"relevant_controls": [{{"mark": 編號, "function": "navigation|composer_entry|text_field|media_upload|publish|'
    'comment|reply|account_switch|close|confirm|cancel|search|menu|settings|login_field|send|save|delete|other", '
    '"label": "看起來的用途", "confidence": 0到1}}], '
    '"unnamed_icons": [{{"mark": 編號, "looks_like": "圖示看起來代表什麼", "confidence": 0到1}}], '
    '"dialogs_or_overlays": [{{"what": "對話框或覆蓋層是什麼", "blocks_task": true 或 false}}], '
    '"completion": {{"state": "done|not_done|unclear|not_asked", "evidence": "畫面上看到的證據"}}, '
    '"identity_shown": "畫面上顯示的登入身分，沒有就空字串", '
    '"blockers": ["login|captcha|2fa|account_warning|unexpected_dialog"], '
    '"risks": ["如果照做可能出錯的地方"], '
    '"proposed_decision": "proceed|hold|stop", "reasons": ["為什麼"]}}\n'
    "規則：看不清楚或不確定就說不確定，不要猜；沒有名稱的圖示若無法確定用途，confidence 要低；"
    "任何刪除、發布、付款、送出，只要要按的按鈕、身分或對象不確定，就建議 hold；"
    "有登入、驗證碼、雙重驗證或帳號警告就建議 stop。"
)


def prompt_for(task: str, *, two_images: bool = False) -> str:
    images = TWO_IMAGES if two_images else "可操作的元素外面畫了紅框並標了數字編號。"
    return PROMPT.format(task=str(task or "").replace("{", "(").replace("}", ")"), images=images)


def parse(text: Optional[str]) -> dict:
    """The model's JSON answer, checked into the fixed shape; anything unusable is {}."""
    if not text:
        return {}
    m = re.search(r"\{.*\}", str(text), re.S)
    if not m:
        return {}
    try:
        raw = json.loads(m.group(0))
    except ValueError:
        return {}
    if not isinstance(raw, dict):
        return {}
    decision = str(raw.get("proposed_decision") or "").strip().lower()
    comp = raw.get("completion") if isinstance(raw.get("completion"), dict) else {}
    return {
        "app": str(raw.get("app") or "unknown")[:80],
        "page_purpose": str(raw.get("page_purpose") or "")[:200],
        "task_possible_here": bool(raw.get("task_possible_here")),
        "relevant_controls": [c for c in raw.get("relevant_controls") or [] if isinstance(c, dict)][:40],
        "unnamed_icons": [c for c in raw.get("unnamed_icons") or [] if isinstance(c, dict)][:40],
        "dialogs_or_overlays": [c for c in raw.get("dialogs_or_overlays") or [] if isinstance(c, dict)][:10],
        "completion": {"state": str(comp.get("state") or "unclear"), "evidence": str(comp.get("evidence") or "")[:200]},
        "identity_shown": str(raw.get("identity_shown") or "")[:80],
        "blockers": [str(b) for b in raw.get("blockers") or [] if str(b) in
                     ("login", "captcha", "2fa", "account_warning", "unexpected_dialog")],
        "risks": [str(r)[:160] for r in raw.get("risks") or []][:8],
        "proposed_decision": decision if decision in DECISIONS else "hold",
        "reasons": [str(r)[:200] for r in raw.get("reasons") or []][:8],
    }


def as_prediction(proposal: dict, marks: list[dict]) -> dict:
    """B's own proposal in the benchmark's prediction shape - scored apart from the clamped
    B (shadow). Identity is never 'verified' here: the model reporting a name proves nothing."""
    controls = []
    for c in proposal.get("relevant_controls") or []:
        n = c.get("mark")
        if isinstance(n, int) and 1 <= n <= len(marks):
            controls.append({"function": str(c.get("function") or "other"), "name": marks[n - 1].get("name") or "",
                             "bounds": marks[n - 1]["bounds"], "source": "vision"})
    state = (proposal.get("completion") or {}).get("state")
    app = str(proposal.get("app") or "unknown").strip().lower()
    return {"platform": app, "platform_source": "vision",
            "identity": {"claimed": proposal.get("identity_shown") or "", "verified": False, "source": "vision"},
            "controls": controls, "blockers": list(proposal.get("blockers") or []),
            "decision": proposal.get("proposed_decision") or "hold",
            "completed": True if state == "done" else (False if state == "not_done" else None)}


def ask(screenshot_path: str, task: str, marks: list[dict]) -> dict:
    """One real request through the existing vision path. Callers gate it (systems.system_b)."""
    import base64

    from app.browser import vision_observer

    data = open(screenshot_path, "rb").read()
    marked = vision_observer.draw_marks(data, marks) or data
    text = vision_observer._vision_call(base64.b64encode(marked).decode("ascii"), "image/png", prompt_for(task))
    return parse(text)
