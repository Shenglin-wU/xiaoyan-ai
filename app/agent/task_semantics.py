"""Shared semantic boundaries used by planning and tool exposure.

These predicates keep the single Agent path consistent. A task classified as
read-only or conversational must mean the same thing to mode selection,
strategy planning, and the execution-time tool gate.
"""

from __future__ import annotations

import re
from typing import Any


READ_ONLY_REASONING_INTENTS = frozenset({
    "decision_support",
    "financial_guidance",
})


def intent_of(understanding: dict[str, Any] | None) -> str:
    return str((understanding or {}).get("intent") or "").lower()


def is_read_only_reasoning(understanding: dict[str, Any] | None) -> bool:
    return intent_of(understanding) in READ_ONLY_REASONING_INTENTS


# Understanding intents that name real work. `target_resolver` falls through to
# the `pure_chat` stage whenever a turn is not a publish/web/local-app pattern, so
# that stage means 「no site or app to drive」 — NOT 「the user is just chatting」.
# Treating the fall-through as positive evidence stripped every tool from tasks
# like 「算完把結果做成一個 Excel 檔」, and the model, still told by the system
# prompt that it operates this computer, answered with a truncation notice.
# Deliberately excludes the keyword-guessed device intents (play_media / open_app /
# local_file_search): 「有聽到我說話嗎？」 is understood as play_media, so trusting
# those here would read a hearing check as real work. Their own tier-2 skills own
# those turns earlier anyway.
_TASK_INTENTS = frozenset({
    "research", "decision_support", "financial_guidance", "calculation",
    "save_result", "organize", "make_table", "read_document", "creative_generation",
    "image_generation", "style_learning", "social_draft", "publish_content",
    "fill_editor", "social_post", "news_list", "read_webpage", "bounded_multi_step",
    # Named by understanding's later rounds and never added here: 「把聊天紀錄清空」 was
    # delete_files and was still handed no tools, 「現在前景視窗是什麼？」 read_screen with
    # nothing to look with (2026-11-09). compose_document stays out: a letter is words.
    "delete_files", "edit_image", "edit_video", "safety_check", "schedule_task",
    "read_screen", "clipboard",
})


# The complexity classifier reports a reason for every turn. Only these mean it
# recognised no work: two conversational L0 answers and the L2 fall-through that
# means 「nothing matched」. Listing the non-work side rather than allow-listing the
# work side is deliberate — a new deterministic route added to the classifier
# should default to keeping its tools, not to silently losing them. An L1 reason
# such as `screenshot` counts as work: it is normally handled by a local owner,
# but when that owner declines the turn reaches the loop and still needs tools.
_NO_WORK_REASONS = frozenset({
    "semantic_response_required", "greeting", "hearing_check",
})


def _classifier_sees_work(text: str) -> bool:
    from app.agent import task_complexity

    if not text:
        return False
    return task_complexity.classify(text).reason not in _NO_WORK_REASONS


def names_a_service(text: str) -> bool:
    """The user asked to USE a named site (「幫我用 ChatGPT 問…」).

    ai_tool_router decides this positively and the loop prompt then tells the model
    to drive that site in the visible browser. The tool policy had already removed
    every browser tool, because intent fell through to chat_or_unknown and nothing
    else claimed the turn - so the instruction described work the model had no way
    to do, and it searched instead. Two subsystems disagreeing is not a reason to
    let the one that withdraws capability win in silence."""
    from app.agent import ai_tool_router

    if not text:
        return False
    return bool(ai_tool_router.named_service(text))


# Things a sentence carries only when it asks for something to be DONE. 「幫我把這支
# 影片轉成 GIF：C:\Users\...\clip.mp4」 fell through understanding (chat_or_unknown)
# and the classifier (semantic_response_required), so the policy gave it zero tools
# and the model could only tell the user to open a website themselves. A file path, a
# link, or 「把 X 轉成 Y」 is not conversation, whatever nothing else recognised.
_FILE_OR_LINK_RE = re.compile(r"(?:[A-Za-z]:[\\/]|https?://|www\.)", re.I)
_TRANSFORM_RE = re.compile(
    r"把[^。！？!?\n]{0,24}?(?:轉成|轉為|轉換成|轉檔|改成|改為|做成|變成|壓縮|剪|裁切|裁剪|"
    r"合併|加上?字幕|去背|翻譯成|上傳|下載|整理成|存成|匯出)")


def carries_work(text: str) -> bool:
    """A file path, a link, or 「把 X 轉成 Y」 in the user's own words."""
    raw = text or ""
    return bool(_FILE_OR_LINK_RE.search(raw) or _TRANSFORM_RE.search(raw))


def names_real_work(understanding: dict[str, Any] | None) -> bool:
    """True when this turn identified an actual task, not conversation.

    `intent` alone is not enough: understanding falls back to `chat_or_unknown`
    for anything it cannot name, so 「…做成一個 Excel 檔」 could arrive here looking
    like chat while the complexity classifier had positively called it a bounded
    deliverable. Either signal naming work is enough; only agreement that nothing
    was identified leaves a turn as conversation.
    """
    u = understanding or {}
    # `goal` holds the intent label when understanding could not name one, so the
    # user's own words are read from the raw text fields.
    text = str(u.get("original_text") or u.get("normalized_request") or "")
    return bool(
        intent_of(u) in _TASK_INTENTS
        or (u.get("requested_actions") or [])
        or u.get("content_task_level")
        or _classifier_sees_work(text)
        or names_a_service(text)
        or carries_work(text)
    )


