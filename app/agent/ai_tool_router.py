"""AI-tool routing brain (「調度大腦」) — the user says one sentence; 小言 decides
WHICH AI does the job, site-agnostically.

Two-stage decision, injected into the loop as a hint (the LLM stays the decision
maker and may override on real tool results):

  1. classify_capability(text/understanding) → the capability the request needs
     (image / music / video / slides / document / code / data / speech / translate
     / chat).
  2. route(...) →
       • NATIVE-FIRST: if 小言 has its OWN local tool for the capability
         (image_gen / create_presentation / create_document / run_python /
         data_analyze / SAPI TTS), prefer it — no login, no fragile web takeover,
         verifiable. This is the honest best answer for most "用 AI 做 X" asks.
       • else point at the best WEB AI service for that capability (a catalog of
         WHERE, not HOW — no per-site automation, no fixed flow). Execution reuses
         the generic browser takeover (UIA → Vision → coordinates), which needs the
         user's logged-in browser for login-walled services.

The catalog is pure WHERE-knowledge (capability → services). It never encodes how to
click a specific site — that violates the project's "禁止固定網站流程" rule. HOW stays a
live, generic decision in the loop.
"""

from __future__ import annotations

from typing import Any

from app.agent.capability_patterns import CAPABILITY_SIGNALS, PDF_SIGNALS
from app.agent import human_web_operation

# --- capabilities ---------------------------------------------------------------
IMAGE = "image_generation"
MUSIC = "music_generation"
VIDEO = "video_generation"
SLIDES = "slides_generation"
PDF = "pdf_document"
DOCUMENT = "document_writing"
CODE = "code_generation"
DATA = "data_analysis"
SPEECH = "speech_synthesis"
TRANSLATE = "translation"
CHAT = "chat_general"

# Capability → substrings that signal it. Traditional-Chinese first, then a few
# English/loan terms real users type. Order matters: route() checks the most
# specific capabilities before the general ones.
_SIGNALS: list[tuple[str, tuple[str, ...]]] = [
    (VIDEO, CAPABILITY_SIGNALS[VIDEO]),
    (MUSIC, CAPABILITY_SIGNALS[MUSIC]),
    (IMAGE, CAPABILITY_SIGNALS[IMAGE]),
    (SLIDES, CAPABILITY_SIGNALS[SLIDES]),
    (PDF, PDF_SIGNALS),
    (SPEECH, CAPABILITY_SIGNALS[SPEECH]),
    (TRANSLATE, CAPABILITY_SIGNALS[TRANSLATE]),
    (DATA, CAPABILITY_SIGNALS[DATA]),
    (CODE, CAPABILITY_SIGNALS[CODE]),
    (DOCUMENT, CAPABILITY_SIGNALS[DOCUMENT]),
]

# Done by the brain model in its own reply, no tool and no website.
MODEL_ITSELF = "model_itself"

# 小言's OWN local tool per capability (None = no native tool → use a web AI).
# These names match real exposed tools / capabilities in this codebase.
_NATIVE: dict[str, str | None] = {
    IMAGE: "create_image",          # app/agent/providers/image_gen.py (Gemini native)
    SLIDES: "create_presentation",  # app/tools/office.py (python-pptx)
    PDF: "create_pdf",              # app/tools/office.py (Chromium print-to-PDF)
    DOCUMENT: "create_document",    # app/tools/office.py (python-docx) — or the model writes
    CODE: "run_python",             # app/tools/code_exec.py — or the model writes code
    DATA: "data_analyze",           # app/agent/data_analysis.py
    SPEECH: "create_speech",        # app/tools/audio.py (Gemini TTS → WAV) — SAPI is the fallback
    # The brain model itself translates: 「小言無內建模型，最合適的網路 AI：Google Translate」
    # pointed the model at a browser for a sentence it can translate in one round
    # (owner, 2026-11-07: 「有些簡單的事情小言可以直接做就不用特地丟到網頁做」). A named
    # service (「用 Google 翻譯」) still goes there.
    TRANSLATE: MODEL_ITSELF,
    # Instrumental music made on this machine (free); the paid Lyria tool stays off.
    MUSIC: "make_music",            # app/tools/music.py (numpy synthesis, no licence question)
    # A whole film from one instruction; the owner's own footage goes to video_edit
    # (_video_tool); one short AI clip is create_video (Veo, paid, owner turned it on).
    VIDEO: "video_produce",         # app/tools/video_produce.py
    CHAT: None,
}

