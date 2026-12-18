"""Real AI image-generation backend for social draft visuals (Module A).

小言 只用 Gemini:用 Gemini 原生生圖模型(generateContent 回 inline 圖)把中文主題畫成 PNG。
主題感知(房市 / 節慶 / general social)。誠實且不致命:沒有 Gemini 金鑰時 ``available()`` 為 False;
``generate_png`` 在任何失敗(含免費層額度 429)都回 ``None`` → 呼叫端回退本機 SVG,草稿配圖絕不被卡住。
走 truststore TLS(可穿過 Avast)。不叫模型畫文字/logo/QR/電話(那些另外合成)。
"""

from __future__ import annotations

import base64
import io
from typing import Callable, Optional

from app.logging_setup import get_logger

logger = get_logger("app.image_gen")


_NEGATIVE = ("no text, no words, no captions, no watermark, no logo, "
             "no phone number, no QR code, no signage text")


def _api_key() -> Optional[str]:
    try:
        from app.security import keystore

        return keystore.get_api_key("gemini")
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    return bool(_api_key())


def _image_model() -> str:
    from app.agent import model_router

    return model_router.image_model("gemini") or "gemini-3.1-flash-image"


def classify_theme(topic: str) -> str:
    t = (topic or "")
    if any(w in t for w in ("房市", "房地產", "房價", "建案", "實價", "不動產", "買房", "租屋")):
        return "real_estate"
    if any(w in t for w in ("過年", "新年", "春節", "中秋", "端午", "聖誕", "節慶", "母親節",
                            "父親節", "情人節", "節日")):
        return "festival"
    return "general"


_THEME_STYLE = {
    "real_estate": ("a modern clean Taiwan real-estate social media graphic, "
                    "bright airy cityscape or tasteful interior, soft daylight, "
                    "professional and trustworthy mood"),
    "festival": ("a warm festive Taiwan social media graphic, tasteful seasonal "
                 "decorations, cozy bright palette, celebratory mood"),
    "general": ("a modern clean Taiwan social media graphic, minimal tasteful "
                "composition, bright friendly palette"),
}


def _fallback_visual_prompt(topic: str, theme: str) -> str:
    base = _THEME_STYLE.get(theme, _THEME_STYLE["general"])
    subject = (topic or "social post").strip()
    return (f"{base}, themed around: {subject}. Flat modern illustration / clean "
            f"photographic style, balanced composition, high quality. {_NEGATIVE}.")


def build_visual_prompt(topic: str, *, theme: Optional[str] = None) -> str:
    """Chinese topic -> English visual prompt. 小言 只用 Gemini,不再走外部圖片供應商;
    這裡回確定性模板(草稿配圖用本機 SVG,永不失敗)。"""
    theme = theme or classify_theme(topic)
    return _fallback_visual_prompt(topic, theme)


def generate_png(topic: str, *, label: str = "") -> Optional[bytes]:
    """用 Gemini 原生生圖畫一張 PNG。任何失敗(含免費層額度 429)都回 None → 呼叫端回退本機 SVG。"""
    key = _api_key()
    if not key:
        return None
    from app.safety import spend_guard

    if not spend_guard.generation_allowed():
        return None                       # never drawn unasked in a scheduled run
    prompt = build_visual_prompt(topic)
    try:
        from app.providers import http_client_factory

        model = _image_model()
        # 金鑰走 header,絕不放 URL(避免例外訊息/日誌夾帶金鑰)。
        url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}"
               f":generateContent")
        body = {"contents": [{"parts": [{"text": prompt}]}]}
        with http_client_factory.make_httpx_client(timeout=120.0) as client:
            resp = client.post(url, json=body, headers={"Content-Type": "application/json",
                                                        "x-goog-api-key": key})
        if resp.status_code != 200:
            logger.info("gemini image gen HTTP %s → fall back to local SVG", resp.status_code)
            return None
        data = resp.json()
        for cand in data.get("candidates", []) or []:
            for part in (cand.get("content", {}) or {}).get("parts", []) or []:
                inl = part.get("inlineData") or part.get("inline_data")
                if inl and inl.get("data"):
                    return base64.b64decode(inl["data"])
        return None
    except Exception as e:  # noqa: BLE001
        logger.info("gemini image generation failed, will fall back: %s", e)
        return None


_ASPECTS = ("1:1", "3:4", "4:3", "9:16", "16:9", "2:3", "3:2", "4:5", "5:4")


