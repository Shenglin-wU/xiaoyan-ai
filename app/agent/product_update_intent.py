"""Deterministic intent handling for updating the Xiaoyan desktop app."""

from __future__ import annotations

import re

from app.agent import progress


_BARE_UPDATE_RE = re.compile(r"^(?:幫我)?(?:更新|升級)(?:一下)?[。.!！?？]?$", re.I)
# 程式 / 軟體 alone are any program: 「幫我下載一個修圖軟體」 updated 小言.
_PRODUCT_UPDATE_RE = re.compile(
    r"(?:更新|升級|安裝|下載).{0,6}(?:小言|你自己|你的(?:程式|軟體|應用程式))"
    r"|(?:小言|你自己|你的(?:程式|軟體|應用程式)).{0,6}(?:更新|升級|最新版)",
    re.I,
)
_CHECK_UPDATE_RE = re.compile(
    r"(?:檢查|查看|看看|確認).{0,6}(?:小言|程式|軟體|應用程式)?.{0,4}更新"
    r"|(?:小言|程式|軟體|應用程式).{0,6}(?:有更新|最新版本)",
    re.I,
)


# 「檢查一下自己是不是最新的」 asked whether 小言 ITSELF is up to date. Nothing matched
# (no 更新, and 自己 was not a subject), so the model guessed 「the latest news」 from an
# earlier topic and reported on 桃園. Asking whether you are the newest is a check.
_SELF = r"(?:你自己|你|自己|小言|程式|軟體|應用程式|{name})"
_SELF_IS_LATEST = (r"{self}\s*(?:現在|目前)?\s*(?:是不是|是否|是|有沒有|還是不是)\s*"
                   r"(?:已經)?\s*(?:最新|新版|最新版|最新版本|最新的)")
_ASK_NEW_VERSION = r"{self}\s*(?:有沒有|有)\s*(?:新版|新版本|更新)"
# Only 小言 itself may sit between the words: 「查一下LINE有沒有更新」 is about LINE.
_CHECK_WORDS_RE = re.compile(r"(?:檢查|查看|看看|看一下|查一下|確認)一?下?(?:你|小言|你自己)?的?(?:有沒有|有無)?(?:新版|更新)")


def _asks_if_self_is_latest(raw: str) -> bool:
    try:
        from app.voice import wake_names

        name = re.escape(wake_names.configured_name())
    except Exception:  # noqa: BLE001
        name = "小言"
    subject = _SELF.format(name=name)
    return bool(re.search(_SELF_IS_LATEST.format(self=subject), raw, re.I)
                or re.search(_ASK_NEW_VERSION.format(self=subject), raw, re.I)
                or _CHECK_WORDS_RE.search(raw))


# 小言's own folders carry its name (Downloads / Videos / Pictures 「小言作品」, Music
# 「小言配樂」), and 下載 is also the Downloads folder. 「…剪成短影音，存到下載的小言作品
# 資料夾」 read as 「下載 … 小言」 = install an update: the edit was dropped and the orb
# started updating. A folder named after 小言, or 下載 as a place, is not 小言 itself.
_OWN_FOLDER_RE = re.compile(r"小言(?:作品|配樂)")
_DOWNLOADS_AS_PLACE_RE = re.compile(
    r"(?:存到|存在|存進|放到|放在|放進|移到|搬到|丟到|到|在)\s*下載(?:的|資料夾|裡|裡面)?"
    r"|下載(?:資料夾|的資料夾)")


def classify(text: str) -> str | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    raw = _DOWNLOADS_AS_PLACE_RE.sub("□", _OWN_FOLDER_RE.sub("□", raw))
    if _BARE_UPDATE_RE.fullmatch(raw):
        return "clarify"
    if _CHECK_UPDATE_RE.search(raw) or _asks_if_self_is_latest(raw):
        return "check"
    if _PRODUCT_UPDATE_RE.search(raw):
        return "install"
    return None


def answer(text: str) -> dict | None:
    action = classify(text)
    if action is None:
        return None
    if action == "clarify":
        message = "你要更新什麼？如果是更新小言，請說「更新小言」。"
        status = progress.NEEDS_USER_ATTENTION
    elif action == "check":
        message = "我現在檢查小言更新。"
        status = progress.DONE
    else:
        message = "收到，我現在檢查並準備更新小言。"
        status = progress.DONE
    return {
        "status": status,
        "friendly_message": message,
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {
            "reason": f"product_update_{action}",
            "product_update_action": action,
            "tool_loop": False,
        },
    }