# Catalog: capability → known WEB AI services (WHERE, not HOW). needs_login marks
# the ones behind a sign-in (need the user's logged-in browser + the vision/UIA
# takeover). no_login=True means a public/no-account mode usually exists.
_CATALOG: dict[str, list[dict[str, Any]]] = {
    IMAGE: [
        {"name": "ChatGPT (DALL·E)", "url": "https://chatgpt.com", "needs_login": True},
        {"name": "Ideogram", "url": "https://ideogram.ai", "needs_login": True},
        {"name": "Leonardo AI", "url": "https://leonardo.ai", "needs_login": True},
    ],
    MUSIC: [
        {"name": "Suno", "url": "https://suno.com", "needs_login": True},
        {"name": "Udio", "url": "https://udio.com", "needs_login": True},
    ],
    VIDEO: [
        {"name": "Runway", "url": "https://runwayml.com", "needs_login": True},
        {"name": "Pika", "url": "https://pika.art", "needs_login": True},
        {"name": "Kling AI", "url": "https://klingai.com", "needs_login": True},
    ],
    SLIDES: [
        {"name": "Gamma", "url": "https://gamma.app", "needs_login": True},
    ],
    DOCUMENT: [
        {"name": "ChatGPT", "url": "https://chatgpt.com", "needs_login": True},
        {"name": "Claude", "url": "https://claude.ai", "needs_login": True},
    ],
    CODE: [
        {"name": "ChatGPT", "url": "https://chatgpt.com", "needs_login": True},
        {"name": "Claude", "url": "https://claude.ai", "needs_login": True},
    ],
    TRANSLATE: [
        {"name": "Google Translate", "url": "https://translate.google.com", "needs_login": False, "no_login": True},
        {"name": "DeepL", "url": "https://www.deepl.com/translator", "needs_login": False, "no_login": True},
    ],
}

# A person who says 「用 ChatGPT 問一下」 has already decided who does the job. That
# request classified as ordinary chat and 小言 answered from its own model instead —
# which is not using the tool, it is talking over the user. Naming a service is the
# clearest routing signal there is, so it outranks every other rule.
_NAMED_SERVICES = (
    ("ChatGPT", "https://chatgpt.com", ("chatgpt", "chat gpt", "gpt")),
    ("Claude", "https://claude.ai", ("claude", "克勞德")),
    ("Gemini", "https://gemini.google.com", ("gemini", "雙子")),
    ("Perplexity", "https://www.perplexity.ai", ("perplexity",)),
    ("Grok", "https://grok.com", ("grok",)),
    ("NotebookLM", "https://notebooklm.google.com", ("notebooklm", "notebook lm")),
    ("Gamma", "https://gamma.app", ("gamma",)),
    ("DeepL", "https://www.deepl.com/translator", ("deepl",)),
    ("Google Translate", "https://translate.google.com", ("google 翻譯", "google translate")),
)
_USE_VERBS = ("用", "去", "上", "開", "問", "叫", "透過", "使用", "ask", "use", "open")


def named_service(text: str) -> dict[str, Any] | None:
    """The service the user asked for by name, when they asked to USE it.

    A bare mention is not a request: 「ChatGPT 是什麼」 and 「我昨天用 ChatGPT 查過」 are
    about it, not instructions to go there. A use verb near the name is.
    """
    t = (text or "").lower()
    for name, url, aliases in _NAMED_SERVICES:
        for alias in aliases:
            at = t.find(alias)
            if at < 0:
                continue
            window = t[max(0, at - 6):at]
            after = t[at + len(alias):at + len(alias) + 8]
            # 「我昨天用 ChatGPT 查過了，你幫我整理」 is a report, not an instruction: the
            # user already did it and is asking 小言 for something else.
            past = any(w in window for w in ("昨天", "剛剛", "剛才", "之前", "上次", "已經")) \
                    or any(w in after for w in ("過了", "查過", "問過", "用過", "看過"))
            if any(v in window for v in _USE_VERBS) and not past:
                no_login = url in ("https://translate.google.com",
                                   "https://www.deepl.com/translator")
                return {"name": name, "url": url, "needs_login": not no_login}
    return None


