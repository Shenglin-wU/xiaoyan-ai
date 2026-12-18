"""Router feature module: learning the owner's posting style (from their profile or a paste).

Extracted from `router.py` (god-file split, behavior-preserving; the code below was
moved byte for byte). `router.py` re-exports every name here, so existing callers,
the two style skills and the tests keep using `router._resolve_style_learning` etc.
`_run_style_learning_cancellable` deliberately stays in router.py: a test replaces
router._resolve_style_learning and calls that wrapper. This module never imports
`router.py` at import time; `_detect_social_platform_safe` is a late-bound shim.
"""

from __future__ import annotations

import re

from app.agent import cancellation, progress
from app.logging_setup import get_logger

logger = get_logger("app.agent.router")


def _detect_social_platform_safe(text: str) -> str:
    from app.agent import router

    return router._detect_social_platform_safe(text)


# --- read-only posting-style learning: route to the REAL tool chain --------------
# Routing heuristic only (the read-only-vs-publish *intent* is decided by the model
# in intent_judgment; this just recognises "learn the style of MY OWN posts" so the
# task is connected to browser_open_my_profile -> read posts -> learn_posting_style
# instead of being left to free-form chat where the model fabricated a draft).
_STYLE_LEARN_VERBS = ("學習", "學我", "學一下", "記錄", "分析", "歸納", "抓出", "了解一下",
                      "了解我", "看看我", "研究我", "摸清", "抓我")
_STYLE_OWN_WRITING = ("文章", "貼文", "發文", "風格", "文筆", "用語", "寫作", "怎麼寫",
                      "寫東西", "po文", "PO文", "我寫的", "平常")


# The owner's OWN writing, said as such. 「我」 anywhere (幫我 counts) plus 文章 sent
# 「幫我分析這篇文章的重點」 to open the owner's Facebook, and 「幫我記錄一下我平常每天
# 的開銷」 too (平常 was one of the writing words).
_OWN_WRITING_RE = re.compile(
    r"我(?:的|自己的?|平常的?)?(?:發的|寫的|po的|PO的)?(?:貼文|文章|發文|po文|PO文|文筆|用語|寫作)"
    r"|我(?:的|自己的?)(?:發文|寫作|寫文章)?風格|我寫的|我平常(?:怎麼)?(?:寫|發|po|PO)|我(?:都)?怎麼寫")


def _looks_like_style_learning_request(text: str) -> bool:
    t = text or ""
    if not t:
        return False
    has_verb = any(v in t for v in _STYLE_LEARN_VERBS)
    return has_verb and bool(_OWN_WRITING_RE.search(t))


# A FB style-learning attempt that failed (e.g. 'not logged in') is remembered per
# conversation, so a short follow-up like 「已經進去了 / 再試一次」 re-runs the SAME learning
# (forced isolated) instead of falling to the generic loop (which used existing_uia → vision →
# control_surface). Cleared on success.
_STYLE_RETRY: dict[str, str] = {}
_STYLE_RETRY_CUES = ("已經進去了", "進去了", "登入好了", "登入了", "我登入了", "登好了", "登入完",
                     "再試", "再讀", "再學", "現在可以", "可以了", "弄好了", "好了再", "ok了", "OK了")


def _looks_like_style_retry(text: str) -> bool:
    t = (text or "").strip()
    return 0 < len(t) <= 12 and any(c in t for c in _STYLE_RETRY_CUES)


def _has_pending_style_retry(conversation_id: str, message: str) -> bool:
    """A FB-learning attempt is pending retry AND this short message is a retry cue
    (已經進去了 / 再試) — so the outer skill gate should let it reach _resolve_style_learning."""
    return bool(_STYLE_RETRY.get(conversation_id or "")) and _looks_like_style_retry(message)


def _parse_requested_post_count(message: str, *, default: int = 8) -> int:
    """Extract a requested post count ('讀 10 篇' / 'last 10 posts') from the message.
    Generic number-near-a-post-unit; sensible default when none (never asks)."""
    import re

    t = message or ""
    m = re.search(r"(\d+)\s*(篇|則|個|篇貼文|則貼文|posts?)", t, re.IGNORECASE)
    if not m:
        m = re.search(r"(?:近|最近|過去|last|recent)\s*(\d+)", t, re.IGNORECASE)
    if m:
        return max(2, min(int(m.group(1)), 50))
    return default


