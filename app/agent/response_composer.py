"""Response Composer (§12, §15) — turn the loop's task outcome into a natural,
human-assistant reply in Traditional Chinese, producing BOTH:

  display_text   — fuller text for the screen (may include detail/sources)
  speakable_text — 1–3 sentences, voice-friendly (no URLs/JSON/error codes)

Rules: speak like a professional, warm, reliable human assistant; never expose
locator / ref / Tool Result / Playwright / JSON to the user; on failure, say
what was done, where it got stuck, and what 小言 can do next — do NOT blame the
user or reflexively tell them to "rephrase". Persona affects phrasing only.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agent import progress
from app.agent.persona import Persona


from app.agent import site_catalog  # noqa: E402

_PLATFORM_NAME = site_catalog.PLATFORM_NAMES        # the one table of what a platform is called


def compose_final_user_message(task_context: dict, *, query: str = "") -> str:
    """Result-FIRST user reply for a locally-executed task (本輪 §一).

    The decision order is RESULT, never fallback_used: a successful task says ONLY
    the result; fallback_used / planner_error / provider_error stay in the trace
    ("查看執行過程"), never in the main reply. Only partial/failed/needs-confirmation
    mention a limitation.
    """
    tc = task_context or {}
    result = tc.get("result", "")
    intent = tc.get("intent", "")
    q = query or _query_from_goal(tc.get("user_goal", ""))
    plat = _PLATFORM_NAME.get(tc.get("platform", ""), tc.get("platform", "") or "")
    where = f"{plat}的編輯器" if plat else "編輯器"
    if result == "success":
        if intent == "play_media":
            return f"好了，{q or '音樂'}已經開始播放。"
        if intent in ("fill_composer", "form_fill"):
            # filled + verified, but NOT committed. Never says 「已送出/已發布」, never
            # 「你可以自己點」. The next step is a second confirmation.
            label = tc.get("commit_action_label") or "送出"
            return (f"內容已經放進{where}，文字也確認在裡面；還沒{label}，我先停在{label}前一秒，"
                    f"手沒有滑出去。你說{label}，我再按。")
        return "完成了，沒有留下半截尾巴。"
    if result == "needs_confirmation":
        return "這個動作需要你確認後我才會繼續。"
    if result == "partial":
        if intent == "play_media":
            return "影片頁面打開了，但我還沒確認它真的開始播放，所以先不冒充完成。要我換個方式再試。"
        if intent in ("fill_composer", "form_fill"):
            if tc.get("why_stopped") == "wrong_target_page":
                return "我看到前景頁面不是這次要操作的平台，就先煞車了；草稿還在，沒有貼錯地方。"
            if tc.get("why_stopped") == "facebook_messenger_overlay":
                return "我撞到的是 Facebook 私訊視窗，不是發文編輯器；草稿沒有被我塞進錯房間。"
            # not-found honest: never claim success, never tell the user to click.
            return (f"我在{where}找了一輪，還沒能確定哪個才是真正的輸入區；"
                    "所以我沒有亂填也沒有亂貼。草稿保留著，可以換路線再攻。")
        return "我先做到目前能驗證的進度，還沒把它算成完成。"
    if result == "blocked_by_risk":
        return "這件事風險較高，我先停下來等你確認，沒有自行執行。"
    # failed / unknown
    reason = _humanize_error(tc.get("why_stopped", ""))
    return reason or "這次沒能完成；我沒有假裝成功，也沒有把空氣包裝成成果。"


def _query_from_goal(goal: str) -> str:
    g = goal or ""
    for p in ("播放 ", "播放", "play "):
        if g.startswith(p):
            return g[len(p):].strip()
    return g.strip()

# Jargon that must never reach the user-facing text.
#
# It used to be removed by plain substring replacement, which cut words apart:
# 「Please refer to the reference guide. We prefer a full refund」 became 「Please er
# to the erence guide. We per a full und」, `config.json?ref=main` lost `json` and
# `ref`, and `reference_list.xlsx` became `erence_list.xlsx`. Jargon is now removed
# only as WHOLE tokens, never inside a URL or a file name, and the ordinary words
# among it (ref, JSON, revision...) only where they sit in Chinese text - the way a
# reply leaks internals - never inside an English sentence.
_JARGON = [
    "locator", "Locator", "ref", "Ref", "Playwright", "playwright", "JSON", "json",
    "tool_result", "ToolResult", "Tool Result", "snapshot", "revision",
    "nth-of-type", "css", "CSS", "DOM", "data-xiaoyan-ref", "stale_element_ref",
    "ambiguous_element", "browser_snapshot", "browser_click", "browser_type",
]
# Internal-only tokens: removed wherever they stand as a whole token.
_INTERNAL_TOKEN_RE = re.compile(
    r"\[?[ \t]*data-xiaoyan-ref(?:[ \t]*=[ \t]*[\"']?[\w-]*[\"']?)?[ \t]*\]?"
    r"|\[?[ \t]*(?<![A-Za-z0-9_\-])[Rr]ef[ \t]*[=:][ \t]*[\"']?[A-Za-z]{0,2}\d+[\"']?[ \t]*\]?"
    r"|(?<![A-Za-z0-9_\-])(?:stale_element_ref|ambiguous_element|tool_result|ToolResult|Tool Result"
    r"|nth-of-type(?:\(\d+\))?)(?![A-Za-z0-9_\-])")
# Ordinary words that are jargon only in context (see _in_english).
_CONTEXT_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])(?:locator|Locator|ref|Ref|Playwright|playwright|JSON|json|snapshot"
    r"|revision|CSS|css|DOM)(?![A-Za-z0-9_\-])")
# 「存成 JSON 檔」 names a format the user asked for; that is not an internal.
_FORMAT_NOUN_RE = re.compile(r"[ \t]*(?:檔|格式|文件|file|format)", re.I)
# URLs, Windows/Unix paths and file names (with an optional query) are never scrubbed.
_PROTECTED_RE = re.compile(
    r"https?://[^\s<>「」『』，。！？]+"
    r"|(?:[A-Za-z]:\\|\\\\)[^\s「」『』，。！？]+"
    r"|(?<![A-Za-z0-9_\-.])(?:[A-Za-z0-9_\-]+[/\\])*[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*"
    r"\.[A-Za-z][A-Za-z0-9]{0,5}(?:\?[^\s「」，。！？]*)?(?![A-Za-z0-9_])")
_PUA_BASE = 0xE000
_PUA_LIMIT = 0x1800
# Fallback only. The real list comes from the registry (see `_tool_name_re`), because
# a hardcoded prefix list drifts: this pattern covered browser/file/desktop/system and
# therefore let 「（web_search）」 and 「data_analyze」 reach the user verbatim.
_TOOL_NAME_RE = re.compile(r"\b(browser|file|desktop|system)_[a-z_]+\b")
_URL_RE = re.compile(r"https?://\S+")
_tool_res_cache: "tuple[re.Pattern[str], re.Pattern[str]] | None" = None


def _tool_res() -> "tuple[re.Pattern[str], re.Pattern[str]]":
    """(bare-name, bracketed-name) patterns built from the REGISTERED tool names.

    Derived from the registry so the scrub cannot fall behind it: the previous
    hardcoded prefix list covered browser/file/desktop/system only, which let
    「（web_search）」 and 「data_analyze」 reach the user verbatim.
    """
    global _tool_res_cache
    if _tool_res_cache is not None:
        return _tool_res_cache
    names: list[str] = []
    try:
        from app.tools import registry

        registry.ensure_loaded()
        # Identifiers only. A tool named with an ordinary word (weather) is handled
        # in tool context by _strip_tool_names_masked; matched bare, it turned
        # 「the weather is nice」 into 「the 這個動作 is nice」.
        names = [n for n in registry.all_tool_names() if "_" in n]
    except Exception:  # noqa: BLE001 — scrubbing must never break a reply
        names = []
    if names:
        body = "|".join(sorted((re.escape(n) for n in names), key=len, reverse=True))
    else:
        body = r"(?:browser|file|desktop|system)_[a-z_]+"
    # NOT `\b`: Python counts CJK as word characters, so `\b` never fires between
    # 使用 and web_search and 「使用web_search查詢」 leaked the name verbatim. The
    # boundary that matters here is ASCII identifier characters.
    bare = re.compile(rf"(?<![A-Za-z0-9_])(?:{body})(?![A-Za-z0-9_])")
    bracketed = re.compile(rf"\s*[（(]\s*(?:{body})\s*[)）]")
    _tool_res_cache = (bare, bracketed)
    return _tool_res_cache


def _tool_name_re() -> "re.Pattern[str]":
    return _tool_res()[0]


# Internal reason codes the model repeats back when a tool refuses — the safety
# layer hands it `protected_path_forbidden_in_code`, and it dutifully shows the
# identifier to the user. The refusal itself is worth saying; the code name is not.
#
# An explicit list, NOT a snake_case pattern: a general pattern ate the legitimate
# filename `my_report_final.txt`, which is a worse fault than the one it fixed.
_REASON_CODES = (
    "protected_path_forbidden_in_code", "system_path_forbidden_in_code",
    "protected_path_forbidden", "system_path_forbidden",
    "close_page_shortcut_forbidden", "permanent_delete_forbidden",
    "high_risk_requires_explicit_confirmation", "medium_risk_confirm_before_execute",
    "publish_requires_authorization", "publish_locally_authorized",
    "read_path_blocked", "outside_workspace", "blocked_by_safety",
)
_REASON_CODE_RE = re.compile(
    # `[ \t]*` not `\s*`: this runs inside _clean_preserving_newlines, and a
    # newline-crossing match joined 「第一段。\n\ncode\n\n第二段。」 into one line,
    # destroying the paragraph structure the caller exists to protect.
    # The identifier boundaries are what stop `outside_workspace_backup.txt` from
    # being trimmed to `_backup.txt` — switching to an explicit list of codes was
    # not by itself enough, because a code can also be a filename's prefix.
    r"[（(]?[ \t]*(?<![A-Za-z0-9_])(?:%s)(?![A-Za-z0-9_])[ \t]*[)）]?"
    % "|".join(re.escape(c) for c in _REASON_CODES)
)


def _drop_unmatched_openers(text: str) -> str:
    """Removing a code can consume its closing bracket and orphan the opener."""
    kept: list[str] = []
    pending = 0
    for ch in reversed(text or ""):
        if ch in ")）":
            pending += 1
        elif ch in "(（":
            if pending == 0:
                continue
            pending -= 1
        kept.append(ch)
    return "".join(reversed(kept))


def strip_reason_codes(text: str) -> str:
    """Drop internal reason identifiers, leaving readable punctuation behind."""
    cleaned = _REASON_CODE_RE.sub("", text or "")
    cleaned = re.sub(r"[（(]\s*[)）]", "", cleaned)          # emptied brackets
    cleaned = _drop_unmatched_openers(cleaned)
    # Inside a line only: a line's indentation says which list item sits under which
    # (response_formatter), and collapsing it made every nested list flat.
    return re.sub(r"(?<=\S)[ \t]{2,}", " ", cleaned).strip()


def _mask(text: str) -> "tuple[str, list[str]]":
    """Replace URLs / paths / file names with private-use placeholders."""
    t = text or ""
    if any(_PUA_BASE <= ord(ch) < _PUA_BASE + _PUA_LIMIT for ch in t):
        return t, []          # cannot mask safely; scrub as is (whole tokens only)
    spans: list[str] = []

    def _hold(match: "re.Match[str]") -> str:
        if len(spans) >= _PUA_LIMIT:
            return match.group(0)
        spans.append(match.group(0))
        return chr(_PUA_BASE + len(spans) - 1)

    return _PROTECTED_RE.sub(_hold, t), spans


def _unmask(text: str, spans: "list[str]") -> str:
    if not spans:
        return text
    return re.sub("[%s-%s]" % (chr(_PUA_BASE), chr(_PUA_BASE + len(spans) - 1)),
                  lambda m: spans[ord(m.group(0)) - _PUA_BASE], text)


def _neighbour(text: str, index: int, step: int) -> str:
    """The nearest non-space character from `index` in direction `step`, or ""."""
    while 0 <= index < len(text):
        if not text[index].isspace():
            return text[index]
        index += step
    return ""


def _in_english(text: str, start: int, end: int) -> bool:
    """A token whose neighbour is an ASCII letter is part of an English phrase."""
    before, after = _neighbour(text, start - 1, -1), _neighbour(text, end, 1)
    return any(ch.isascii() and ch.isalpha() for ch in (before, after))


def _strip_jargon_masked(text: str) -> str:
    t = _INTERNAL_TOKEN_RE.sub("", text)

    def _word(match: "re.Match[str]") -> str:
        if _in_english(t, match.start(), match.end()):
            return match.group(0)
        if match.group(0).lower() in ("json", "css") and _FORMAT_NOUN_RE.match(t, match.end()):
            return match.group(0)
        return ""

    return _CONTEXT_WORD_RE.sub(_word, t)


_SINGLE_WORD_TOOL_CONTEXT = "(用|使用|呼叫|調用|透過|改用)([ \t]*)"


def _strip_tool_names_masked(text: str) -> str:
    bare, bracketed = _tool_res()
    t = bare.sub("這個動作", bracketed.sub("", text))
    # A tool whose name is an ordinary word (weather) is an internal name only when
    # the sentence is using it as a tool; 「the weather is nice」 is English.
    for name in _single_word_tool_names():
        t = re.sub(_SINGLE_WORD_TOOL_CONTEXT + re.escape(name) + r"(?![A-Za-z0-9_])",
                   r"\1\2這個動作", t)
        t = re.sub(r"(?<![A-Za-z0-9_\-])" + re.escape(name) + r"[ \t]*(?=工具)", "", t)
    return t


_single_word_cache: "list[str] | None" = None


def _single_word_tool_names() -> "list[str]":
    global _single_word_cache
    if _single_word_cache is None:
        try:
            from app.tools import registry

            registry.ensure_loaded()
            _single_word_cache = [n for n in registry.all_tool_names() if "_" not in n]
        except Exception:  # noqa: BLE001 — scrubbing must never break a reply
            _single_word_cache = []
    return _single_word_cache


def strip_tool_names(text: str) -> str:
    """Remove tool names from user-facing text.

    A name in brackets is a technical aside — 「網路搜尋（web_search）」 — so the whole
    bracket goes; substituting left the reader with 「（這個動作）」. A name used as the
    sentence's own noun still needs a plain-language stand-in. Names inside a URL or
    a file name (`file_list.txt`) are part of that address and stay.
    """
    masked, spans = _mask(text or "")
    return _unmask(_strip_tool_names_masked(masked), spans)


def strip_jargon(text: str) -> str:
    """Remove internal jargon as whole tokens (see _JARGON), keeping newlines."""
    masked, spans = _mask(text or "")
    return _unmask(_strip_jargon_masked(masked), spans)


def sanitize(text: str) -> str:
    """Strip technical jargon and tool names from user-facing text."""
    masked, spans = _mask(text or "")
    t = _strip_jargon_masked(_strip_tool_names_masked(masked))
    t = re.sub(r"\s{2,}", " ", t).strip()
    return _unmask(t, spans)


def _strip_for_speech(text: str) -> str:
    """Voice-friendly: drop URLs and collapse to the essential sentences."""
    t = _URL_RE.sub("（連結在畫面上）", text or "")
    t = sanitize(t)
    return t


def _first_sentences(text: str, n: int) -> str:
    parts = re.split(r"(?<=[。！？!?])", text or "")
    parts = [p.strip() for p in parts if p.strip()]
    return "".join(parts[:max(1, n)]) if parts else (text or "")


def compose(envelope: dict[str, Any], *, persona: Optional[Persona] = None,
            understanding: Optional[dict] = None,
            tone_metadata: Optional[dict] = None) -> dict[str, Any]:
    """Build {display_text, speakable_text, content_blocks, tone_metadata, ...}.

    The model's own `friendly_message` IS the persona's voice and is used as-is
    (only jargon is stripped) — it is NOT rewritten from templates (人格 §九).
    Fixed text is used ONLY as a last resort when the model produced nothing, or
    for the short status chip / honest deterministic loop-stop messages.
    """
    persona = persona or Persona()
    understanding = understanding or {}
    status = envelope.get("status", "")
    friendly = sanitize(envelope.get("friendly_message", "") or "")

    emotion = "friendly"
    if status in (progress.FAILED, "local_capability_error", progress.PARTIAL):
        emotion = "neutral"
    elif status == progress.WAITING_CONFIRMATION:
        emotion = "neutral"

    # Use the model's reply verbatim (sanitized). Fall back to a MINIMAL honest
    # line only when there is genuinely no model/loop text to show.
    display = friendly or _minimal_fallback(status, envelope, understanding)

    if tone_metadata is None:
        from app.agent import tone_planner

        tone_metadata = tone_planner.plan(
            understanding, user_text=understanding.get("original_text", ""), status=status)

    from app.agent import response_formatter as rf
    from app.agent import voice_response_planner as vrp

    status_line = _publish_status_line(envelope, understanding)
    # The draft route already opens with 「草稿已經整理好了…尚未發布」; adding the same
    # status at the end said it twice (judge: 「開頭結尾重複說明…顯得累贅」).
    if status_line and "尚未發布" in str(envelope.get("friendly_message") or ""):
        status_line = None
    article = envelope.get("content_block") or _article_from_understanding(envelope, understanding)
    is_content = bool((understanding or {}).get("content_task_level"))
    # Format the RAW model reply (newlines intact) so an article's structure
    # survives; display already equals the model text for every branch now.
    to_format = envelope.get("friendly_message", "") or display
    fmt = rf.format_reply(to_format, article=article, status=status_line,
                          actions=envelope.get("actions"), persona=persona,
                          sources=envelope.get("sources"), news=envelope.get("news"),
                          promote_article=is_content and article is None)

    # speakable_text is DERIVED from the same display reply (same persona), not a
    # separate template set (§七). Confirmation keeps a short spoken ask.
    spoken_src = vrp.spoken_source(fmt["display_text"] or display, fmt["content_blocks"])
    max_s = persona.max_sentences if status == progress.DONE else 3
    # A finished short reply is said whole (the orb reads this); long ones are cut.
    speakable = vrp.to_speakable(spoken_src, max_sentences=max_s,
                                 whole_if_short=status == progress.DONE)
    if status == progress.WAITING_CONFIRMATION and not speakable:
        speakable = vrp.to_speakable(display, max_sentences=2)

    # 朗讀模式 (read-aloud): STRUCTURED — paragraphs read in full, list items read by title
    # (never skipped), link/source blocks skipped; then the 「超長才問」 length gate runs on
    # the structured result (so collapsed lists don't trigger the question needlessly).
    from app.agent import read_aloud as _read_aloud

    read_aloud_plan = _read_aloud.plan_blocks(vrp.without_code(fmt["content_blocks"]), short_text=speakable)

    return {
        "text": fmt["display_text"],
        "display_text": fmt["display_text"],
        "content_blocks": fmt["content_blocks"],
        "speakable_text": speakable or fmt["speakable_text"],
        "read_aloud": read_aloud_plan,   # 朗讀模式: default full, ask only when long
        "actions": fmt["actions"],
        "status_message": fmt["status_message"],
        "language": persona.language,
        "emotion": emotion,
        "tone_metadata": tone_metadata,   # for test/analysis only — not shown to the user
        "interruptible": True,
        "display": True,
        "speak": False,  # voice output is staged; the channel decides if it speaks
    }


def _minimal_fallback(status: str, envelope: dict, understanding: dict) -> str:
    """An ultra-short honest line used ONLY when the model produced no text. These
    are 極短 UI 狀態 / 技術通知 (allowed by §九), not persona replies."""
    if status == progress.WAITING_CONFIRMATION:
        return "這一步要你點頭，我才會繼續動手。"
    if status == progress.CANCELLED:
        return "收到，已停下。"
    if status in (progress.PARTIAL, progress.FAILED, "local_capability_error"):
        steps = envelope.get("steps", []) or []
        last_fail = next((s for s in reversed(steps) if not s.get("success")), None)
        reason = _humanize_error(last_fail.get("error_type", "")) if last_fail else ""
        return reason or "目前還沒完成，我先停在能確認的位置。"
    return "完成了。"


def _publish_status_line(envelope: dict, understanding: dict) -> Optional[str]:
    """A short publish/task status line when the task is a content/publish task."""
    level = (understanding or {}).get("content_task_level")
    status = envelope.get("status", "")
    if level in ("publish_content", "schedule_content"):
        if status == progress.DONE:
            return None  # success is narrated in the body
        if status == progress.CANCELLED:
            return "已停下來，沒有發布；你的文章我保留著。"
        if status == progress.WAITING_CONFIRMATION:
            # The question itself says nothing has been posted yet; 「尚未確認發布成功」
            # under 「按下發佈…要繼續嗎？」 read as if something had failed.
            return None
        # Honest, present-tense: the loop has STOPPED, so never use a future-tense
        # "我會繼續處理" that pretends the backend is still publishing (§13).
        return "尚未確認發布成功，沒有假裝完成；你的文章我完整保留著。"
    if level == "fill_editor":
        return "內容已準備好，依你的要求先不發布。"
    # Draft-for-review (§十七-§十九): the draft is SHOWN below; never say
    # 「文章已經填好了」, never imply it was filled into / posted on a platform.
    if level in ("preview_before_publish", "draft_content"):
        return "草稿已經整理好了，內容就在下方，尚未發布；你看過後再告訴我要不要發。"
    return None


def _article_from_understanding(envelope: dict, understanding: dict) -> Optional[dict]:
    """Best-effort: the loop does not yet emit a structured article block, so we
    leave article extraction to the formatter's markdown parsing. A future loop
    can attach envelope['content_block'] directly. Returns None for now."""
    return None


# A small map of error_type -> a plain, human phrase, used ONLY as the
# empty-model fallback (技術通知). It is NOT the primary reply path — when the
# model produced text, that text is used as-is.
_ERROR_HUMAN = {
    "wrong_interaction_type": "發現那個欄位不是文字輸入框，需要改用選單方式",
    "ambiguous_element": "頁面上有多個相似的選項，我需要再確認要哪一個",
    "stale_element_ref": "頁面內容更新了，我需要重新看一次再操作",
    "element_not_found": "找不到要操作的位置",
    "navigation_failed": "那個網址打不開，我已經排除這個來源",
    "invalid_source_url": "那個來源網址沒通過驗證，我沒有開啟它",
    "source_unusable": "這個來源無法使用，我已經排除，不會拿它的資料計算",
    "source_unreachable": "那個來源連不上或不存在，我沒有打開它",
    "normal_browser_takeover_unavailable": "我沒辦法接管你正在使用的瀏覽器，所以先停下來，沒有改用測試瀏覽器",
    "browser_not_installed": "瀏覽器元件還沒準備好",
    "media_not_playing": "點了之後媒體還沒開始播放",
    "no_media_element": "這個頁面上找不到可播放的內容",
    "blocked_by_safety": "這個動作基於安全考量被擋下",
    "outside_workspace": "這個位置不在你允許我操作的資料夾範圍內",
    "system_path_forbidden": "那是系統資料夾，我不能在那裡動作",
}


def _humanize_error(error_type: str) -> str:
    return _ERROR_HUMAN.get(error_type, "")