def generate(prompt: str, *, aspect: str = "1:1", references: Optional[list] = None,
             timeout: float = 150.0, free: bool = True, web_ok: bool = False) -> dict:
    """Gemini first; when it cannot draw (no key, a free key's paid-only model, quota)
    and this is a new picture rather than an edit, the free service draws it
    (free=False: Gemini only - the caller rations the free service itself).

    web_ok: a picture the owner asked for by itself may be drawn by the web chat the
    owner routes pictures to (task_brains, 「做圖就交給 ChatGPT」). Never for a film's
    many pictures (each one is a question to that site, spaced 90 s apart) and never an
    edit of the owner's photo (that would mean uploading it there)."""
    from app.agent import task_brains
    from app.safety import spend_guard

    if not spend_guard.generation_allowed():
        return spend_guard.refusal()      # never drawn unasked in a scheduled run
    web_note = ""
    web = task_brains.web_ai_for("image") if (web_ok and not references) else ""
    if web:
        drawn = _generate_on_the_web(web, prompt, aspect)
        if drawn.get("ok"):
            return drawn
        if drawn.get("error") == "task_cancelled":
            return drawn                 # stopped at the owner's word: nobody else draws it, nothing rests
        why = task_brains.rest_web(web, str(drawn.get("error") or ""))
        logger.info("%s web could not draw (%s); Gemini draws instead", web, drawn.get("error"))
        web_note = f"{task_brains.web_name(web)} 網頁版{why}，改由 Gemini 畫"
    if task_brains.image_provider() == "openai":
        # The owner routes pictures to GPT (task_brains): new pictures and edits alike.
        drawn = _generate_openai(prompt, aspect=aspect, references=references, timeout=timeout)
        if drawn.get("ok"):
            return drawn
        why = task_brains.rest("openai", str(drawn.get("error")))
        logger.info("GPT could not draw (%s); Gemini draws instead", drawn.get("error"))
        gpt_note = f"GPT {('的' + why) if why else '這次畫不了'}，改由 Gemini 畫"
    else:
        gpt_note = web_note
    got = _generate_gemini(prompt, aspect=aspect, references=references, timeout=timeout)
    if got.get("ok") and gpt_note:
        got = {**got, "drawn_by": "Gemini", "gpt_note": gpt_note}
    if got.get("ok") or references or not free:
        return got
    from app.agent.providers import free_image

    free = free_image.generate(prompt, aspect=aspect if aspect in _ASPECTS else "1:1")
    if free.get("ok"):
        logger.info("picture drawn by the free service (gemini: %s)", got.get("error"))
        return {**free, "gpt_note": gpt_note} if gpt_note else free
    return {"ok": False, "error": f"{got.get('error')};{free.get('error')}"}


_SHAPE_WORDS = {"1:1": "正方形 1:1", "9:16": "直式 9:16", "3:4": "直式 3:4", "2:3": "直式 2:3",
                "4:5": "直式 4:5", "16:9": "橫式 16:9", "4:3": "橫式 4:3", "3:2": "橫式 3:2",
                "5:4": "橫式 5:4"}


def _generate_on_the_web(key: str, prompt: str, aspect: str = "1:1", *,
                         create: Optional[Callable[..., dict]] = None) -> dict:
    """Have the web chat draw it in the owner's signed-in browser and bring the picture
    home (app.browser.web_create). The downloaded file is turned into PNG bytes for the
    caller, then sent to the Recycle Bin: the caller saves the picture where it belongs,
    and a second copy in Downloads is clutter. {"ok", "png", "drawn_by"} or {"ok": False,
    "error", "said"}."""
    from pathlib import Path

    from app.agent import task_brains

    if create is None:
        from app.browser import web_create

        create = web_create.create
    ask = (f"請直接畫一張圖，畫好就好，不用再問我問題。比例：{_SHAPE_WORDS.get(aspect, aspect)}。"
           f"畫面描述：{prompt}")
    try:
        from app.agent import progress_bus

        progress_bus.report(f"請 {task_brains.web_name(key)} 網頁版畫圖中，通常要 1～2 分鐘")
    except Exception:  # noqa: BLE001
        pass
    r = create("image", ask, ai=key, wait_s=240.0)
    if r.get("success") and r.get("png"):
        # Taken by the page's own 「複製圖像」: the picture itself, no file left behind.
        return {"ok": True, "png": bytes(r["png"]), "drawn_by": f"{task_brains.web_name(key)} 網頁版"}
    if not r.get("success") or not r.get("file"):
        return {"ok": False, "error": str(r.get("error_type") or "web_failed"),
                "said": str(r.get("error_message") or "")}
    path = Path(str(r["file"]))
    try:
        from PIL import Image

        with Image.open(path) as img:
            out = io.BytesIO()
            img.convert("RGB").save(out, format="PNG")
        png = out.getvalue()
    except Exception as exc:  # noqa: BLE001 - not a picture is not drawn
        return {"ok": False, "error": f"not_a_picture:{type(exc).__name__}"}
    try:
        from app.files import service

        service.move_to_recycle_bin(str(path))
    except Exception:  # noqa: BLE001 - a copy left in Downloads is harmless
        pass
    return {"ok": True, "png": png, "drawn_by": f"{task_brains.web_name(key)} 網頁版"}


# GPT's image sizes: square, portrait, landscape.
_OPENAI_SIZE = {"1:1": "1024x1024", "9:16": "1024x1536", "3:4": "1024x1536", "2:3": "1024x1536",
                "4:5": "1024x1536", "16:9": "1536x1024", "4:3": "1536x1024", "3:2": "1536x1024",
                "5:4": "1536x1024"}