def _apply_experience_feedback(message: str, conversation_id: str):
    """If the PREVIOUS turn finished a learning task and THIS message is human feedback
    about it ('你抓錯頁了' / '對，就是這個'), flip or reinforce that task's recorded
    experiences so 小言 avoids / repeats the approach next time. Returns an ack envelope,
    or None to continue normal handling. Safe-degraded (never breaks the main flow)."""
    try:
        from app.agent import experience_feedback, experience_memory, work_notes

        # A work note the last turn kept is dropped when the owner says it was wrong;
        # the turn itself goes on (what was wrong usually follows). Either way the
        # window closes with this message.
        if experience_feedback.classify(message) == experience_feedback.REJECT:
            work_notes.forget_last(conversation_id)
        work_notes.clear_pending(conversation_id)
        token = experience_memory.get_pending(conversation_id)
        if not token:
            return None
        verdict = experience_feedback.classify(message)
        if verdict == experience_feedback.REJECT:
            experience_memory.flip_task(token, positive=False)
            experience_memory.clear_pending(conversation_id)
            return {"status": progress.DONE, "steps": [], "confirmation": None,
                    "context_update": {}, "meta": {"reason": "experience_feedback",
                                                   "feedback": "reject"},
                    "friendly_message": "好，謝謝你告訴我——我剛才抓錯了。我已經把這次的做法記成"
                                        "失敗，下次遇到一樣的情況會避開、改用別的方式。"}
        if verdict == experience_feedback.CONFIRM:
            experience_memory.flip_task(token, positive=True)
            experience_memory.clear_pending(conversation_id)
            return {"status": progress.DONE, "steps": [], "confirmation": None,
                    "context_update": {}, "meta": {"reason": "experience_feedback",
                                                   "feedback": "confirm"},
                    "friendly_message": "太好了，謝謝你確認！我會記住這次的做法是對的。"}
        experience_memory.clear_pending(conversation_id)  # new turn -> feedback window closes
        return None
    except Exception as e:  # noqa: BLE001
        logger.warning("experience feedback skipped: %s", e)
        return None


import re as _re

# Numbered-list markers used to separate pasted posts (1. / 1、/ 1) / （1）/ 第一篇).
_POST_NUM_RE = _re.compile(
    r"(?m)^\s*(?:\d+\s*[\.\、\)）]|[（(]\s*\d+\s*[）)]|第[一二三四五六七八九十]+篇)\s*")
# "I'm pasting my posts, learn from THESE" cue (paste path, not crawl FB / not draft).
_PASTE_STYLE_CUE = ("風格", "貼文", "語氣", "文筆", "這些", "以下", "寫法", "po 文", "po文")


# 學 as the verb 「learn」, not a syllable of another word: 「幫我做一份自然課的教學簡報，風格要
# 可愛」 was answered 「我只看到 1 篇。請多貼幾篇你的代表貼文」 (live, 2026-11-15) - 教學 has the
# character and 風格 was the look of the deck.
_LEARN_VERB_RE = _re.compile(
    r"(?<![教數科文哲化醫同大中小留開放上入升美力光國就轉休退自博碩])學(?![校生期年院術者歷位費區科系分制員童徒])")
_MAKES_A_THING_RE = _re.compile(
    r"(?:做|製作|產生|生成|設計|畫|剪)(?:一份|一個|一張|一支|個|份|張|成|出)?[^，。\n]{0,16}"
    r"(?:簡報|PPT|ppt|投影片|海報|圖片|圖|影片|報告|文件|表格|試算表|網頁|名片|傳單|邀請卡)")


def _has_paste_style_cue(text: str) -> bool:
    t = text or ""
    if _MAKES_A_THING_RE.search(t[:120]):
        return False                     # the style of something to be made, not of the owner's writing
    return bool(_LEARN_VERB_RE.search(t)) and any(c in t for c in _PASTE_STYLE_CUE)


# Interface/chrome tokens that copying a web page drags in (FB/IG/news headers). A
# SHORT line made up ENTIRELY of these is navigation noise, not a pasted post — it
# must neither pollute the style analysis nor count toward the pasted body.
_UI_CHROME_TOKENS = (
    "首頁", "設定", "搜尋", "通知", "訊息", "動態", "動態消息", "廣告", "贊助", "更多",
    "登入", "註冊", "個人檔案", "編輯個人檔案", "朋友", "好友", "相片", "照片", "影片",
    "社團", "粉絲專頁", "直播", "限時動態", "留言", "分享", "讚", "追蹤", "小編", "選單",
    "marketplace", "messenger", "home", "menu", "settings", "search", "more", "feed")
_CHROME_SEP_RE = _re.compile(r"[\s·|/、，,．・\-]+")


