"""Hand a question to another chat AI in the owner's browser and bring its answer back.

Owner (2026-10-18): 小言 should be able to give instructions to other AIs. The owner
is signed in to ChatGPT / Gemini / Claude… in their everyday Chrome; this opens a new
chat there, puts the question in, sends it, waits until the answer stops growing and
reads it back - through the one browser runtime (open_url_new_tab / type / press_key /
read_page), no per-site selectors. Which address opens a chat (and whether it can
carry the question) is data in site_catalog.AI_CHATS; any other chat page can be
named by its address.

What comes back is that AI's words, reported as such - never as a verified fact.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import quote

from app.agent import site_catalog

logger = logging.getLogger(__name__)

_POLL_S = 2.5
# The answer has stopped when it has not grown for this many reads in a row
# (measured on ChatGPT: the text flickers by a label while it streams, and a
# reasoning model can pause a few seconds before writing).
_QUIET_READS = 4
_LOGIN_RE = re.compile(r"登入|註冊|Log in|Sign in|Sign up|建立帳戶|Create account", re.I)
_END_PUNCT = tuple("。！？：；.!?:;）)」』")
# The line every chat page puts under an answer (「ChatGPT 可能會出錯。請查證重要資訊。」,
# 「Gemini may display inaccurate info」): the page's, not the answer's.
_DISCLAIMER_RE = re.compile(r"可能會出錯|可能出錯|請查證|資訊不一定正確|may (?:make mistakes|display inaccurate)"
                            r"|can make mistakes|check important info|AI-generated", re.I)
# A box that is not for a question: signing in, never typed into.
_NOT_A_QUESTION_BOX = re.compile(r"mail|郵件|信箱|password|密碼|帳號|account|user ?name|phone|電話|驗證碼|code",
                                 re.I)
_TITLE_LOGIN_RE = re.compile(r"sign ?in|log ?in|登入|登錄|sign up|註冊", re.I)
# The site wants to be sure it is a person (owner's ChatGPT, 2026-11-07: after four new
# chats in ten minutes it asked 「驗證你的身分 我們已將代碼傳送至以6236結尾的號碼」, and
# that page came back as the ANSWER). Stop at once, say it, never retry.
_CHECKS_A_PERSON_RE = re.compile(
    r"驗證你的身分|驗證您的身分|已將代碼傳送|代碼已傳送|傳送至以?.{0,6}結尾|驗證碼已(?:傳送|寄出|發送)|"
    r"我不是機器人|確認你是真人|確認您是真人|"
    r"verify (?:it'?s you|your identity|you are human)|we sent a code|"
    r"are you a robot|i'?m not a robot|checking your browser", re.I)
# Words a verification page uses - and so does a chat's title in the sidebar (「CAPTCHA 是
# 什麼」) or an answer about an API (「rate limit」). They count only on a page that says
# little else: a page asking to prove you are a person has a few lines, a chat has many.
# Read anywhere, one of them rested the site for six hours (review, 2026-11-11).
_MAY_CHECK_A_PERSON_RE = re.compile(
    r"驗證身分|輸入驗證碼|重新傳送|人機驗證|異常活動|可疑活動|enter the code|unusual activity|"
    r"suspicious activity|captcha|just a moment|too many requests|rate limit", re.I)
_A_PAGE_OF_LITTLE_ELSE = 400
# Chrome / Edge's own address bar, as accessibility names it.
_ADDRESS_BAR_RE = re.compile(r"網址|搜尋列|位址列|address and search|address bar|search or type", re.I)
_LIST_START = re.compile(r"^\s*(?:[-*•・‧]|\d+[.、)）]|[一二三四五六七八九十]+[、.])")


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def _join_runs(lines: list[str]) -> str:
    """The page reads bold / linked words as their own lines (「台灣最高的山是 / 玉山主峰 /
    ，海拔」); put a sentence back together, keep list items and paragraphs apart."""
    out: list[str] = []
    for ln in lines:
        if out and not out[-1].endswith(_END_PUNCT) and not _LIST_START.match(ln) \
                and len(out[-1]) < 400:
            glue = "" if (re.search(r"[　-鿿，。、]$", out[-1])
                          or re.match(r"^[　-鿿，。、]", ln)) else " "
            out[-1] = out[-1] + glue + ln
        else:
            out.append(ln)
    return "\n".join(out)


def extract_answer(text: str, question: str, chrome: set[str], name: str = "") -> str:
    """The part of the page after the question, without the page's own furniture.

    `chrome` is every line the page showed before the question was sent (menus,
    「ChatGPT 可能會出錯」, the box's placeholder): those are not the answer."""
    lines = _lines(text)
    key = _norm(question)[:12]
    start = 0
    if key:
        # The first time the question shows is the owner's own bubble; an answer that
        # quotes it later must not cut itself short.
        for i, ln in enumerate(lines):
            if key in _norm(ln):
                start = i + 1
                break
    # Punctuation standing alone is part of the answer even when the page showed the same
    # mark before: Gemini's 「玉山主峰」「，」「海拔…」「。」 lost every mark (live, 2026-11-07).
    # A line holding the question's opening words is the owner's bubble or a label that
    # repeats it (Claude: 「Show message actions for You said: 幫我寫…」, and the bubble in
    # two lines once the instructions were added) - never the answer (live, 2026-11-09).
    kept = [ln for ln in lines[start:] if (ln not in chrome or not _norm(_KEY_RE.sub("", ln)))
            and _norm(ln) != _norm(question) and not _DISCLAIMER_RE.search(ln)
            and not (key and key in _norm(ln)) and not _PAGE_LABEL_RE.search(ln)
            # a long line found whole inside the question is a piece of the bubble (an answer
            # may echo a few of the question's words: 「台灣最高的山是…」)
            and not (len(_norm(ln)) >= 12 and _norm(ln) in _norm(question))]
    if name:
        # The page's own labels around an answer: 「Gemini 說了」 before it, the box's
        # 「問問 Gemini」 after it.
        label = re.compile(rf"^(?:{re.escape(name)}\s*(?:說了|說：|說:|said:?)\s*|(?:問問|詢問|Ask|Message)\s*{re.escape(name)}\s*$)", re.I)
        if kept and label.match(kept[0]):
            kept[0] = label.sub("", kept[0]).strip()
            if not kept[0]:
                kept.pop(0)
        if kept and label.match(kept[-1]) and not label.sub("", kept[-1]).strip():
            kept.pop()
    # A label right before the answer (「ChatGPT 說：」) carries nothing.
    while kept and len(kept[0]) <= 14 and kept[0].endswith(("：", ":")):
        kept.pop(0)
    # The box's hint as it reads AFTER sending (Gemini: 「輸入 @ 即可連結應用程式、使用技能
    # 和更多功能」) was not on the page before, so it trailed the answer (live, 2026-11-07).
    while kept and _BOX_HINT_RE.search(kept[-1]) and not kept[-1].endswith(_END_PUNCT):
        kept.pop()
    return _without_repeats(_join_runs(kept)).strip()


_BOX_HINT_RE = re.compile(r"^(?:輸入|詢問|問問|提問|傳送訊息|Ask|Message|Type|Reply|Write a message|"
                          r"How can I help)\b|輸入\s*@|即可連結|按\s*Enter|Shift\s*\+\s*Enter", re.I)
# The page's own labels inside a conversation (Claude in English: 「Message 2 of 2」,
# 「2 minutes ago」, the 「You said:」 button over the owner's bubble).
_PAGE_LABEL_RE = re.compile(r"^(?:Show message actions|You said|你說|您說)\b|^Message \d+ of \d+$|"
                            r"^\d+\s*(?:seconds?|minutes?|hours?|days?)\s+ago$|^\d+\s*(?:秒|分鐘|小時|天)前$|"
                            r"^(?:Edited|已編輯)$", re.I)
_KEY_RE = re.compile(r"[\s，。、；：！？,.;:!?「」『』（）()\-—…]+")


def _without_repeats(text: str) -> str:
    """Each paragraph once. ChatGPT's page holds the answer twice (what is shown, and the
    copy kept for screen readers): 「…海拔 3,952 公尺。 台灣最高的山是…海拔3,952 公尺」
    came back (live, 2026-11-07). A paragraph whose words are already in an earlier one
    is dropped; punctuation and spacing do not make it new."""
    out: list[str] = []
    seen: list[str] = []
    for para in text.split("\n"):
        key = _KEY_RE.sub("", para)
        if key and any(key in k for k in seen):
            continue
        # A sentence glued to its own repeat by the join: keep the first half.
        half = len(key) // 2
        if len(key) >= 16 and len(key) % 2 == 0 and key[:half] == key[half:]:
            para = _first_copy(para)
            key = _KEY_RE.sub("", para)
        seen.append(key)
        out.append(para)
    return "\n".join(out)


def _first_copy(para: str) -> str:
    """The first of two copies of the same words in one paragraph."""
    target = len(_KEY_RE.sub("", para)) // 2
    count = 0
    for i, ch in enumerate(para):
        if not _KEY_RE.fullmatch(ch):
            count += 1
        if count == target:
            end = i + 1
            while end < len(para) and _KEY_RE.fullmatch(para[end]):
                end += 1
            return para[:end].strip()
    return para


# Questions to one AI site: a fixed rate limit - spaced and few (owner: 「主要是不要讓使用者被封鎖任何帳號」).
MIN_GAP_S = 90.0
HOURLY_LIMIT = 8
_ASKED: dict[str, list[float]] = {}


def _too_soon(name: str, *, clock=None) -> str:
    import time as _t

    now = (clock or _t.time)()
    key = (name or "").lower()
    times = [t for t in _ASKED.get(key, []) if now - t < 3600]
    if len(times) >= HOURLY_LIMIT:
        wait = int((3600 - (now - times[0])) / 60) + 1
        return (f"這一個小時已經問 {name} {len(times)} 次了，再問下去網站可能會懷疑是自動程式、要你驗證身分。"
                f"大約 {wait} 分鐘後再問，或改問別的 AI。")
    if times and now - times[-1] < MIN_GAP_S:
        wait = int(MIN_GAP_S - (now - times[-1])) + 1
        return f"剛剛才問過 {name}，連續問太快網站會起疑。大約 {wait} 秒後我再幫你問，或改問別的 AI。"
    times.append(now)
    _ASKED[key] = times
    return ""


def seconds_until_free(name: str, *, clock=None) -> float:
    """How long until this AI may be asked again (0 = now; a whole hour's limit reads long)."""
    import time as _t

    now = (clock or _t.time)()
    times = [t for t in _ASKED.get((name or "").lower(), []) if now - t < 3600]
    if len(times) >= HOURLY_LIMIT:
        return max(1.0, 3600 - (now - times[0]))
    if times and now - times[-1] < MIN_GAP_S:
        return MIN_GAP_S - (now - times[-1])
    return 0.0


# The page's own copy button for an answer: its name is the word alone or with what it
# copies. A code block's 「複製程式碼」 copies one block; the answer's button comes after
# every block of the answer, so the LAST such button on the page is the newest answer's.
_COPY_NAME_RE = re.compile(r"(?:複製|拷貝|copy)(?:\s*(?:回應|回答|訊息|內容|文字|response|message|reply|text))?", re.I)


def _letters(s: str) -> str:
    return re.sub(r"[\W_]+", "", s or "").lower()


def same_answer(copied: str, answer: str) -> bool:
    """What the copy button gave is the answer read off the page: most of the answer's
    letters, in runs of three, are in it (the page read loses a code block's spacing and
    may carry a label the copy does not)."""
    c, a = _letters(copied), _letters(answer)
    if len(c) < 2 or len(a) < 2:
        return False
    a = a[:600]
    runs = {a[i:i + 3] for i in range(max(1, len(a) - 2))}
    return sum(1 for r in runs if r in c) >= 0.6 * len(runs)


def is_the_question(copied: str, question: str) -> bool:
    """What was copied is the owner's own bubble. A follow-up carries the code written
    before (「你先前寫的回答：…」), so the question LOOKS like the new answer, and until
    the answer's own button appears the last copy button is the question's: the old
    program came back as the new one (review, 2026-11-11)."""
    c, q = _letters(copied), _letters(question)
    return len(q) >= 12 and q[:160] in c


COPY_WAIT_S = 20.0


def copy_by_page_button(answer: str, *, wait_s: float = COPY_WAIT_S, question: str = "") -> str:
    """The answer as the chat page itself copies it: markdown, a program's indentation kept.
    Reading the page loses a code block's spaces (every line is read trimmed) and even
    repeated words, which breaks Python. The page's own copy button is pressed by UIA; the
    owner's clipboard is saved first and put back, format by format. '' when there is no
    such button or what came back is not this answer (the read answer stays).

    The answer's own button appears only once the answer is finished, and until then the
    last copy button can be the owner's bubble's (ChatGPT's 「複製訊息」): it is looked for
    again for a while, and a copy that is not this answer is not taken (live on the owner's
    Claude, 2026-11-09: the read text had stopped growing while Claude was still writing)."""
    from app.browser import runtime_router, web_create
    from app.system import clipboard

    saved = clipboard.snapshot()
    if saved is None:
        logger.info("answer copy: the owner's clipboard could not be saved; read answer kept")
        return ""
    got, tries, why = "", 0, "no_copy_button"
    deadline = time.monotonic() + max(0.0, wait_s)
    try:
        while True:
            buttons = [b for b in web_create._live(50000, "button", offscreen_ok=True)
                       if _COPY_NAME_RE.fullmatch(b["name"].strip())]
            if buttons:
                tries += 1
                clipboard.clear()
                # A page writes the clipboard only while it has the keyboard focus.
                runtime_router.execute("bring_to_front", {}, timeout=10)
                if web_create._press(None, buttons[-1], None):
                    got = ""
                    for _ in range(12):
                        time.sleep(0.25)
                        got = clipboard.read_text().text or ""
                        if got.strip():
                            break
                    if is_the_question(got, question):
                        why = "the_question_itself"
                    elif same_answer(got, answer):
                        logger.info("answer copy: taken by %r (%d chars, try %d)",
                                    buttons[-1]["name"], len(got), tries)
                        return got.replace("\r\n", "\n").strip()
                    else:
                        why = "not_this_answer" if got.strip() else "nothing_copied"
                else:
                    why = "press_failed"
            if time.monotonic() >= deadline:
                break
            time.sleep(1.5)
    except Exception as exc:  # noqa: BLE001 - the read answer stays
        why = f"error:{type(exc).__name__}"
    finally:
        clipboard.put_back(saved, what="answer copy")
    logger.info("answer copy: not taken (%s, %d tries); read answer kept", why, tries)
    return ""


# The page is still writing while it offers to stop (Claude 「Stop response」, ChatGPT
# 「停止串流」): reading the page alone cannot tell, since a program's repeated words do
# not make the read text grow.
_STOP_RE = re.compile(r"^\s*(?:stop|停止)(?:\s+\S+){0,2}\s*$|^\s*停止\S{0,6}\s*$", re.I)


def page_still_writing() -> bool:
    try:
        from app.browser import web_create

        return any(_STOP_RE.match(b["name"]) for b in web_create._live(50000, "button", offscreen_ok=True))
    except Exception:  # noqa: BLE001 - not knowing is not writing
        return False


def resolve(ai: str, url: str = "") -> tuple[str, str, str]:
    """(name, chat address, prefill template) for the AI asked, or ("", "", "")."""
    if url:
        return (site_catalog.ai_chat(url)[1].get("name") or "這個 AI", url, "")
    key, entry = site_catalog.ai_chat(ai)
    if not key:
        return "", "", ""
    return entry["name"], entry["url"], entry.get("prefill") or ""


def ask(ai: str, question: str, *, url: str = "", wait_s: float = 120.0,
        execute: Optional[Callable[..., dict]] = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        cancelled: Optional[Callable[[], bool]] = None,
        copy: Optional[Callable[[str], str]] = None,
        still_writing: Optional[Callable[[], bool]] = None) -> dict[str, Any]:
    """Open a chat, send `question`, wait for the answer, read it back.

    `copy`: take the finished answer as the page's copy button gives it (code keeps its
    indentation); the read answer stays when the copy is not it.

    Returns {success, ai, answer, complete, error_type, error_message, url, sent, copied}."""
    if execute is None:
        from app.browser import runtime_router

        execute = runtime_router.execute
        # The real page is also asked whether it is still writing (a stand-in page in a
        # test is not: it never touches the owner's browser).
        still_writing = still_writing or page_still_writing
    if cancelled is None:
        from app.agent import cancellation

        cancelled = cancellation.active_cancelled
    question = (question or "").strip()
    name, chat_url, prefill = resolve(ai, url)
    base = {"ai": name or ai, "answer": "", "complete": False, "sent": False, "url": chat_url}
    if not question:
        return {**base, "success": False, "error_type": "missing_question",
                "error_message": "要問什麼？"}
    if not chat_url:
        known = "、".join(e["name"] for e in site_catalog.AI_CHATS.values())
        return {**base, "success": False, "error_type": "unknown_ai",
                "error_message": f"我不認得「{ai}」。我會用的有：{known}；其他的請給我網址。"}

    # Typed into the box as a person would, never put in the address: a new chat opened
    # straight onto a question, again and again, is what a script does (the owner's
    # ChatGPT asked for a verification code after four of those, 2026-11-07).
    use_prefill = False
    held = _too_soon(name or ai)
    if held:
        return {**base, "success": False, "error_type": "ai_pace_limit", "error_message": held}
    target = prefill.format(q=quote(question, safe="")) if use_prefill else chat_url
    opened = execute("open_url_new_tab", {"url": target}, timeout=40)
    if not opened.get("success"):
        return {**base, "success": False, "error_type": opened.get("error_type") or "open_failed",
                "error_message": f"沒能打開 {name}：{opened.get('error_message') or '瀏覽器沒有回應'}"}

    def read() -> str:
        return str(execute("read_page", {"max_chars": 20000}, timeout=30).get("text") or "")

    key = _norm(question)[:12]

    def box() -> dict:
        f = execute("focused_field", {}, timeout=10) or {}
        if f.get("editable") and _ADDRESS_BAR_RE.search(str(f.get("name") or "")):
            # The keyboard is still in the browser's own address bar, not in the page:
            # typed there, the question was 「held」, Enter 「sent」 it - to a web search
            # (review, 2026-11-11). Not a box of the chat's.
            return {**f, "editable": False, "address_bar": True}
        return f

    def holds_question() -> bool:
        f = box()
        return bool(f.get("editable")) and key in _norm(str(f.get("value") or ""))

    # Wait for the chat page to draw and its box to take the keyboard (a page that
    # was still loading ignored both the question and the Enter).
    page = ""
    for _ in range(10):
        sleep(1.5)
        page = read()
        if page.strip() and box().get("editable"):
            break
    if checks_a_person(page) and not checks_a_person(question):
        return _person_check(base, name)
    title = str(execute("get_current_url", {}, timeout=10).get("title") or opened.get("title") or "")
    if _TITLE_LOGIN_RE.search(title):
        return {**base, "success": False, "error_type": "login_required",
                "error_message": f"{name} 要先登入才能問。請在瀏覽器登入 {name} 後再叫我問一次。"}
    in_box = use_prefill and (holds_question() or key in _norm(page))
    chrome = {ln for ln in _lines(page) if key not in _norm(ln)}
    focus = box()
    if focus.get("name"):
        chrome.add(str(focus["name"]).strip())
    if focus.get("editable") and _NOT_A_QUESTION_BOX.search(str(focus.get("name") or "")):
        return {**base, "success": False, "error_type": "login_required",
                "error_message": f"{name} 打開的是登入畫面。請在瀏覽器登入 {name} 後再叫我問一次。"}

    if not in_box:
        for attempt in range(3):
            f = box()
            if f.get("editable") and not _NOT_A_QUESTION_BOX.search(str(f.get("name") or "")):
                execute("type", {"text": question}, timeout=90)
            else:
                _type_into_the_box(execute, question)
            if holds_question():
                in_box = True
                break
            sleep(1.5)
        if not in_box:
            page = read() or page
            if _LOGIN_RE.search(page + " " + str(opened.get("title") or "")):
                return {**base, "success": False, "error_type": "login_required",
                        "error_message": f"{name} 要先登入才能問。請在瀏覽器登入 {name} 後再叫我問一次。"}
            return {**base, "success": False, "error_type": "no_question_box",
                    "error_message": f"打開了 {name}，但找不到可以輸入問題的地方。"}
    # Sent means the box let go of the question; a page not ready for Enter yet keeps it.
    for _ in range(3):
        execute("press_key", {"key": "enter"}, timeout=20)
        sleep(1.5)
        if not holds_question():
            base["sent"] = True
            break
    if not base["sent"]:
        if _LOGIN_RE.search(read()):
            return {**base, "success": False, "error_type": "login_required",
                    "error_message": f"{name} 要先登入才能送出問題。請在瀏覽器登入 {name} 後再叫我問一次。"}
        return {**base, "success": False, "error_type": "send_failed",
                "error_message": f"問題已經放進 {name} 的輸入框，但沒能送出。"}

    started = clock()
    best, quiet, answer = 0, 0, ""
    while clock() - started < max(10.0, min(float(wait_s or 120), 300.0)):
        if cancelled():
            return {**base, "answer": answer, "success": False, "error_type": "task_cancelled",
                    "error_message": "已停止等待回答。"}
        sleep(_POLL_S)
        page_now = read()
        if checks_a_person(page_now) and not checks_a_person(question):
            return _person_check(base, name)
        now = extract_answer(page_now, question, chrome, name)
        if len(now) > best:
            best, quiet, answer = len(now), 0, now
        elif answer:
            quiet += 1
            answer = now if now and len(now) >= best * 0.9 else answer
            if quiet >= _QUIET_READS and still_writing is not None and still_writing():
                quiet = 0                          # it still offers to stop: not finished
                continue
            if quiet >= _QUIET_READS and (len(answer) >= 20 or clock() - started > 30):
                if checks_a_person(answer) and not checks_a_person(question):
                    return _person_check(base, name)
                if asks_to_agree(answer) and not asks_to_agree(question):
                    return {**base, "success": False, "error_type": "agreement_required",
                            "error_message": (f"{name} 第一次使用要先同意它的使用條款或隱私權政策。同意這件事要你自己按："
                                              f"請打開 {name} 看一下、按同意，之後再叫我問。")}
                if _is_a_wall(answer):
                    return {**base, "success": False, "error_type": "login_required",
                            "error_message": f"{name} 沒有回答，而是要求先登入或註冊。請在瀏覽器登入 {name} 後再叫我問一次。"}
                copied = _copied(copy, answer, question) if copy is not None else ""
                return {**base, "answer": copied or answer, "complete": True, "success": True,
                        "copied": bool(copied), "error_type": "", "error_message": ""}
    if answer:
        return {**base, "answer": answer, "complete": False, "success": True, "error_type": "",
                "error_message": f"{name} 還在寫，我先把目前寫好的部分帶回來。"}
    return {**base, "success": False, "error_type": "no_answer",
            "error_message": f"問題已送到 {name}，等了一陣子還沒看到回答。"}


def _copied(copy: Callable[..., str], answer: str, question: str) -> str:
    """Ask the page for its own copy of the answer, telling it which text is the question."""
    import inspect

    try:
        takes_question = "question" in inspect.signature(copy).parameters
    except (TypeError, ValueError):
        takes_question = False
    got = copy(answer, question=question) if takes_question else copy(answer)
    return "" if is_the_question(got or "", question) else (got or "")


def checks_a_person(text: str) -> bool:
    text = text or ""
    if _CHECKS_A_PERSON_RE.search(text):
        return True
    return len(text.strip()) <= _A_PAGE_OF_LITTLE_ELSE and bool(_MAY_CHECK_A_PERSON_RE.search(text))


def _person_check(base: dict, name: str) -> dict:
    return {**base, "success": False, "error_type": "verification_required",
            "error_message": (f"{name} 要先確認是你本人（要驗證碼或人機驗證）。我先停下來，沒有再試："
                              f"請你自己打開 {name} 完成驗證，之後再叫我問。小言不會替你輸入驗證碼。")}


# A first-use agreement in front of the chat (duck.ai: 「點擊「繼續」，即表示你同意我們的…
# 隱私權政策」 came back as the answer, live 2026-11-07). Agreeing is the owner's to do.
_AGREEMENT_RE = re.compile(r"(?:即表示|表示你|表示您|you agree|by (?:clicking|continuing))[^。.]{0,40}"
                           r"(?:同意|agree|accept)|(?:同意|接受|agree to|accept)[^。.]{0,20}"
                           r"(?:隱私權政策|服務條款|使用條款|條款|privacy policy|terms)", re.I)


def asks_to_agree(text: str) -> bool:
    return bool(_AGREEMENT_RE.search(text or ""))


def _is_a_wall(answer: str) -> bool:
    """What came back is a sign-up / cookie notice, not an answer (measured on a
    signed-out Perplexity: 「3 秒注册并重复您的请求」 + its cookie policy)."""
    return bool(re.search(r"註冊|注册|登入|sign ?up|log ?in", answer, re.I)
                and re.search(r"cookie|餅乾", answer, re.I))


_BOX_NAME = re.compile(r"問|詢問|輸入|訊息|提問|Ask|Message|prompt|Chat|Type|Send|Enter", re.I)


def _type_into_the_box(execute: Callable[..., dict], question: str) -> dict:
    """The page did not leave the cursor in its box: find the text box by what the page
    calls it and type into that one (never into whatever else has focus)."""
    snap = execute("snapshot", {"goal": "輸入問題的文字框"}, timeout=40)
    boxes = [f for f in ((snap.get("groups") or {}).get("forms") or [])
             if str(f.get("role") or "").lower() in ("edit", "textbox", "searchbox")
             and not _NOT_A_QUESTION_BOX.search(str(f.get("name") or ""))]
    if not boxes:
        return {"success": False}
    boxes.sort(key=lambda f: 0 if _BOX_NAME.search(str(f.get("name") or "")) else 1)
    return execute("act_by_ref", {"ref": boxes[0].get("ref"), "act": "fill", "text": question,
                                  "revision": snap.get("revision")}, timeout=90)
