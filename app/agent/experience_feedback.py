"""Human feedback on a just-finished task: did 小言 get it right or wrong?

When the user reacts AFTER a task ("你抓錯頁了 / 那不是我的頁" vs "對，就是這個"), we
flip / reinforce the experiences that task recorded. Classification is by GENERIC
correctness-feedback semantics (negation about the result/target, or affirmation) —
NOT a site keyword and NOT a fixed command list. It is intentionally conservative:
returns "none" unless the message is clearly feedback ABOUT the last result, so an
ordinary next instruction is never swallowed.
"""

from __future__ import annotations

REJECT = "reject"
CONFIRM = "confirm"
NONE = "none"

# correctness / target words the feedback is ABOUT (generic, cross-task)
_ABOUT = ("頁", "個人頁", "貼文", "結果", "風格", "這個", "那個", "抓", "找", "讀",
          "page", "profile", "post", "result", "that", "this", "one")
# negative correctness signals
_NEG = ("錯", "不對", "不是", "弄錯", "搞錯", "抓錯", "認錯", "找錯", "讀錯", "走錯",
        "跑錯", "不是我", "不是你", "別人", "他人", "wrong", "not mine", "not my",
        "incorrect", "mistake", "messed up", "that's not")
# positive correctness signals
_POS = ("對", "正確", "沒錯", "就是這", "就是我", "答對", "做對", "讚", "很好",
        "correct", "right", "exactly", "that's mine", "that's me", "yes that")
# things that flip the meaning of a bare 對/right (avoid false confirm)
_POS_GUARD_NEG = ("不對", "不正確", "對不起", "對不上", "不對啊")


def _has(text: str, words) -> bool:
    return any(w in text for w in words)


def classify(message: str) -> str:
    """reject / confirm / none. Conservative: only fires on clear correctness feedback."""
    t = (message or "").strip().lower()
    if not t or len(t) > 60:        # long messages are new instructions, not feedback
        return NONE
    neg = _has(t, _NEG)
    # a bare-ish negative about the result counts as reject (e.g. 「抓錯頁了」「那不是我的頁」)
    if neg and (_has(t, _ABOUT) or len(t) <= 12):
        return REJECT
    if not neg and not any(g in t for g in _POS_GUARD_NEG) and _has(t, _POS):
        # affirmation about correctness (e.g. 「對，就是這個」「正確」)
        if _has(t, _ABOUT) or len(t) <= 10:
            return CONFIRM
    return NONE