def _is_ui_chrome_line(line: str) -> bool:
    """True for a short line that is ONLY UI-chrome tokens ('首頁 設定 搜尋')."""
    s = (line or "").strip()
    if not s or len(s) > 20:
        return False
    toks = [w for w in _CHROME_SEP_RE.split(s.lower()) if w]
    if len(toks) < 1:
        return False
    chrome = {t.lower() for t in _UI_CHROME_TOKENS}
    return all(t in chrome for t in toks)


def _is_instruction_line(line: str) -> bool:
    """True for a short line that is an INSTRUCTION to 小言 ('學習我的風格' /
    '幫我分析我的文筆'), not a pasted post. Used to strip the command whether the user
    put it at the START or the END of the paste, so it never pollutes the analysis."""
    s = (line or "").strip()
    if not s or len(s) > 25:
        return False
    if _looks_like_style_learning_request(s):
        return True
    return _has_paste_style_cue(s) and len(s) <= 16


def _segment_pasted_text(message: str) -> list[str]:
    """STRUCTURAL split ONLY — the raw segmentation of a pasted blob into chunks, with
    NO noise/command cleaning. Concern #1 (split). Kept separate from cleaning so the
    two never move together (see docs/skill_architecture_plan.md §六之一, coupling ②):

      1. strip a leading command line/clause ('學我這些貼文的風格：'),
      2. split by blank lines, numbered markers, or single newlines (in that order),
      3. strip a leading numbered marker ('1.') and drop sub-2-char fragments.

    Returns raw chunks; callers that want analysis-ready posts use
    `_split_pasted_posts` (which cleans the chunks)."""
    t = (message or "").strip()
    if not t:
        return []
    # drop a leading command up to a colon, or a short command first line
    head = t[:40]
    if any(v in head for v in _STYLE_LEARN_VERBS) or _has_paste_style_cue(head) or "幫我" in head:
        cut = False
        for sep in ("：", ":"):
            if sep in t[:60]:
                t, cut = t.split(sep, 1)[1].strip(), True
                break
        if not cut:
            parts = t.split("\n", 1)
            if len(parts) == 2 and len(parts[0]) <= 30 and (
                    any(v in parts[0] for v in _STYLE_LEARN_VERBS) or _has_paste_style_cue(parts[0])):
                t = parts[1].strip()
    # split: blank-line groups -> numbered markers -> single newlines
    chunks = [c.strip() for c in _re.split(r"\n\s*\n", t) if c.strip()]
    if len(chunks) <= 1:
        if _POST_NUM_RE.search(t):
            chunks = [c.strip() for c in _POST_NUM_RE.split(t) if c.strip()]
        elif "\n" in t:
            chunks = [c.strip() for c in t.split("\n") if c.strip()]
    posts = []
    for c in chunks:
        c = _POST_NUM_RE.sub("", c, count=1).strip()   # strip a leading "1." etc.
        if len(c) >= 2:
            posts.append(c)
    return posts


def _clean_pasted_posts(posts: list[str]) -> list[str]:
    """CLEANING ONLY — drop web-copy chrome lines anywhere and a command/instruction
    line at either BOUNDARY (the user may put '學習我的風格' before OR after the posts;
    never a mid-paste post). Concern #2 (clean). Pure: operates on already-segmented
    chunks, so changing a chrome token or the boundary rule here can NOT change the
    structural split above."""
    out = [p for p in posts if not _is_ui_chrome_line(p)]
    while out and _is_instruction_line(out[0]):
        out.pop(0)
    while out and _is_instruction_line(out[-1]):
        out.pop()
    return out


def _split_pasted_posts(message: str) -> list[str]:
    """The analysis-ready pasted posts: segment the blob, then clean it (chrome +
    boundary command removed). Composition of the two independent concerns above —
    this is what eligibility and the learn path use; raw structure is available via
    `_segment_pasted_text`."""
    return _clean_pasted_posts(_segment_pasted_text(message))


