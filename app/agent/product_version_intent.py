"""Deterministic answer for Xiaoyan's public product version."""

from __future__ import annotations

import re

from app import RELEASE_VERSION
from app.agent import progress


# Whose version: 小言's own, so 小言 (or its configured name), 你 or 自己 has to be the
# subject. Any sentence with 版本 used to be answered with 小言's version -
# 「Python 最新版本是多少」, 「新版本的 iPhone 什麼時候出」, 「Excel 版本太舊怎麼辦」 and
# 「這份合約是第幾版本」 included. The subject sits right before the version words,
# with only 現在/目前/的/是/什麼/哪個 between, so 「你知道新版本的 iPhone…」 is not it.
_SELF = r"(?:你自己|(?<!迷)你|妳|自己|小言|{name})"
_SELF_VERSION = (r"{self}\s*(?:現在|目前|當前)?\s*(?:的)?\s*(?:產品)?\s*(?:是|用的是|跑的是)?\s*"
                 r"(?:什麼|哪個|哪一個|哪一|第幾|幾)?\s*(?:版本(?:號)?|版號|version|(?<=幾)版)")


def _subject() -> str:
    try:
        from app.voice import wake_names

        name = re.escape(wake_names.configured_name())
    except Exception:  # noqa: BLE001
        name = "小言"
    return _SELF.format(name=name or "小言")


def is_version_question(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw:
        return False
    lowered = raw.lower()
    if any(verb in lowered for verb in ("更新版本", "升級版本", "安裝版本", "下載版本")):
        return False
    return bool(re.search(_SELF_VERSION.format(self=_subject()), raw, re.I))


def message() -> str:
    return f"小言 AI 目前的產品版本是 {RELEASE_VERSION}。"


def answer(text: str) -> dict | None:
    if not is_version_question(text):
        return None
    return {
        "status": progress.DONE,
        "friendly_message": message(),
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "product_version_inquiry", "tool_loop": False},
    }