def _generate_openai(prompt: str, *, aspect: str = "1:1", references: Optional[list] = None,
                     timeout: float = 150.0) -> dict:
    """Draw with GPT's image model; an edit when reference pictures are given.
    {"ok", "png", "drawn_by"} or {"ok": False, "error"}."""
    from app.agent import model_router
    from app.security import keystore

    key = keystore.get_api_key("openai") or ""
    if not key:
        return {"ok": False, "error": "no_openai_key"}
    model = model_router.image_model("openai") or ""
    size = _OPENAI_SIZE.get(aspect, "1024x1024")
    headers = {"Authorization": f"Bearer {key}"}
    try:
        from app.providers import http_client_factory

        with http_client_factory.make_httpx_client(timeout=timeout) as client:
            if references:
                files = [("image[]", (f"ref{i}.{'png' if str(r.get('mime') or '').endswith('png') else 'jpg'}",
                                      r["bytes"], "image/png" if str(r.get("mime") or "").endswith("png")
                                      else "image/jpeg"))
                         for i, r in enumerate(references)]
                resp = client.post("https://api.openai.com/v1/images/edits", headers=headers,
                                   data={"model": model, "prompt": prompt, "size": size, "n": "1"},
                                   files=files)
            else:
                resp = client.post("https://api.openai.com/v1/images/generations",
                                   headers={**headers, "Content-Type": "application/json"},
                                   json={"model": model, "prompt": prompt, "size": size, "n": 1})
        if resp.status_code != 200:
            detail = ""
            try:
                detail = str((resp.json().get("error") or {}).get("code") or "")
            except Exception:  # noqa: BLE001
                pass
            return {"ok": False, "error": f"openai_http_{resp.status_code}{(':' + detail) if detail else ''}"}
        item = (resp.json().get("data") or [{}])[0]
        if item.get("b64_json"):
            return {"ok": True, "png": base64.b64decode(item["b64_json"]), "drawn_by": "GPT"}
        return {"ok": False, "error": "openai_no_image"}
    except Exception as exc:  # noqa: BLE001 - the next drawer takes over
        return {"ok": False, "error": f"openai_{type(exc).__name__}"}


def _generate_gemini(prompt: str, *, aspect: str = "1:1", references: Optional[list] = None,
                     timeout: float = 150.0) -> dict:
    """Draw what the prompt describes (optionally from reference pictures, which makes
    it an edit: 「把這張照片背景換成海邊」). {"ok", "png"} or {"ok": False, "error"}.

    Unlike generate_png (a templated social graphic), the prompt here is the model's
    own description. Words the picture must show are NOT asked of the image model -
    it draws plausible strokes - the caller lays them out in a real font."""
    key = _api_key()
    if not key:
        return {"ok": False, "error": "no_gemini_key"}
    parts: list = [{"text": prompt}]
    for ref in references or []:
        mime = "image/png" if str(ref.get("mime") or "").endswith("png") else "image/jpeg"
        parts.append({"inline_data": {"mime_type": mime,
                                      "data": base64.b64encode(ref["bytes"]).decode("ascii")}})
    aspect = aspect if aspect in _ASPECTS else "1:1"
    try:
        from app.providers import http_client_factory

        url = (f"https://generativelanguage.googleapis.com/v1beta/models/{_image_model()}"
               ":generateContent")
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}
        bodies = [{"contents": [{"parts": parts}],
                   "generationConfig": {"responseModalities": ["IMAGE"],
                                        "imageConfig": {"aspectRatio": aspect}}},
                  # A model that does not take imageConfig refuses the whole request.
                  {"contents": [{"parts": parts}]}]
        last = ""
        with http_client_factory.make_httpx_client(timeout=timeout) as client:
            for body in bodies:
                resp = client.post(url, json=body, headers=headers)
                if resp.status_code != 200:
                    last = f"http_{resp.status_code}"
                    if resp.status_code in (400,):
                        continue
                    break
                data = resp.json()
                for cand in data.get("candidates", []) or []:
                    for part in (cand.get("content", {}) or {}).get("parts", []) or []:
                        inl = part.get("inlineData") or part.get("inline_data")
                        if inl and inl.get("data"):
                            return {"ok": True, "png": base64.b64decode(inl["data"]),
                                    "aspect_honoured": "generationConfig" in body}
                block = ((data.get("promptFeedback") or {}).get("blockReason")
                         or next((c.get("finishReason") for c in data.get("candidates") or []
                                  if c.get("finishReason") not in (None, "STOP")), ""))
                last = f"no_image:{block}" if block else "no_image"
                break
        return {"ok": False, "error": last or "no_image"}
    except Exception as e:  # noqa: BLE001
        logger.info("gemini image generate failed: %s", e)
        return {"ok": False, "error": f"{type(e).__name__}"}