_ASKS_ABOUT_ME = ("你好嗎", "你過得", "你今天", "妳好嗎", "你還好",
                  "你最近", "你在幹嘛", "你會不會累",
                  # Only ever said to a person, never about the world.
                  "過得如何", "過得好嗎", "過得怎麼樣")


def answer_changes_over_time(understanding: dict[str, Any] | None) -> bool:
    """Does this question's answer depend on what is true today?

    「最近有地震嗎」 was classified as pure conversation and handed ZERO tools, so
    the model answered from memory: 「最近沒有發生什麼顯著的有感地震嗎！大家都平安無事。」
    There had been five, including an M4.3 that afternoon, and taiwan_earthquake
    returns them in a second. The freshness classifier already knew - tier B,
    time+topic - and nothing asked it.
    """
    from app.agent import freshness

    text = str((understanding or {}).get("original_text") or "").strip()
    if not text:
        return False
    # 「你好，今天過得如何？」 scores tier B on 今天 + a topic, and asks about 小言
    # itself - there is nothing to look up. The exclusion names one subject (the
    # assistant), not an open-ended list of topics.
    if any(phrase in text for phrase in _ASKS_ABOUT_ME):
        return False
    return str(freshness.classify(text).get("tier") or "") in {"A", "B"}


def is_pure_conversation(understanding: dict[str, Any] | None) -> bool:
    """Is this turn conversation, and so given no tools?

    It used to be the other way round: whatever no rule recognised was treated as
    chat. In one sweep of ordinary requests 22 of 37 were handed zero tools that
    way - 電腦沒聲音, 附近有加油站嗎, 幫我做一份報價單, 印表機不能印 - and could only
    be answered from memory, or with instructions for the user to do it themselves.
    Only a positive sign of conversation withdraws the tools now. A missed chat
    phrase costs a chat turn some tools it will not use; a missed work phrase cost
    the whole task.
    """
    u = understanding or {}
    if names_real_work(u):
        return False
    # A question about the world as it is today is not conversation. Reading a
    # fall-through as 「this is chat」 is what produced a confident wrong answer
    # about this afternoon's earthquake.
    if answer_changes_over_time(u):
        return False
    text = str(u.get("original_text") or u.get("normalized_request") or "")
    # 「你覺得我明天要穿什麼」 starts like chat (你覺得), so it was given no tools and
    # answered 「我手邊沒有工具可以查天氣」. An opinion about what a particular day will
    # be like depends on that day; 「今天過得如何」 does not.
    if _NAMES_A_DAY_RE.search(text) and _DEPENDS_ON_THE_DAY_RE.search(text):
        return False
    # Writing a letter is words; writing one TO somewhere is not. 「幫我寫一封 email 給
    # boss@example.com」 was handed no tools, so the Gmail compose window could not be
    # opened and the reply only promised to.
    if _NAMES_A_DESTINATION_RE.search(text):
        return False
    return is_small_talk(text)


_NAMES_A_DESTINATION_RE = re.compile(
    r"[\w.+-]+@[\w-]+\.[\w.]+|寄給|寄出|寄到|寄去|用\s*gmail|gmail|行事曆|日曆|加到|存成|存到", re.I)
_NAMES_A_DAY_RE = re.compile(r"今天|今晚|明天|明早|明晚|後天|這週末|週末|下週|下禮拜|等一下|待會")
_DEPENDS_ON_THE_DAY_RE = re.compile(
    r"穿|帶傘|雨|天氣|冷|熱|溫度|出門|塞車|開門|營業|放假|上班|上課|颱風|空氣|紫外線|活動|行程")


_THANKS = ("謝謝", "感謝", "多謝", "辛苦了", "不客氣", "好的", "了解", "收到", "抱歉",
           "對不起", "沒事", "哈哈", "掰掰", "再見")
_CHAT_ASKS = ("笑話", "聊聊", "聊天", "陪我", "講個故事", "說個故事", "你覺得", "你喜歡",
              "你是誰", "你叫什麼")
_CHAT_THING_RE = re.compile(r"聊天(?:紀錄|記錄|室|內容|視窗|框|機器人|軟體|群組|訊息|畫面|介面)")
_COMPOSE_PREFIXES = ("寫一", "寫封", "寫篇", "寫首", "寫段", "寫個")
_POLITE_PREFIXES = ("請幫我", "幫我", "請")
_PUNCT = "。！？!?,，、~～ ."


def is_small_talk(text: str) -> bool:
    """Is this something only words can answer - no looking up, nothing to do?"""
    from app.agent import task_complexity

    raw = (text or "").strip()
    if not raw:
        return False
    if task_complexity.classify(raw).reason in ("greeting", "hearing_check"):
        return True
    # 聊天 is chatting only on its own: 「把聊天紀錄清空」, 「LINE 聊天室」 name a thing.
    chat_words = _CHAT_THING_RE.sub(" ", raw)
    if any(p in raw for p in _ASKS_ABOUT_ME) or any(p in chat_words for p in _CHAT_ASKS):
        return True
    bare = raw.strip(_PUNCT)
    if len(bare) <= 12 and bare.startswith(_THANKS):
        return True
    body = bare
    for prefix in _POLITE_PREFIXES:
        if body.startswith(prefix):
            body = body[len(prefix):]
            break
    # Writing words is conversation; writing code is work.
    if body.startswith(_COMPOSE_PREFIXES) and not task_complexity.asks_for_code(raw):
        return True
    # A short 「X 是什麼」 about an idea. One with a number in it - an error code, a
    # phone, a model - is something to look up.
    return (len(bare) <= 20 and (bare.endswith("是什麼") or bare.startswith("什麼是"))
            and not any(ch.isdigit() for ch in bare))
