"""喚醒招呼快速路徑 — 使用者只喊名字(可帶「起床/在嗎/早安」),不含任何任務。

這種「只是叫醒你」的話不該跑完整 LLM 推理迴圈(慢、又浪費額度)——本地即答一句自然的
招呼,像真的助理秒回。含任何任務動詞就交給正常流程(不攔)。純函式、離線可測。
"""

from __future__ import annotations

from app.voice import wake_names

# 只喊名字時常伴隨的無任務詞(招呼/喚醒語),整句只有這些+名字才算純招呼
_GREET_ONLY = ("起床", "醒醒", "醒來", "在嗎", "在不在", "你好", "妳好", "哈囉", "hello", "hi",
               "嗨", "早安", "午安", "晚安", "早", "喂", "欸", "誒", "聽得到嗎", "聽得見嗎",
               "有空嗎", "忙嗎", "出來", "醒了嗎")
# 任務意味的字:出現就不是純招呼,交給正常流程
_TASK_HINT = ("幫", "查", "找", "打開", "開啟", "播放", "寫", "做", "算", "整理", "發", "傳",
              "翻譯", "設", "提醒", "排程", "下載", "去背", "生成", "畫", "唱", "作", "多少",
              "怎麼", "什麼", "為什麼", "天氣", "股票", "新聞", "?", "？")
_ACTION_HINT = _TASK_HINT + ("開", "關", "搜", "看", "讀", "刪", "改", "複製", "新增", "建立",
                             "停止", "取消", "截圖", "寄", "打", "輸入", "選", "點", "登入")
def _variants(names: list[str]) -> list[str]:
    source = [name for name in (names or []) if (name or "").strip()] or ["小言"]
    return wake_names.variants(source)


def _strip_name(text: str, names: list[str]) -> str:
    body = (text or "").strip()
    for nm in _variants(names):
        nm = (nm or "").strip()
        if nm and body.lower().startswith(nm.lower()):
            body = body[len(nm):]
        # 名字也可能在句中/句尾,一併移除一次
        if nm:
            body = body.replace(nm, "", 1)
    return body.strip("，、。！!?？~～ 　")


def is_wake_greeting(text: str, names: list[str]) -> bool:
    """整句 = 名字(+招呼詞),沒有任何任務內容 → True。"""
    t = (text or "").strip()
    if not t or len(t) > 16:
        return False
    if any(h in t for h in _TASK_HINT):
        return False
    body = _strip_name(t, names)
    if body == "":                    # 只喊名字
        return True
    # 去掉名字後剩下的必須全是招呼詞(逐一比對,允許疊字)
    rest = body
    for g in sorted(_GREET_ONLY, key=len, reverse=True):
        rest = rest.replace(g, "")
    rest = rest.strip("，、。！!?？~～ 　了嗎啊喔哦呀吧的")
    return rest == ""


def is_plain_greeting(text: str) -> bool:
    """Short greeting after voice stripped the wake name, e.g. `小言 早安` -> `早安`."""
    t = (text or "").strip("，、。！!?？~～ 　")
    if not t or len(t) > 8:
        return False
    if any(h in t for h in _TASK_HINT):
        return False
    rest = t
    for g in sorted(_GREET_ONLY, key=len, reverse=True):
        rest = rest.replace(g, "")
    rest = rest.strip("，、。！!?？~～ 　了嗎啊喔哦呀吧的")
    return rest == ""


def is_unclear_wake_fragment(text: str, names: list[str]) -> bool:
    """Name + a tiny non-action fragment is usually STT residue, not a task.

    Example: Whisper heard "Friday 集中"; this must not inherit the previous
    real-estate task and let the model invent work.
    """
    t = (text or "").strip()
    if not t or len(t) > 24:
        return False
    variants = _variants(names)
    if not any((nm or "").strip() and (nm or "").lower() in t.lower() for nm in variants):
        return False
    body = _strip_name(t, variants)
    if not body:
        raw = t
        for nm in variants:
            if nm:
                raw = raw.replace(nm, "", 1)
        if raw.strip():
            return True
        return False
    if any(h in body for h in _ACTION_HINT):
        return False
    compact = "".join(ch for ch in body if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    if not compact:
        return True
    if all(ord(ch) < 128 for ch in compact):
        return len(compact) <= 5
    return len(compact) <= 2


def unclear_reply() -> str:
    return "我有聽到你叫我，但後面的指令不清楚。請再說一次完整指令。"


def reply(user_title: str = "", name: str = "") -> str:
    """一句自然、簡短的招呼(輪替感靠模型平常對話;這裡是喚醒秒回,固定但親切)。"""
    who = (user_title or "").strip()
    prefix = (who + "，") if who else ""
    return f"{prefix}我在，有什麼要我做的？"