_LABEL = {
    IMAGE: "生成圖片", MUSIC: "生成音樂", VIDEO: "生成影片", SLIDES: "製作簡報",
    PDF: "製作 PDF", DOCUMENT: "撰寫文件", CODE: "撰寫程式", DATA: "資料分析", SPEECH: "語音合成",
    TRANSLATE: "翻譯", CHAT: "一般對話",
}


# A create-verb and a media noun can be separated by arbitrary words
# ("生成一支產品介紹影片" / "寫一首關於海的歌"), which fixed substrings miss — so after the
# signal pass we check per-capability verb+noun co-occurrence, excluding play/watch
# verbs so "播放這部影片" / "播放這首歌" are never mistaken for "generate".
_PLAY_VERBS = ("播放", "觀看", "看一", "看這", "打開", "播一", "聽這", "聽一")
_MEDIA_RULES: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    (VIDEO, ("影片", "短片", "短影音", "影音", "動畫", "影像", "vlog", "reels"),
     ("生成", "製作", "做", "產生", "剪", "創作", "來")),
    (MUSIC, ("歌", "曲", "音樂", "旋律"), ("寫", "作", "做", "生成", "產生", "創作", "編", "來")),
    (IMAGE, ("插畫", "插圖", "海報", "logo", "圖"), ("畫", "生成", "製作", "做", "設計", "產生", "來")),
]


def classify_capability(text: str, understanding: dict[str, Any] | None = None) -> str:
    """The capability a request needs. Signal-first over the raw text; falls back to
    the understanding's intent when the text has no explicit signal."""
    t = (text or "").lower().strip()
    # A picture FOR a video (封面 / 縮圖) is a picture; anything else naming a video is
    # a video (media_intent decides both, for every route).
    from app.agent import media_intent

    if media_intent.deliverable(t) == media_intent.PICTURE and media_intent._PICTURE_FOR_VIDEO_RE.search(t):
        return IMAGE
    # Media generation (create-verb + media noun, no play verb) wins over the generic
    # signal loop, so "幫我寫一首關於海的歌" routes to music, not document via "寫".
    video = media_intent.is_video_request(t)
    if not any(p in t for p in _PLAY_VERBS):
        for cap, nouns, verbs in _MEDIA_RULES:
            if any(n in t for n in nouns) and any(v in t for v in verbs):
                return VIDEO if cap == IMAGE and video else cap
    for cap, signals in _SIGNALS:
        if any(s in t for s in signals):
            # 「影片裡的插圖換成貓」 is about the video; its pictures are the video's.
            return VIDEO if cap == IMAGE and video else cap
    intent = ((understanding or {}).get("intent") or "").lower()
    if intent in ("compose_document",):
        return DOCUMENT
    return CHAT


def _enabled(tool: str) -> bool:
    """False only for a registered tool that is staged (switched off on purpose).

    Some built-ins are not registry tools at all (image making has its own route), so
    「not in the registry」 is not 「off」.
    """
    try:
        from app.tools import registry
        from app.tools.contracts import STABLE

        registry.ensure_loaded()
        spec = registry.get(tool)
    except Exception:  # noqa: BLE001
        return True
    return spec is None or spec.state == STABLE


# Footage the owner already has: cutting it is video_edit, not making a new film.
_EDITS_FOOTAGE = ("剪", "這支", "那支", "我拍", "拍的", "錄的", "影片檔", ".mp4", ".mov", "加字幕", "上字幕")


def _video_tool(text: str) -> str:
    t = (text or "").lower()
    return "video_edit" if any(w in t for w in _EDITS_FOOTAGE) else "video_produce"


# Music without a voice is made here (make_music); a song someone sings is made by the
# owner's Gemini app (make_song, 2026-10-19).
_INSTRUMENTAL = ("配樂", "純音樂", "背景音樂", "bgm", "伴奏", "無人聲", "沒有人聲", "不要人聲", "輕音樂",
                 "旋律", "beat")
_SUNG = ("歌", "人聲", "唱", "song", "vocal")    # 「一首中秋節的歌」: 歌 anywhere is a song


def _music_tool(text: str) -> str:
    t = (text or "").lower()
    if any(w in t for w in _INSTRUMENTAL):
        return "make_music"
    return "make_song" if any(w in t for w in _SUNG) else "make_music"


