"""Looking at a desktop program's window, and clicking what was seen there (2026-12-03).

What existed: the pixels of ONE window (visual_bench.capture.grab, PrintWindow), a vision model
that reads a picture (vision_observer, for browser pages), and a coordinate click that only
lands on the window meant (input_controller.click_screen(expect_window=)). None of it was
reachable from the desktop tools: desktop_screenshot saves the WHOLE screen to a file and never
shows it to a model, and desktop_click works only on UI Automation refs. A program whose
controls UI Automation cannot name (or whose content is only drawn) could not be seen.

    desktop_look          the working window's own pixels (another window over it is never in
                          the picture; never the whole screen) -> the vision model -> what the
                          window shows: its title, state, the text on it, dialogs, and targets
                          by id. The picture goes to the vision model only; the agent gets text.
    desktop_click_visual  a target of the LATEST look, on that same window, not moved since,
                          clicked only where that window is under the point. A click uses the
                          look up: the next visual click needs a new look.

The window rules are the desktop worker's (the working window, P0f: never a browser's window,
never one whose program cannot be read). Both are STAGED: exposed only once a real-machine run
has recorded their evidence.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Optional

from app.desktop import service
from app.tools import results
from app.tools.contracts import STAGED, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

# None = the vision tier of model_router; a caller that must stay on one model (the live
# visual test's budget gate) sets the model here.
VISION_MODEL: Optional[str] = None
MAX_OUTPUT_TOKENS = 4096
VISION_TIMEOUT_S = 45
MAX_TEXT_LINES = 120
MAX_TARGETS = 40

PROMPT = (
    "你是畫面理解模組。這是一個 Windows 程式視窗的截圖（只有這一個視窗，包含標題列）。"
    "請如實描述畫面上看得到的東西，不要猜看不到的內容。只回傳 JSON，格式："
    "{\"window_title\":\"標題列上的字\",\"state\":\"一兩句話說這個視窗現在是什麼狀態（例如開著哪個檔案、"
    "有沒有未儲存、有沒有對話框）\",\"visible_text\":[\"內容區由上到下每一行看得到的字，照原樣，不要改寫\"],"
    "\"dialogs\":[\"畫面上開著的對話框或訊息，沒有就空陣列\"],"
    "\"targets\":[{\"id\":\"v1\",\"label\":\"這個可點的東西上的字或它的意思\","
    "\"role\":\"menu|menu_item|button|tab|text_area|field|list_item|link|other\","
    "\"center_x\":0,\"center_y\":0}]}。"
    "center_x、center_y 是它中心點在截圖上的位置，用 0 到 1000 的比例（左上角 0,0、右下角 1000,1000，"
    "center_x 是橫向、center_y 是縱向）。targets 只列真的看得到、和下面的問題有關的可點目標，最多 40 個。"
    "問題：{question}"
)


def _available() -> bool:
    return service.capability_ok()


def _vision_model() -> str:
    from app.agent import model_router

    return str(VISION_MODEL or model_router.select_model("gemini", model_router.VISION) or "")


def _ask_vision(png: bytes, question: str) -> tuple[str, str, str]:
    """(the model's text, its model id, "" | why it could not be asked). One request: no
    walk to another model is added here, and no resend."""
    from app.agent.providers import gemini
    from app.browser import runtime_router
    from app.security import keystore

    if not runtime_router.picture_model_allowed():
        return "", "", "picture_model_not_allowed"
    key = keystore.get_api_key("gemini") or ""
    if not key:
        return "", "", "no_vision_key"
    model = _vision_model()
    config: dict = {"maxOutputTokens": MAX_OUTPUT_TOKENS, "responseMimeType": "application/json"}
    thinking = gemini.thinking_config(model)
    if thinking:
        config["thinkingConfig"] = thinking
    body = json.dumps({"contents": [{"role": "user", "parts": [
        {"text": PROMPT.replace("{question}", question or "這個視窗現在的狀態")},
        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png).decode("ascii")}}]}],
        "generationConfig": config}).encode("utf-8")
    try:
        answer = gemini.generate_once(model, body, key, timeout=VISION_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 - a look that failed says so, never guesses
        return "", model, f"vision_call_failed:{type(exc).__name__}"
    cand = (answer.get("candidates") or [{}])[0]
    text = "".join(str(p.get("text") or "") for p in ((cand.get("content") or {}).get("parts") or [])
                   if not p.get("thought"))
    return text, str(answer.get("modelVersion") or model), ""


def parse_look(text: str) -> Optional[dict]:
    """The vision model's JSON, or None when it is not the shape asked for."""
    t = str(text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        data = json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            return None
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    lines = [str(x) for x in (data.get("visible_text") or []) if isinstance(x, (str, int, float))]
    targets = []
    for i, t in enumerate(data.get("targets") or []):
        if not isinstance(t, dict):
            continue
        try:
            cx, cy = float(t.get("center_x")), float(t.get("center_y"))
        except (TypeError, ValueError):
            continue
        if not (0.0 <= cx <= 1000.0 and 0.0 <= cy <= 1000.0):
            continue
        targets.append({"id": f"v{len(targets) + 1}", "label": str(t.get("label") or "")[:120],
                        "role": str(t.get("role") or "other")[:20], "center": [cx, cy]})
        if len(targets) >= MAX_TARGETS:
            break
    return {"window_title": str(data.get("window_title") or "")[:200],
            "state": str(data.get("state") or "")[:400],
            "visible_text": lines[:MAX_TEXT_LINES],
            "dialogs": [str(x)[:200] for x in (data.get("dialogs") or []) if isinstance(x, str)][:10],
            "targets": targets}


def to_screen(center: list, rect: list) -> list[int]:
    """A 0-1000 point on the window's picture -> a screen point (the picture is the whole
    window rectangle, scaled)."""
    left, top, right, bottom = rect
    return [int(round(left + center[0] / 1000.0 * (right - left))),
            int(round(top + center[1] / 1000.0 * (bottom - top)))]


def _look(payload: dict) -> ToolResult:
    r = service.execute("look_window", {k: v for k, v in payload.items() if k == "window_handle"})
    if not r.get("success"):
        return results.fail(r.get("error_type", "look_failed"), r.get("error_message", ""))
    text, model, why = _ask_vision(r.get("png") or b"", str(payload.get("question") or ""))
    if why:
        return results.fail(why, "看到了視窗，但畫面理解模型這次沒有回答，所以不知道畫面上有什麼。",
                            data={"look_revision": r.get("look_revision")})
    seen = parse_look(text)
    if seen is None:
        return results.fail("vision_answer_unreadable", "畫面理解模型的回答不是要的格式，這次不算看過。",
                            data={"look_revision": r.get("look_revision")})
    rect = list(r.get("rect") or [0, 0, 0, 0])
    kept = service.execute("remember_look", {
        "look_revision": r.get("look_revision"),
        "context": "\n".join([seen["window_title"], *seen["visible_text"], *seen["dialogs"]]),
        "targets": [{"id": t["id"], "label": t["label"], "role": t["role"], "point": to_screen(t["center"], rect)}
                    for t in seen["targets"]]})
    if not kept.get("success"):
        return results.fail(kept.get("error_type", "stale_look"), kept.get("error_message", ""))
    window = r.get("window") or {}
    return results.ok(
        f"看過「{seen['window_title'] or window.get('title') or '這個視窗'}」的畫面：{seen['state']}",
        {"look_revision": r.get("look_revision"), "basis": "image", "vision_model": model,
         "picture_dhash": r.get("picture_dhash") or "",
         "window_title": seen["window_title"], "state": seen["state"], "visible_text": seen["visible_text"],
         "dialogs": seen["dialogs"],
         "targets": [{"id": t["id"], "label": t["label"], "role": t["role"]} for t in seen["targets"]],
         "how_to_click": "要點畫面上的東西，用 desktop_click_visual(target_id, look_revision)；點過之後要再看一次。"},
        executed=True, verified=True, verification_evidence=["window_pixels_captured", "vision_model_answered"])


def _click_visual(payload: dict) -> ToolResult:
    r = service.execute("click_visual", payload)
    if not r.get("success"):
        return results.fail(r.get("error_type", "click_failed"), r.get("error_message", ""),
                            data={"needs_new_look": r.get("needs_new_look", True)})
    verified = bool(r.get("verified"))
    return results.ok(
        f"點了畫面上的「{r.get('label')}」，畫面有變化。" if verified
        else f"點了畫面上的「{r.get('label')}」，但沒看到畫面有變化。",
        {"target_id": r.get("target_id"), "label": r.get("label"), "basis": "image",
         "window": r.get("window"), "needs_new_look": True},
        executed=True, verified=verified, verification_evidence=r.get("verification_evidence", []))


def target_label(args: dict) -> str:
    """The label of the target a desktop_click_visual names, from the latest look."""
    try:
        from app.desktop import worker as desktop_worker

        return desktop_worker.look_target_label(str(args.get("target_id") or ""))
    except Exception:  # noqa: BLE001
        return ""


def _m_look(args: dict) -> dict:
    out = {"question": str(args.get("question") or "")}
    if args.get("window_handle"):
        out["window_handle"] = str(args["window_handle"])
    return out


def _m_click(args: dict) -> dict:
    out = {"target_id": str(args.get("target_id") or ""), "look_revision": args.get("look_revision")}
    for k in ("button", "clicks"):
        if args.get(k) is not None:
            out[k] = args[k]
    return out


register(ToolSpec(
    name="desktop_look",
    description=("看正在操作的程式視窗『實際畫出來的畫面』（只有那一個視窗，不是整個桌面），"
                 "回傳標題、狀態、畫面上看得到的文字、對話框，以及可點的目標（id）。"
                 "question 寫你想從畫面知道什麼。要點畫面上的東西，用 desktop_click_visual。"),
    parameters_schema={"type": "object", "properties": {
        "question": {"type": "string", "description": "想從畫面知道什麼，例如「文件內容是什麼」「存檔按鈕在哪」"},
        "window_handle": {"type": "string", "description": "要看的視窗（預設：正在操作的視窗）"}}},
    handler=_look, capability=_available, payload_mapper=_m_look,
    risk_level="low", state=STAGED, has_integration_test=False, domain="desktop",
))

register(ToolSpec(
    name="desktop_click_visual",
    description=("點 desktop_look 最新一次看到的畫面上的一個目標（target_id + look_revision）。"
                 "視窗動過、畫面變了或不是最新一次的目標都會被拒絕；點過之後要再用 desktop_look 看一次。"),
    parameters_schema={"type": "object", "required": ["target_id", "look_revision"], "properties": {
        "target_id": {"type": "string"},
        "look_revision": {"type": "integer"},
        "button": {"type": "string", "enum": ["left", "right"]},
        "clicks": {"type": "integer", "description": "1 = 單擊（預設），2 = 雙擊"}}},
    handler=_click_visual, capability=_available, payload_mapper=_m_click,
    risk_level="low", state=STAGED, has_integration_test=False, domain="desktop",
))
