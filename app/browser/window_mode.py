"""Two browser window modes the user switches with one sentence (step 1).

- BACKGROUND (default): the bundled browser runs visible but UNFOCUSED — 小言 navigates
  / reads / plays without seizing the window the user is typing in (foreground_guard
  hands focus back after launch).
- FOREGROUND (on command): the browser is brought to / kept in front so the user can
  watch and 小言 can do visual operations.

「搶不搶電腦由使用者決定」: default background, switch to foreground only when the user
says so, switch back after. This module is JUST the state + the one-sentence detector;
the launch focus policy reads it via foreground_guard, and (a later chunk) an active
re-front of an already-open window. State-changing actions still go through the existing
safety / confirmation gate regardless of mode — the mode never bypasses safety.
"""

from __future__ import annotations

from typing import Optional

BACKGROUND = "background"
FOREGROUND = "foreground"
_SETTING = "browser_window_mode"

# One-sentence switch phrases. Specific enough not to fire on incidental text (we match
# 「用前台 / 切前台 / 換前端」not a bare 「前台」). 前端/後端 are the user's habitual words
# for the foreground/background browser, so both 前台/前端 and 後台/後端/背景 are accepted.
_FOREGROUND_CUES = ("用前台", "切前台", "切到前台", "切去前台", "到前台", "開到前台",
                    "換前台", "換到前台", "前台模式",
                    "用前端", "切前端", "切到前端", "切去前端", "換前端", "換到前端",
                    "到前端", "前端頁面", "前端模式", "前景模式",
                    "顯示出來操作", "我要看著", "開到前面", "拿到前面")
_BACKGROUND_CUES = ("切背景", "用背景", "背景就好", "回背景", "切回背景", "退到背景",
                    "收到背景", "背景模式", "背景執行",
                    "用後台", "切後台", "切到後台", "換後台", "換到後台", "回後台", "後台模式",
                    "用後端", "切後端", "切到後端", "換後端", "換到後端", "回後端", "後端模式",
                    "不用顯示", "別搶焦點", "不要搶焦點")


# Words that are about many things besides the browser: 「這段 API 回傳到前端要怎麼處理」
# and 「這段不用顯示在報告裡」 switched (and saved) the browser mode. They count only in a
# sentence that is about the browser or how 小言 works on screen.
_AMBIGUOUS_CUES = ("用前端", "切前端", "切到前端", "切去前端", "換前端", "換到前端", "到前端", "前端頁面",
                   "我要看著", "不用顯示", "用後端", "切後端", "切到後端", "換後端", "換到後端", "回後端")
_ABOUT_THE_BROWSER = ("瀏覽器", "網頁", "chrome", "edge", "視窗", "模式", "操作", "畫面", "前台", "背景")


def _is_about_the_browser(message: str) -> bool:
    low = (message or "").lower()
    return any(w in low for w in _ABOUT_THE_BROWSER)


def detect_command(message: str) -> Optional[str]:
    """FOREGROUND / BACKGROUND if the message is a one-sentence mode switch, else None.
    Pure — testable without any browser."""
    m = message or ""
    hits = [c for c in _FOREGROUND_CUES + _BACKGROUND_CUES if c in m]
    import re as _re

    bare = len(_re.sub(r"[\s，,。.!！?？]|請|幫我|改|就好|吧|一下", "", m)) <= 6     # 「用前端」 said on its own
    # Said first, it is the owner's way of switching before a task (「用前端幫我播放YouTube」);
    # inside a sentence it is about something else (「回傳到前端」).
    leads = _re.sub(r"^(?:請|幫我|麻煩|改|先)+", "", m.strip()).startswith(tuple(hits))
    if hits and all(c in _AMBIGUOUS_CUES for c in hits) and not (bare or leads or _is_about_the_browser(m)):
        return None
    if any(c in m for c in _FOREGROUND_CUES):
        return FOREGROUND
    if any(c in m for c in _BACKGROUND_CUES):
        return BACKGROUND
    return None


# Explicit action/content words that unambiguously mean 'also do something'.
_TASK_SIGNALS = ("播放", "打開", "開啟", "搜尋", "下載", "登入", "整理", "預訂", "訂購", "截圖",
                 "上傳", "複製", "貼上", "送出", "提交", "儲存", "填寫", "按下", "點擊",
                 "播", "查", "找", "讀", "唸", "念", "發", "寫", "列", "搜", "算", "填", "按", "點",
                 "youtube", "影片", "音樂", "歌", "新聞", "網站", "網頁", "google", "gmail",
                 "facebook", "臉書", "地圖", "天氣", "匯率", "股價", "股票", "翻譯", "表單", "檔案")