def _resolve_paste_style_learning(message: str, conversation_id: str):
    """Reliable non-visual style learning: the user pasted their own posts and asked to
    learn the style. Runs the SAME learn_posting_style / extract_style as the visual
    path (same output format) — no FB crawl, no vision (so no drift / mis-judge /
    filter-failure). Returns None when it's not a paste (let the crawl path handle)."""
    if not (_looks_like_style_learning_request(message) or _has_paste_style_cue(message)):
        return None
    posts = _split_pasted_posts(message)
    body = sum(len(p) for p in posts)
    if not posts or body < 20:
        return None   # no pasted content -> not this path (e.g. "去FB學我的風格")
    if len(posts) < 2:
        return {"status": progress.DONE, "steps": [], "confirmation": None,
                "context_update": {}, "meta": {"reason": "style_learning_from_paste_too_few"},
                "friendly_message": "我只看到 1 篇。請多貼幾篇你的代表貼文（建議 5~10 篇，至少 2 篇），"
                                    "我就能分析你的發文風格。"}
    from app.agent import executor, style_profile

    learned = executor.run_tool("learn_posting_style", {"posts": posts}, confirmed=True)
    if not learned.success:
        return {"status": progress.DONE, "steps": [], "confirmation": None,
                "context_update": {}, "meta": {"reason": "style_learning_from_paste_failed"},
                "friendly_message": (learned.error_message or
                                     "這些內容無法分析出風格，請再多貼幾篇你的代表貼文。")}
    profile = (learned.data or {}).get("profile") or style_profile.load_profile() or {}
    read_count = profile.get("sample_count") or len(posts)
    body_text = _format_style_analysis(profile, read_count)
    return {
        "status": progress.DONE,
        "friendly_message": body_text,
        "content_block": {"type": "style_analysis", "title": "你的發文風格分析",
                          "body": body_text, "editable": False},
        "steps": [], "confirmation": None, "context_update": {},
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "style_learning_from_paste", "tool_loop": False,
                 "read_post_count": read_count},
    }


def _resolve_style_learning(message: str, conversation_id: str, ts: dict):
    """Connect a read-only 'learn my posting style' task to the REAL tool chain:
    open the user's own profile -> read their visible posts -> learn the style ->
    show a STYLE ANALYSIS. Honest on any read failure: it states where it got stuck
    and produces NO draft and never asks the user to paste their posts."""
    cid = conversation_id or ""
    original = message
    if not _looks_like_style_learning_request(message):
        # 「已經進去了 / 再試一次」 right after a failed FB-learning → re-run the SAME request.
        pending = _STYLE_RETRY.get(cid)
        if pending and _looks_like_style_retry(message):
            original = pending
        else:
            return None
    from app.agent import executor, experience_memory, style_profile

    platform = _detect_social_platform_safe(original) or ""
    _STYLE_RETRY[cid] = original   # remember until it succeeds, so a retry phrase re-runs it
    token = experience_memory.start_task()   # remember this task's experiences for feedback
    from app.browser import runtime_router as _rr
    from app.tools import style as _style_tools
    from app.tools.results import ToolResult

    # Use the canonical normal-browser runtime for the whole task so the user's existing
    # Facebook login is preserved and the work stays visible. Read structure first
    # (UIA/CDP/optional extension); if the page does not expose enough structure, use the
    # existing scoped-window Vision reader on the SAME normal browser. scoped_capture
    # excludes 小言's control surface, and profile_guard discards other people's posts.
    opened = executor.run_tool("browser_open_my_profile", {"platform": platform}, confirmed=True)
    if not (opened.success and opened.verified):
        experience_memory.end_task(token)
        return _style_learning_failure("open", opened)

    # Pass the requested number through to target_count; default to 10 and never invent
    # samples. The read-only path does not like, comment, share, or publish.
    count = _parse_requested_post_count(original, default=10)
    read = _rr.execute("read_profile_posts", {"max_posts": count, "platform": platform},
                       timeout=140)
    if cancellation.is_cancelled(cid):
        experience_memory.end_task(token)
        return _style_learning_failure(
            "read",
            ToolResult(success=False, executed=True, verified=False,
                       error_type="cancelled",
                       summary="已停止讀取，沒有儲存新的風格資料。"),
        )
    learned = _style_tools._assemble_from_read(read)
    if not (learned.success and learned.verified) and \
            (getattr(learned, "error_type", "") or "") in (
                "unsupported_in_uia_mode", "needs_richer_page_access"):
        learned = executor.run_tool(
            "learn_style_from_screen",
            {"max_posts": count, "platform": platform},
            confirmed=True,
        )
    if cancellation.is_cancelled(cid):
        experience_memory.end_task(token)
        return _style_learning_failure(
            "read",
            ToolResult(success=False, executed=True, verified=False,
                       error_type="cancelled",
                       summary="已停止讀取，沒有儲存新的風格資料。"),
        )
    if learned.success and learned.verified:
        _STYLE_RETRY.pop(cid, None)   # succeeded → no pending retry
        profile = (learned.data or {}).get("profile") or style_profile.load_profile() or {}
        read_count = (learned.data or {}).get("read_post_count") or profile.get("sample_count")
        experience_memory.end_task(token)
        # Open the feedback window: if the user now says "你抓錯頁了", we can flip THIS
        # task's experiences (it may have 'succeeded' on the wrong page).
        experience_memory.set_pending(conversation_id, token)
        return {
            "status": progress.DONE,
            "friendly_message": _format_style_analysis(profile, read_count),
            "content_block": {"type": "style_analysis",
                              "title": "你的發文風格分析",
                              "body": _format_style_analysis(profile, read_count),
                              "editable": False},
            "steps": [], "confirmation": None,
            "context_update": {}, "metrics": {"llm_rounds": 0, "tool_calls": 2},
            "meta": {"reason": "style_learning", "tool_loop": False,
                     "read_post_count": read_count},
        }
    experience_memory.end_task(token)
    return _style_learning_failure("read", learned)


