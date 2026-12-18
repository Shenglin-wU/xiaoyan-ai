"""The computer's speaker volume, said in a sentence - answered without the model.

「音量調到15」 had no fixed route: every volume change took a model round (3-5 s), and
on 2026-11-20 22:27 the round met Google's spend-cap rate limit and the volume never
changed; 「音量幫我，調到15」 a minute later went through the model to `system_set_audio`.
Volume is a switch, like the media keys beside it in the router.

`parse` reads only a sentence that is about the SPEAKER volume and nothing else:
- 音量／聲音 + 調到／設成／改成… + a number (15、15%、百分之十五、十五趴)
- 音量 15
- 大聲一點／調大／調高 (+STEP), 小聲一點／調小／調低 (-STEP)
- 靜音 / 取消靜音、打開聲音、解除靜音
A question, the microphone, a video or song being edited, 小言's own speaking voice
(你講話小聲一點), or a second request is not this route's (the model reads it).
"""

from __future__ import annotations

import re
from typing import Optional

STEP = 10

_POLITE_RE = re.compile(r"^(?:請|麻煩|幫我|幫忙|可以|你|把|將|電腦的?|喇叭的?|系統的?|[，,\s])+")
_TAIL_RE = re.compile(r"(?:一下|吧|啦|喔|好嗎|好了|謝謝|，|。|！|!|～|~|\s)+$")
_NOT_THIS_RE = re.compile(
    r"麥克風|收音|影片|視頻|配樂|背景音樂|字幕|剪|錄|旁白|配音|講話|說話|念|唸|你的聲音|語音|回覆|"
    r"[?？嗎]|多少|幾%|幾趴|為什麼|怎麼")
_NUMBER_RE = r"(?:百分之)?([0-9０-９]{1,3}|[零一二兩三四五六七八九十百]{1,4})\s*(?:%|％|趴|percent)?"
_SET_RE = re.compile(r"^(?:音量|聲音)\s*(?:幫我)?\s*[，,]?\s*(?:調到|調成|設到|設成|設為|改到|改成|調整到|開到|到)?\s*"
                     + _NUMBER_RE + r"$")
_UP_RE = re.compile(r"^(?:音量|聲音)?\s*(?:調大|調高|開大|大聲|大一點|大聲一點|再大聲一點|再大一點|調大一點|調高一點)$"
                    r"|^(?:大聲一點|大聲點|再大聲一點)$")
_DOWN_RE = re.compile(r"^(?:音量|聲音)?\s*(?:調小|調低|關小|小聲|小一點|小聲一點|再小聲一點|再小一點|調小一點|調低一點)$"
                      r"|^(?:小聲一點|小聲點|再小聲一點)$")
_MUTE_RE = re.compile(r"^(?:靜音|(?:把)?(?:聲音|音量)(?:關掉|關閉|關起來)|(?:關掉|關閉)(?:聲音|音量))$")
_UNMUTE_RE = re.compile(r"^(?:取消靜音|解除靜音|關閉靜音|(?:打開|開啟)(?:聲音|音量)|(?:聲音|音量)(?:打開|開啟))$")


def _number(token: str) -> Optional[int]:
    token = token.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    if token.isdigit():
        n = int(token)
    else:
        from app.agent import zh_numbers

        n = zh_numbers.to_int(token)
    if n is None or not 0 <= int(n) <= 100:
        return None
    return int(n)


def parse(message: str) -> Optional[dict]:
    """{"volume_percent": n} | {"delta": ±STEP} | {"muted": bool} | None."""
    raw = str(message or "").strip()
    if not raw or len(raw) > 24 or _NOT_THIS_RE.search(raw):
        return None
    t = _TAIL_RE.sub("", _POLITE_RE.sub("", raw)).strip()
    if not t:
        return None
    m = _SET_RE.match(t)
    if m:
        n = _number(m.group(1))
        return {"volume_percent": n} if n is not None else None
    if _UP_RE.match(t):
        return {"delta": STEP}
    if _DOWN_RE.match(t):
        return {"delta": -STEP}
    if _UNMUTE_RE.match(t):
        return {"muted": False}
    if _MUTE_RE.match(t):
        return {"muted": True}
    return None


def arguments(parsed: dict, current: Optional[int]) -> Optional[dict]:
    """The `system_set_audio` arguments for what was asked. A step needs the current
    volume; without it there is nothing to step from."""
    if "volume_percent" in parsed:
        return {"volume_percent": parsed["volume_percent"], "muted": False}
    if "delta" in parsed:
        if current is None:
            return None
        return {"volume_percent": max(0, min(100, int(current) + int(parsed["delta"]))), "muted": False}
    if "muted" in parsed:
        return {"muted": bool(parsed["muted"])}
    return None