# Bare-switch vocabulary (politeness / connectors / switch leftovers). This set is BOUNDED, unlike
# the open-ended list of action verbs — so after removing it, ANY residue means a real task. This
# is what catches verbs not in _TASK_SIGNALS (so a task is never swallowed as a bare switch).
_SWITCH_FILLER = ("幫我", "幫忙", "幫", "請", "麻煩", "謝謝", "謝", "可不可以", "可以", "能不能",
                  "能不", "能", "要不要", "好不好", "好嗎", "好", "嗎", "吧", "喔", "囉", "啦",
                  "耶", "呀", "啊", "一下下", "一下", "一點點", "一點", "模式", "頁面", "畫面",
                  "就好", "現在", "先", "我", "你", "它", "把", "幫個忙",
                  "，", "。", "、", "！", "!", "？", "?", "：", ":", "～", "~", " ", "\t", "\n")


def has_task_after_switch(message: str) -> bool:
    """True when a mode-switch sentence ALSO carries a real task (用前端幫我播放YouTube / 用前台截圖
    / 用前端上傳檔案) — so the caller SETS the mode but still runs the task, instead of only acking
    the switch. Pure + testable. A BARE switch (用前台 / 用前台一下 / 可以用前台嗎 / 請切到前端頁面)
    returns False. Combined signal: an explicit action/content word, OR any residue after the mode
    cue AND the (bounded) politeness/filler vocabulary is removed — so unlisted verbs aren't lost."""
    m = (message or "")
    for c in _FOREGROUND_CUES + _BACKGROUND_CUES:
        m = m.replace(c, " ")
    low = m.lower()
    if any(sig in low for sig in _TASK_SIGNALS):
        return True
    for w in _SWITCH_FILLER:
        m = m.replace(w, "")
    return len(m.strip()) >= 1


def get_mode() -> str:
    try:
        from app.db import database

        mode = database.get_setting(_SETTING, BACKGROUND)
        return mode if mode in (BACKGROUND, FOREGROUND) else BACKGROUND
    except Exception:  # noqa: BLE001 - default to the safe (non-seizing) mode
        return BACKGROUND


def set_mode(mode: str) -> str:
    norm = mode if mode in (BACKGROUND, FOREGROUND) else BACKGROUND
    try:
        from app.db import database

        database.set_setting(_SETTING, norm)
    except Exception:  # noqa: BLE001
        pass
    return norm


def is_background() -> bool:
    return get_mode() == BACKGROUND


def _default_browser_open() -> bool:
    """True if a bundled browser is already open (non-launching check)."""
    try:
        from app.browser import service

        return service.state().get("state") == "ready"
    except Exception:  # noqa: BLE001
        return False


def _default_bring_to_front() -> bool:
    from app.agent import executor

    res = executor.run_tool("browser_bring_to_front", {}, confirmed=False)
    return bool(getattr(res, "success", False))


def apply_now(mode: str, *, browser_open=_default_browser_open,
              bring_to_front=_default_bring_to_front) -> bool:
    """Apply a switch to an ALREADY-OPEN browser immediately (1b). FOREGROUND -> bring
    the open window to front; BACKGROUND -> no-op (the user is focused on 小言, so the
    browser is already not in front). NEVER launches a browser on a bare 「用前台」, and
    never raises. Returns True only if it actively fronted a window."""
    if mode != FOREGROUND:
        return False
    try:
        if not browser_open():
            return False
        return bool(bring_to_front())
    except Exception:  # noqa: BLE001
        return False


def ack_message(mode: str) -> str:
    """A short, honest acknowledgement for a one-sentence switch."""
    if mode == FOREGROUND:
        return ("好，切到前端：之後用瀏覽器我會用你平常的『正常瀏覽器』，開在前面讓你看著、也能幫你點。"
                "（會改東西的動作，像登入、發文、購買、送出，我還是會先問你或讓你看著。）")
    return ("好，切到後端：用瀏覽器時我會用獨立的背景瀏覽器做（導航、讀資料、播放），不搶你的前台焦點，"
            "你電腦照常用。")