def _style_learning_failure(stage: str, res) -> dict:
    """Honest failure — names where it stuck, makes NO draft, and does NOT ask the
    user to paste their posts (no real data in => no output, never faked)."""
    error_type = (getattr(res, "error_type", "") or "")
    if error_type == "cancelled":
        msg = "已停止這次讀取，沒有繼續操作，也沒有儲存新的貼文風格資料。"
    elif stage == "open":
        msg = ("我已在你平常使用的瀏覽器嘗試進入本人個人頁，但沒能可靠確認到達"
               f"（卡在：{res.summary or res.error_type or '無法進入個人頁'}）。"
               "如果 Facebook 尚未登入或要求安全驗證，請你在該瀏覽器親自完成；"
               "我還沒讀到任何貼文，沒有亂讀或編造內容。")
    elif (getattr(res, "error_type", "") or "") == "target_is_control_surface":
        msg = ("我到了你的個人頁，但這次沒能直接讀到頁面內容。我沒有亂讀、沒有編造——"
               "稍後再試一次，或把 FB 視窗點到最前面我再讀。")
    elif (getattr(res, "error_type", "") or "") == "not_enough_own_posts":
        # Surface the rich diagnostic (讀到幾篇 vs 幾篇本人 / 可能沒登入) instead of the raw code.
        msg = (getattr(res, "error_message", "") or
               "我讀到的『你本人原創』貼文不足 2 篇，沒有硬湊，也沒有編造或產生草稿。")
    elif (getattr(res, "error_type", "") or "") == "not_own_profile":
        msg = ("目前畫面不是已驗證的本人個人頁，我已停止，沒有讀取或學習該頁面的貼文。"
               "請先確認 Facebook 是你要使用的帳號；下一次我會從目前登入者的本人入口重新進入。")
    else:
        why = res.summary or res.error_type or "讀不到貼文文字"
        msg = ("我已經到你的個人頁，但這次沒能讀到你的真實貼文"
               f"（卡在：{why}）。我沒有編造任何內容，也沒有產生草稿——"
               "等真的讀到你的貼文，我才會做風格分析。")
    return {
        "status": progress.CANCELLED if error_type == "cancelled" else progress.FAILED,
        "friendly_message": msg,
        "steps": [], "confirmation": None, "context_update": {},
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "style_learning_read_failed", "stage": stage,
                 "error_type": error_type, "tool_loop": False},
    }


def _format_style_analysis(profile: dict, read_count) -> str:
    if not profile or not profile.get("sample_count"):
        return "我讀到了你的頁面，但內容不足以分析出風格。"
    lines = [f"我讀了你自己 {read_count or profile.get('sample_count')} 篇貼文，整理出你的發文風格："]
    lines.append(f"・句子長度：平均約 {profile.get('avg_sentence_length')} 字")
    el = profile.get("emoji_level")
    emoji_desc = {"none": "幾乎不用 emoji", "low": "偶爾用 emoji", "high": "很常用 emoji"}.get(el, "")
    if profile.get("top_emoji"):
        emoji_desc += "（常用 " + "".join(profile["top_emoji"][:4]) + "）"
    if emoji_desc:
        lines.append("・emoji 習慣：" + emoji_desc)
    if profile.get("uses_hashtags"):
        tags = " ".join(profile.get("top_hashtags", [])[:5])
        lines.append("・hashtag 習慣：常帶 hashtag" + (f"（如 {tags}）" if tags else ""))
    else:
        lines.append("・hashtag 習慣：很少用 hashtag")
    lines.append("・段落結構：" + ("喜歡條列重點" if profile.get("uses_bullets") else
                                 f"平均約 {profile.get('avg_paragraphs')} 段"))
    if profile.get("tone_tags"):
        lines.append("・語氣：" + "、".join(profile["tone_tags"][:4]))
    if profile.get("frequent_words"):
        lines.append("・常用詞：" + "、".join(profile["frequent_words"][:6]))
    if profile.get("description"):
        lines.append("整體來說，" + profile["description"])
    lines.append("這份風格已記住，之後幫你寫貼文會照這個語氣來。")
    return "\n".join(lines)
