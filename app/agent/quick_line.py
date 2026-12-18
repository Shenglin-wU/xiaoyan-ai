"""One short line in 小言's own voice, written by the model - not a canned sentence.

「同樣一句話 是不是因為我們的設定只會固定回覆? 能讓他可以用ai思考回復嗎? 不要固定
語句 我希望他幽默一點」: standby and wake-up were answered with the same sentence
every time. These turns must still work without the model (a standby has to stop
小言 even offline), so the model gets a short deadline and a varied local line
stands in when it is slow, unreachable, or says something unusable.
"""
from __future__ import annotations

import random
import re
import threading

TIMEOUT_S = 3.0
MAX_CHARS = 40

_SYSTEM = (
    "你是{name}，使用者的桌面 AI 管家（使用者幫你取的名字就是{name}，自稱時只用這個名字）。"
    "用台灣繁體中文回一句話，口語、自然、帶一點幽默，"
    "像熟悉的助理在說話；不要客服套話、不要表情符號、不要引號、不要換行，"
    "不超過 30 個字。只輸出那一句話。")

STANDBY = "standby"
WAKE = "wake"

_SITUATIONS = {
    STANDBY: "使用者請你進入待機休息。你要答應，並讓他知道叫你的名字就會回來。",
    WAKE: "使用者叫了你的名字把你叫醒，但還沒說要做什麼。你要表示你在，請他直接說。",
}

LOCAL_LINES = {
    STANDBY: (
        "好，我先去旁邊充個電，叫我名字我就回來。",
        "收到，進入省電模式。需要我時喊一聲就好。",
        "好的，我先安靜待命，有事叫我名字。",
        "了解，我去喝杯虛擬咖啡，叫我就回來。",
        "沒問題，我先退到幕後，叫名字我就上場。",
        "好，先休息一下，你一叫我就醒。",
    ),
    WAKE: (
        "我在，今天要交代什麼？",
        "來了來了，請說。",
        "在這裡，有什麼要我處理的？",
        "我醒著呢，直接說就好。",
        "報到！要我做什麼？",
        "在的，說吧，我聽著。",
    ),
}

_last: dict[str, str] = {}
_BAD_RE = re.compile(r"[{}<>`#*]|https?://|\bAI\b|模型|提示詞|prompt", re.I)


def local_line(kind: str, user_title: str = "") -> str:
    """A varied line without the model (never the same one twice in a row)."""
    options = [x for x in LOCAL_LINES.get(kind, ()) if x != _last.get(kind)] or \
        list(LOCAL_LINES.get(kind, ("好的。",)))
    line = random.choice(options)
    _last[kind] = line
    return _address(line, user_title)


def _address(line: str, user_title: str) -> str:
    who = (user_title or "").strip()
    return f"{who}，{line}" if who and not line.startswith(who) else line


def _clean(text: str, name: str = "") -> str:
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    line = line.strip(" 「」『』\"'“”")
    if not line or len(line) > MAX_CHARS or _BAD_RE.search(line):
        return ""
    # The product name is not the assistant's name once the owner renamed it.
    if name and name != "小言" and "小言" in line:
        return ""
    return line


def _ask_model(kind: str, user_text: str, user_title: str, timeout_s: float) -> str:
    from app.agent import model_router
    from app.agent.providers.select import select_provider

    provider, _reason = select_provider()
    if provider is None:
        return ""
    try:
        name = getattr(provider, "name", "")
        fast = model_router.light_model(name)
        if fast:
            provider.model = fast
    except Exception:  # noqa: BLE001
        pass
    who = f"使用者希望被稱為「{user_title}」。" if user_title else ""
    prompt = f"{_SITUATIONS[kind]}{who}使用者剛才說：「{(user_text or '').strip()[:60]}」"
    result: dict = {}

    def call():
        try:
            from app.voice import wake_names
            system = _SYSTEM.format(name=wake_names.configured_name())
            messages = provider.build_initial_messages(system, prompt)
            result["text"] = provider.generate(messages, []).text
        except Exception:  # noqa: BLE001
            result["text"] = ""

    worker = threading.Thread(target=call, daemon=True)
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        return ""
    from app.voice import wake_names
    return _clean(result.get("text", ""), wake_names.configured_name())


_ask_model_impl = _ask_model      # the real call, for tests that fake only the provider


def say(kind: str, user_text: str = "", user_title: str = "", *,
        timeout_s: float = TIMEOUT_S, ask=None) -> str:
    """The model's line when it answers in time, otherwise a varied local one."""
    ask = ask or _ask_model
    if kind == WAKE and "晚安" in (user_text or ""):
        # Said going to bed: 「今天要交代什麼？」 is the wrong answer to it.
        return _address("晚安，好好休息，有事叫我就好。", user_title)
    try:
        line = ask(kind, user_text, user_title, timeout_s)
    except Exception:  # noqa: BLE001
        line = ""
    return _greeted_back(line or local_line(kind, user_title), user_text) if kind == WAKE \
        else (line or local_line(kind, user_title))


def _greeted_back(line: str, user_text: str) -> str:
    """A greeting is answered with the same greeting: 「早安」 got 「在的，說吧，我聽著。」
    (benchmark, 2026-11-07)."""
    text = user_text or ""
    word = "早安" if ("早安" in text or text.strip("，。！!~～ 　") in ("早", "早啊", "早喔")) else \
        "午安" if "午安" in text else ""
    if not word or word in line:
        return line
    return f"{word}！{line}"
