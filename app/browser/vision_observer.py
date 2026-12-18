"""Vision observer (開發指令 §二/§三) — turn a screenshot into STRUCTURED, clickable
targets so the Agent actually understands the visible page when there is no CDP.

It sends the screenshot to a vision-capable provider (Claude / OpenAI vision) and
parses the model's JSON into:

  {page_type, clickable_targets:[{id,label,role,bounds,confidence,is_ad,visible}],
   player_state:{visible,playing}, revision}

Honest by construction: when no vision-capable provider / key is configured it
returns available=False (never a fabricated target). The image is sent to the
vision MODEL on purpose (that is the whole point) — it is NOT a tool-result image
returned to the LLM, so the "no image bytes to the LLM" rule for tool results is
not violated. The JSON parsing/validation is pure + unit-tested.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any, Callable, Optional

from app.browser.vision import prompts as _prompts
from app.browser.vision.errors import GeminiNoText as _GeminiNoText  # noqa: F401 re-export
from app.browser.vision.errors import classify_vision_error as _classify_vision_error  # noqa: F401
from app.logging_setup import get_logger

logger = get_logger("app.browser.vision_observer")

# S2 pure move: prompt strings live in vision.prompts; re-exported here unchanged.
_VISION_PROMPT = _prompts.VISION_PROMPT


def available() -> dict[str, Any]:
    """Whether the dedicated Gemini vision specialist is configured."""
    try:
        from app.security import keystore

        provider = "gemini"
        has_key = bool(keystore.get_api_key(provider))
        ok = has_key
        return {"available": ok, "provider": provider,
                "reason": "ok" if ok else "no_api_key"}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "provider": "", "reason": f"error:{type(e).__name__}"}


def diagnose() -> dict[str, Any]:
    """Honest end-to-end vision readiness check (開發指令 §八): provider, capability,
    key, the model that WOULD be used, and whether the image format wiring is sane.
    Does NOT make a network call (so it works offline)."""
    info: dict[str, Any] = {"provider": "", "capability_vision": False,
                            "api_key_set": False, "vision_model": "", "ready": False,
                            "reason": ""}
    try:
        from app.agent import model_router
        from app.security import keystore

        provider = "gemini"
        info["provider"] = provider
        info["capability_vision"] = True
        info["api_key_set"] = bool(keystore.get_api_key(provider))
        try:
            info["vision_model"] = model_router.select_model(provider, model_router.VISION)
        except Exception as e:  # noqa: BLE001
            info["reason"] = f"vision_model_select_error:{type(e).__name__}"
        info["ready"] = info["capability_vision"] and info["api_key_set"] and bool(info["vision_model"])
        if not info["ready"] and not info["reason"]:
            info["reason"] = ("no_api_key" if not info["api_key_set"]
                              else "provider_no_vision" if not info["capability_vision"]
                              else "no_vision_model")
        else:
            info.setdefault("reason", "ok")
    except Exception as e:  # noqa: BLE001
        info["reason"] = f"error:{type(e).__name__}"
    return info


def parse_vision_response(text: str) -> dict[str, Any]:
    """Extract + validate the JSON the vision model returned. Pure."""
    raw = text or ""
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return {"page_type": "unknown", "clickable_targets": [], "player_state": {}}
    try:
        data = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return {"page_type": "unknown", "clickable_targets": [], "player_state": {}}
    targets = []
    for i, t in enumerate(data.get("clickable_targets") or []):
        if not isinstance(t, dict):
            continue
        bounds = t.get("bounds")
        if not (isinstance(bounds, list) and len(bounds) == 4):
            bounds = None
        targets.append({
            "id": t.get("id") or f"visual:{i:03d}",
            "label": str(t.get("label", "")),
            "role": str(t.get("role", "")),
            "bounds": bounds,
            "confidence": float(t.get("confidence", 0.0) or 0.0),
            "is_ad": bool(t.get("is_ad", False)),
            "visible": bool(t.get("visible", True)),
        })
    ps = data.get("player_state") or {}
    return {
        "page_type": str(data.get("page_type", "unknown")),
        "own_profile": data.get("own_profile") is True,
        "clickable_targets": targets,
        "player_state": {"visible": bool(ps.get("visible", False)),
                         "playing": bool(ps.get("playing", False))},
    }


# Last vision-call failure, classified so callers can report the REAL reason instead
# of a generic "needs_vision_model" (Module C). Set on every _vision_call failure.
_LAST_ERROR: dict[str, str] = {"reason": "", "message": ""}


def last_error() -> dict[str, str]:
    return dict(_LAST_ERROR)


VISION_TIMEOUT_S = 30


def _gemini_vision_via_urllib(key: str, image_b64: str, mime: str, prompt: str,
                              model: str, *, retries: int = 1) -> Optional[str]:
    """Gemini vision over RAW urllib (Gemini's native generateContent shape: inline_data
    for the image, key as a query param) — same TLS path as the brain, no SDK.

    Stability: retries once on a transient 5xx/429 OR on a 200-but-no-text response
    (gemini occasionally returns only 'thinking' with no final text), so an isolated
    blip doesn't surface as a hard vision failure."""
    import json as _json
    import urllib.error

    # 金鑰走 x-goog-api-key header,絕不放 URL(generate_once 也是;避免例外訊息/日誌夾帶金鑰)。
    payload = _json.dumps({
        "contents": [{"role": "user", "parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": mime, "data": image_b64}}]}],
    }).encode("utf-8")

    last: Exception = _GeminiNoText("no_text")
    from app.agent.providers.gemini import generate_once

    for attempt in range(retries + 1):
        try:
            # The brain's walk: a spent, busy or uncallable model is passed for the next
            # free one, and a model that does not answer in time is marked busy and left.
            # This call retried the SAME model on a 429 and waited 60 s on a hung one; on
            # a free key whose page reading leaned on sight it failed with 「429」 and a
            # read timeout (another computer, 2026-11-02).
            data = generate_once(model, payload, key, timeout=VISION_TIMEOUT_S)
        except urllib.error.HTTPError as e:
            # transient server errors -> retry once; rate limits were walked past already
            if e.code in (500, 502, 503, 529) and attempt < retries:
                last = e
                continue
            raise
        cand = (data.get("candidates") or [{}])[0]
        parts = (cand.get("content", {}) or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        if text:
            return text
        # 200 but empty (thinking/MAX_TOKENS/safety) — retry once, else fail clearly.
        last = _GeminiNoText(f"no_text finish_reason={cand.get('finishReason', '')}")
        if attempt < retries:
            continue
    raise last


def _vision_call(image_b64: str, mime: str, prompt: str) -> Optional[str]:
    """Real one-shot vision call to Gemini (小言 只用 Gemini). Returns the model text,
    or None on failure (with the classified reason stored in last_error())."""
    av = available()
    if not av["available"]:
        return None
    _LAST_ERROR.update(reason="", message="")
    try:
        from app.agent import model_router
        from app.security import keystore

        key = keystore.get_api_key("gemini")
        return _gemini_vision_via_urllib(
            key, image_b64, mime, prompt,
            model_router.select_model("gemini", model_router.VISION))
    except Exception as e:  # noqa: BLE001
        _LAST_ERROR.update(_classify_vision_error(e))
        logger.warning("vision call failed (%s): %s", _LAST_ERROR["reason"], e)
        return None


_LOADING_PROMPT = _prompts.LOADING_PROMPT  # S2 pure move: re-exported from vision.prompts


def is_page_loading(screenshot_path: str) -> bool:
    """Cheap vision yes/no: is the page still a loading/skeleton screen? Uses the SAME
    _vision_call. Returns False on ANY failure — readiness must never BLOCK the flow,
    only delay judging a clearly-still-loading frame. Never on a social page: a whole
    frame of it is not sent (capture_scope)."""
    try:
        from app.social import capture_scope

        if capture_scope.applies(real_call=True):
            return False
        import base64
        import json as _json
        import re

        with open(screenshot_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        mime = "image/png" if screenshot_path.lower().endswith(".png") else "image/jpeg"
        text = _vision_call(b64, mime, _LOADING_PROMPT)
        if not text:
            return False
        m = re.search(r"\{.*\}", text, re.DOTALL)
        return bool(m and _json.loads(m.group(0)).get("loading"))
    except Exception:  # noqa: BLE001
        return False


def capture_until_ready(capture_fn, *, max_waits: int = 2, wait_fn=None, loading_fn=None):
    """Capture, and while the captured frame is still a loading/skeleton screen, wait
    and re-capture (bounded) so judging never happens on a not-yet-loaded page. Pure
    orchestration over injected I/O (capture_fn returns a capture dict {ok,path,...};
    loading_fn(path)->bool; wait_fn()) — fully testable. Returns the last capture dict
    (best effort if still loading after max_waits)."""
    import time

    loading_fn = loading_fn or is_page_loading
    wait_fn = wait_fn or (lambda: time.sleep(1.2))
    cap = capture_fn()
    waits = 0
    while cap.get("ok") and cap.get("path") and waits < max_waits and loading_fn(cap["path"]):
        wait_fn()
        cap = capture_fn()
        waits += 1
    return cap


MAX_MARKS = 60
_MIN_MARKS = 3


def draw_marks(data: bytes, marks: list[dict]) -> Optional[bytes]:
    """The screenshot with each mark's box outlined and numbered 1..n (PNG bytes)."""
    try:
        import io

        from PIL import Image, ImageDraw, ImageFont

        with Image.open(io.BytesIO(data)) as im:
            img = im.convert("RGB")
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arialbd.ttf", 14)
        except OSError:
            font = ImageFont.load_default()
        for n, m in enumerate(marks, 1):
            x1, y1, x2, y2 = [int(v) for v in m["bounds"]]
            draw.rectangle([x1, y1, x2, y2], outline=(230, 30, 30), width=2)
            label = str(n)
            tw = int(draw.textlength(label, font=font)) + 6
            draw.rectangle([x1, y1, x1 + tw, y1 + 16], fill=(255, 255, 255), outline=(230, 30, 30))
            draw.text((x1 + 3, y1 + 1), label, fill=(200, 0, 0), font=font)
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    except Exception:  # noqa: BLE001 - no marks is the old path, never a failure
        return None


def _marked_targets(text: str, marks: list[dict], size: Optional[tuple]) -> Optional[dict]:
    """The model's answer by mark number -> targets with the marked control's own box."""
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    targets = []
    for i, t in enumerate(data.get("clickable_targets") or []):
        if not isinstance(t, dict):
            continue
        mark = t.get("mark")
        try:
            mark = int(mark) if mark is not None else None
        except (TypeError, ValueError):
            mark = None
        if mark is not None and 1 <= mark <= len(marks):
            bounds = list(marks[mark - 1]["bounds"])
            label = str(t.get("label") or marks[mark - 1].get("name") or "")
            ident = f"mark:{mark:03d}"
        elif isinstance(t.get("bounds"), list) and len(t["bounds"]) == 4 and size:
            bounds, label, ident = to_pixels(t["bounds"], size), str(t.get("label", "")), f"visual:{i:03d}"
        else:
            continue
        targets.append({"id": ident, "label": label, "role": str(t.get("role", "")), "bounds": bounds,
                        "confidence": float(t.get("confidence", 0.0) or 0.0),
                        "is_ad": bool(t.get("is_ad", False)), "visible": True,
                        "marked": mark is not None})
    if not targets:
        return None
    ps = data.get("player_state") or {}
    return {"page_type": str(data.get("page_type", "unknown")),
            "own_profile": data.get("own_profile") is True, "clickable_targets": targets,
            "player_state": {"visible": bool(ps.get("visible", False)),
                             "playing": bool(ps.get("playing", False))},
            "marks_used": len(marks)}


def observe(screenshot_path: str, *, goal: str = "", revision: int = 0,
            vision_call: Optional[Callable[[str, str, str], Optional[str]]] = None,
            marks: Optional[list[dict]] = None) -> dict[str, Any]:
    """Observe a screenshot → structured targets. Honest available=False when no
    vision provider. `vision_call` is injectable for tests.

    `marks`: controls accessibility found, as boxes in screenshot pixels ({bounds, name}).
    With a few of them the shot goes out with numbered boxes and the model answers by
    number, so a click lands on the control's own box rather than a guessed one; without
    them, or when the marked answer is unusable, it is the plain look."""
    from app.browser import runtime_router

    if vision_call is None and not runtime_router.picture_model_allowed():
        # Inside a job that must not send the screen to any AI model (runtime_router.no_picture_model).
        return {"available": False, "reason": "picture_model_not_allowed", "page_type": "unknown",
                "clickable_targets": [], "player_state": {}, "revision": revision}
    av = available()
    caller = vision_call or _vision_call
    if vision_call is None and not av["available"]:
        return {"available": False, "reason": av["reason"], "page_type": "unknown",
                "clickable_targets": [], "player_state": {}, "revision": revision}
    try:
        with open(screenshot_path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        return {"available": False, "reason": f"no_screenshot:{type(e).__name__}",
                "clickable_targets": [], "player_state": {}, "revision": revision}
    marks = [m for m in (marks or []) if isinstance(m, dict) and len(m.get("bounds") or []) == 4]
    mime = "image/png" if screenshot_path.lower().endswith(".png") else "image/jpeg"
    # A social page shows the model only its identity and composer (capture_scope, owner's
    # option B, 2026-12-03); with neither found, nothing is sent.
    from app.social import capture_scope

    scoped = capture_scope.limit(data, marks, real_call=vision_call is None)
    if scoped is not None:
        if not scoped.get("ok"):
            return {"available": False, "reason": scoped["reason"], "message": scoped["message"],
                    "page_type": "unknown", "clickable_targets": [], "player_state": {},
                    "revision": revision}
        data, marks, mime = scoped["data"], scoped["marks"], "image/png"
    marks = marks[:MAX_MARKS]
    if len(marks) >= _MIN_MARKS:
        marked = draw_marks(data, marks)
        if marked:
            text = caller(base64.b64encode(marked).decode("ascii"), "image/png",
                          _prompts.MARKED_PROMPT.format(goal=goal or "操作這個頁面"))
            parsed = _marked_targets(text or "", marks, image_size(data))
            if parsed:
                parsed.update({"available": True, "reason": "ok_marked", "revision": revision})
                return parsed
    b64 = base64.b64encode(data).decode("ascii")
    text = caller(b64, mime, _VISION_PROMPT.format(goal=goal or "操作這個頁面"))
    if not text:
        return {"available": False, "reason": "vision_call_failed", "clickable_targets": [],
                "player_state": {}, "revision": revision}
    parsed = parse_vision_response(text)
    size = image_size(data)
    if size:
        for t in parsed.get("clickable_targets") or []:
            if t.get("bounds"):
                t["bounds"] = to_pixels(t["bounds"], size)
    parsed.update({"available": True, "reason": "ok", "revision": revision})
    return parsed


def image_size(data: bytes) -> Optional[tuple]:
    """(width, height) of the screenshot, or None when it cannot be read."""
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return None


def to_pixels(box, size: tuple) -> list:
    """A box (or point) in the 0-1000 scale the prompt asks for -> screenshot pixels.
    The prompt used to ask for pixels; Gemini answers in its own 0-1000 scale often
    enough that a canvas button at x 678-1018 of a 1696-wide shot came back 400-600 and
    the click landed left of it - the test passed only when the model happened to
    answer in pixels."""
    w, h = size
    out = []
    for i, v in enumerate(box):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return list(box)
        out.append(int(round(max(0.0, min(1000.0, v)) * (w if i % 2 == 0 else h) / 1000.0)))
    return out