def route(text: str, understanding: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decide who does the job. Returns
    {capability, label, use_native, native_tool, web_candidates, needs_login,
     needs_web_ai, reason}. Never drives anything — a hint for the loop."""
    chosen = named_service(text)
    if chosen:
        # The user picked the tool. Honour that instead of answering it ourselves.
        return {
            "capability": CHAT, "label": chosen["name"],
            "use_native": False, "native_tool": None,
            "web_candidates": [chosen], "needs_login": bool(chosen["needs_login"]),
            "needs_web_ai": True, "user_named_service": True,
            "reason": (f"使用者指名要用 {chosen['name']}（{chosen['url']}）。"
                       "照他說的去操作那個網站，不要改用小言自己的模型回答。"),
        }
    cap = classify_capability(text, understanding)
    native = (_video_tool(text) if cap == VIDEO else _music_tool(text) if cap == MUSIC
              else _NATIVE.get(cap))
    if native and native != MODEL_ITSELF and not _enabled(native):
        # A built-in the owner has not switched on (paid music / video generation) is
        # not a route. Pointing the model at it anyway made it reach for the tool on
        # 「歡迎首歌」 (a misheard 「換一首歌」) and bill a Lyria clip.
        return {
            "capability": cap, "label": _LABEL.get(cap, cap),
            "use_native": False, "native_tool": None, "web_candidates": [],
            "needs_login": False, "needs_web_ai": False, "generation_disabled": True,
            "reason": (f"「{_LABEL.get(cap, cap)}」生成目前沒有開放（會產生費用）。"
                       "如果使用者是想聽音樂或看影片，就去 YouTube 找現成的來播；"
                       "如果真的要生成，老實說這個功能還沒開，不要改用其他網站生成。"),
        }
    if native:
        return {
            "capability": cap, "label": _LABEL.get(cap, cap),
            "use_native": True, "native_tool": native,
            "web_candidates": [], "needs_login": False, "needs_web_ai": False,
            "reason": f"這是「{_LABEL.get(cap, cap)}」，小言有內建能力可直接完成，不必開網站或登入。",
        }
    candidates = _CATALOG.get(cap, [])
    if not candidates:
        return {
            "capability": cap, "label": _LABEL.get(cap, cap),
            "use_native": False, "native_tool": None, "web_candidates": [],
            "needs_login": False, "needs_web_ai": False,
            "reason": "這是一般對話/其他任務，依現有工具與判斷處理即可。",
        }
    needs_login = all(c.get("needs_login") for c in candidates)
    best = candidates[0]
    reason = (f"這是「{_LABEL.get(cap, cap)}」，小言沒有內建模型，最合適的網路 AI 是 {best['name']}"
              f"（{best['url']}）。")
    if needs_login:
        reason += "此服務需要你已登入的帳號，並要用可見瀏覽器操作。"
    return {
        "capability": cap, "label": _LABEL.get(cap, cap),
        "use_native": False, "native_tool": None,
        "web_candidates": candidates, "needs_login": needs_login,
        "needs_web_ai": True, "reason": reason,
    }


def directive(decision: dict[str, Any]) -> str:
    """A short natural-language hint injected into the loop system prompt so the model
    routes correctly. Empty for plain chat."""
    cap = decision.get("capability")
    if decision.get("user_named_service"):
        pick = (decision.get("web_candidates") or [{}])[0]
        # Answering from our own search and presenting it as the result is a silent
        # substitution: the user chose who should do the job. Doing it ourselves may
        # be the only option, but then they have to be told.
        line = (f"AI 調度:使用者指名要用 {pick.get('name')}（{pick.get('url')}）。"
                "請用可見瀏覽器實際去操作那個網站（UIA→Vision→座標），把問題輸入進去、"
                "等它回答、再把答案帶回來。")
        if decision.get("needs_login"):
            line += "該服務需要使用者已登入的帳號。"
        line += ("若真的做不到（未登入、看不清畫面、網站擋住），必須明講你沒有用 "
                 f"{pick.get('name')}、卡在哪一步，以及你改用什麼方式回答——"
                 "不可以自己搜尋完就當成使用者要的結果交出去。")
        return line + human_web_operation.directive(decision)
    if cap == CHAT:
        return ""
    if decision.get("use_native") and decision.get("native_tool") == MODEL_ITSELF:
        return (f"AI 調度:「{decision['label']}」你自己就能做：直接在回覆裡完成，不要開網站、"
                "不要呼叫工具、不要要求登入。")
    if decision.get("use_native"):
        extra = ""
        if decision.get("native_tool") == "create_pdf":
            extra = " 使用者明確要 PDF 時必須呼叫 create_pdf，不要改成 create_document 或 DOCX。"
        elif decision.get("native_tool") == "video_produce":
            extra = (" 使用者只給主題就自己寫腳本（每段旁白、畫面、大字），一次呼叫 video_produce 做出完整影片，"
                     "中間不要問；只要幾秒的 AI 動態畫面才用 create_video，剪使用者現有的影片用 video_edit。")
        elif decision.get("native_tool") == "video_edit":
            extra = " 先用 video_find 找到使用者說的影片，再用 video_edit 剪；大方向自己做決定，不要一步步問。"
        elif decision.get("native_tool") == "make_music":
            extra = (" make_music 做的是沒有人聲的純音樂配樂（免費、無版權問題）；"
                     "使用者要的是有歌詞、有人唱的歌就老實說做不到，可以提議做一段配樂或去 YouTube 找現成的歌。")
        return (f"AI 調度:此請求屬「{decision['label']}」，優先用小言內建能力（{decision['native_tool']}）"
                f"直接完成，不要為此開網站或要求登入。{extra}")
    if decision.get("needs_web_ai"):
        names = "、".join(c["name"] for c in decision.get("web_candidates", [])[:3])
        line = (f"AI 調度:此請求屬「{decision['label']}」，小言無內建模型，"
                f"最合適的網路 AI：{names}。")
        if decision.get("needs_login"):
            line += ("這些服務需使用者已登入的帳號，用可見瀏覽器（UIA→Vision→座標）操作；"
                     "若未登入或無法看清畫面，要誠實說明卡在哪，不可假裝完成。")
        line += "不要為單一網站寫死流程，操作方式即時判斷。"
        line += human_web_operation.directive(decision)
        return line
    return ""


# A first-person claim that the named service was actually consulted: 「我為您向 GPT
# 查詢」, 「我這就去 GPT 幫我們繪製」, 「問了 ChatGPT」. Naming the service is not the
# same as having used it, and the reply that claims it hardest is the one a reader
# is most likely to believe.
_USED_CLAIM = ("查詢", "詢問", "問了", "問過", "請教", "生成", "繪製", "幫我們", "幫你", "幫您",
               "跑了一次", "詢問了", "問完")
_USED_VERBS = ("向", "跟", "去", "用", "透過", "請", "問")


def claims_it_used(reply: str, name: str) -> bool:
    """True when the reply asserts the named service was consulted."""
    text = reply or ""
    if not name or name not in text:
        return False
    for idx in range(len(text)):
        if not text.startswith(name, idx):
            continue
        before = text[max(0, idx - 10):idx]
        after = text[idx + len(name):idx + len(name) + 14]
        if any(v in before for v in _USED_VERBS) and any(c in after for c in _USED_CLAIM):
            return True
        if any(c in before for c in _USED_CLAIM):
            return True
    return False


def substitution_note(decision: dict[str, Any], reply: str, *, used_browser: bool) -> str:
    """The sentence owed to a user whose chosen service was not the one used, or "".

    The prompt asks the model to go and use the service the user named. When it
    could not - for a long time it had no browser tools at all - it runs its own
    search and hands the result over. Sometimes it also says it asked the service.

    This used to fall silent whenever the reply mentioned the service by name, on
    the theory that repeating the name was redundant. The effect was the opposite:
    「我為您向 GPT 查詢」 contains the name, so the correction was suppressed exactly
    where the reply was least true."""
    if used_browser or not decision.get("user_named_service"):
        return ""
    name = str((decision.get("web_candidates") or [{}])[0].get("name") or "")
    if not name:
        return ""
    if claims_it_used(reply, name):
        return (f"（更正：我上面說得不對——我沒有真的去 {name} 問。那要在可見瀏覽器裡"
                "操作你已登入的帳號，我這次是自己查資料整理的。"
                "要我實際去那個網站操作的話，把瀏覽器開著再跟我說一次。）")
    return (f"（說明：我沒有真的去 {name} 問——那要在可見瀏覽器裡操作你已登入的帳號。"
            "上面是我自己查資料整理的。要我實際去那個網站操作的話，"
            "把瀏覽器開著再跟我說一次。）")

