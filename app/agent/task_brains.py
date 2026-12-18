"""Which AI does which kind of job (owner, 2026-11-09: 「做圖就自動切換 gpt、做程式就轉
claude、搜尋、文字類就用 Gemini」; then 「直接轉換成網頁」).

Writing code goes to the Claude web page and making pictures to the ChatGPT web page, in
the owner's own signed-in Chrome (app.browser.ask_ai / web_create); everything else stays
on the brain the owner chose. A web AI that cannot do the job (signed out, asks to verify
the owner, no answer) rests for a while and the owner's brain does it - the reply says
why once. API keys are still a choice: the setting `task_brains` maps a job to an API
company ("claude", "openai") or to a web chat ("claude_web", "chatgpt_web",
"gemini_web"…); an empty string turns a job's routing off.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

DEFAULTS = {"code": "claude_web", "image": "chatgpt_web"}
SETTING = "task_brains"
API = ("claude", "openai", "gemini", "openrouter")
REST_S = 30 * 60
_RESTING: dict[str, float] = {}


def _map() -> dict[str, str]:
    try:
        from app.db import database

        saved = database.get_setting(SETTING, None)
    except Exception:  # noqa: BLE001
        saved = None
    out = dict(DEFAULTS)
    if isinstance(saved, dict):
        out.update({k: str(v or "") for k, v in saved.items() if k in DEFAULTS})
    return out


def _has_key(provider: str) -> bool:
    try:
        from app.security import keystore

        return bool(keystore.has_api_key(provider))
    except Exception:  # noqa: BLE001
        return False


def _usable(provider: str) -> bool:
    return (provider in API and time.time() >= _RESTING.get(provider, 0.0)
            and _has_key(provider))


# A balance that ran out does not come back in half an hour (the owner's Claude account
# answered 「credit balance is too low」, 2026-11-09).
NO_CREDIT_REST_S = 6 * 3600


def rest(provider: str, why: str = "") -> str:
    """This company failed a routed job: the owner's own brain does these for a while.
    Returns why in the owner's words ('' when not known)."""
    said = why_refused(provider, why)
    seconds = NO_CREDIT_REST_S if said == NO_CREDIT else REST_S
    _RESTING[provider] = time.time() + seconds
    logger.info("task brain %s rested for %d min (%s)", provider, seconds // 60, why)
    return said


NO_CREDIT = "API 帳戶餘額不足"
BAD_KEY = "API 金鑰無效"


def why_refused(provider: str, error: str = "") -> str:
    """What the company says when asked once more with the smallest request (free when it
    refuses): no credit, a bad key, or '' (busy, down, something else)."""
    text = str(error or "").lower()
    if not any(w in text for w in ("credit", "quota", "billing", "401", "invalid_api_key")):
        text += " " + _ask_why(provider).lower()
    if any(w in text for w in ("credit balance", "insufficient_quota", "billing", "quota")):
        return NO_CREDIT
    if any(w in text for w in ("401", "invalid x-api-key", "invalid_api_key", "incorrect api key", "authentication")):
        return BAD_KEY
    return ""


def _ask_why(provider: str) -> str:
    try:
        from app.agent import model_router
        from app.providers import http_client_factory
        from app.security import keystore

        key = keystore.get_api_key(provider) or ""
        if not key:
            return ""
        model = model_router.select_model(provider, model_router.FAST)
        with http_client_factory.make_httpx_client(timeout=15) as client:
            if provider == "claude":
                r = client.post("https://api.anthropic.com/v1/messages",
                                headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                         "content-type": "application/json"},
                                json={"model": model, "max_tokens": 1,
                                      "messages": [{"role": "user", "content": "hi"}]})
            elif provider == "openai":
                r = client.get("https://api.openai.com/v1/models",
                               headers={"Authorization": f"Bearer {key}"})
            else:
                return ""
        return "" if r.status_code == 200 else f"{r.status_code} {r.text[:300]}"
    except Exception:  # noqa: BLE001 - not knowing is said as not knowing
        return ""


def _asks_for_code(message: str) -> bool:
    """Code to write, fix or explain - the one definition (task_complexity). The hint
    classifier (ai_tool_router) took any 「程式」 or 「python」: 「幫我關掉開機自動啟動的程式」
    and a python.org link would have gone to the code-writing AI (2026-11-09)."""
    from app.agent import task_complexity

    return task_complexity.asks_to_write_code(message)


def provider_for_turn(message: str) -> str:
    """The API company that should think this turn ('' = the owner's own brain, or the
    job goes to a web chat - web_ai_for_turn)."""
    if not _asks_for_code(message):
        return ""
    chosen = _map().get("code", "")
    return chosen if _usable(chosen) else ""


def image_provider() -> str:
    """The API company that draws pictures first ('' = none: a web chat or Gemini)."""
    chosen = _map().get("image", "")
    return chosen if chosen == "openai" and _usable(chosen) else ""


NAMES = {"claude": "Claude", "openai": "GPT", "gemini": "Gemini", "openrouter": "OpenRouter",
         "chatgpt": "ChatGPT"}


# ---------------------------------------------------------------------------------------
# Web chats in the owner's Chrome
# ---------------------------------------------------------------------------------------

def _web_key(chosen: str) -> str:
    if not chosen.endswith("_web"):
        return ""
    from app.agent import site_catalog

    key = chosen[: -len("_web")]
    return key if key in site_catalog.AI_CHATS else ""


def _browser_ready() -> bool:
    try:
        from app.tools import browser

        return bool(browser._browser_available())
    except Exception:  # noqa: BLE001
        return False


def web_ai_for(job: str) -> str:
    """The web chat that does this job now ('' = none, or it is resting)."""
    chosen = _map().get(job, "")
    key = _web_key(chosen)
    if not key or time.time() < _RESTING.get(chosen, 0.0):
        return ""
    return key if _browser_ready() else ""


def web_name(key: str) -> str:
    from app.agent import site_catalog

    return (site_catalog.AI_CHATS.get(key) or {}).get("name") or key


# Why a web chat could not do the job, in the owner's words, and how long it rests. A sign-in
# or a check that it is the owner is the owner's to do: the job comes back here once done.
_WEB_TROUBLE = {
    "login_required": ("還沒登入，我開了它的頁面，你登入後下次就會交給它", REST_S),
    "verification_required": ("要先確認是你本人（要驗證碼），我沒有再試", 6 * 3600),
    "agreement_required": ("要先同意它的使用條款", REST_S),
    "ai_pace_limit": ("剛剛問太多次了，先讓它休息一下，免得網站起疑", 0),
    "no_answer": ("這次沒有回答", REST_S),
    "send_failed": ("沒能把要求送出", REST_S),
    "no_question_box": ("找不到輸入框", REST_S),
    "not_finished": ("等了一陣子還沒畫好", REST_S),
    "not_downloaded": ("畫好了但沒能下載下來", REST_S),
    "not_offered": ("這次不肯畫（可能是免費額度用完）", 6 * 3600),
}


def rest_web(key: str, error_type: str) -> str:
    """A web chat failed its job: why, said for the owner; it rests if it should."""
    said, seconds = _WEB_TROUBLE.get(error_type, ("這次沒接上", REST_S))
    if seconds:
        _RESTING[f"{key}_web"] = time.time() + seconds
        logger.info("web brain %s rested for %d min (%s)", key, seconds // 60, error_type)
    return said


def fallback_note(key: str, why: str, *, doer: str = "", job: str = "寫") -> str:
    who = doer or "我自己"
    return f"（{web_name(key)} 網頁版{why}；這次改由 {who}{' ' if who[-1:].isascii() else ''}來{job}。）"


# ---------------------------------------------------------------------------------------
# Code on the web
# ---------------------------------------------------------------------------------------

# The last answer a web chat wrote for this conversation: a follow-up (「改成用 JavaScript」
# 「第 3 行有錯」) goes back to it with the code it wrote, since every ask opens a new chat.
_LAST_CODE: dict[str, tuple[float, str, str, str]] = {}
FOLLOW_UP_S = 30 * 60
# A follow-up is about the code just written. Three ways to tell, strongest first
# (review, 2026-11-11: any sentence holding 「python」 or 「程式」 counted, so for half an hour
# after a code answer 「Python 最新版本是多少」 and 「幫我安裝 Python」 went to the code chat with
# the old program, and so did a short 「改成四點」 meant for the reminder booked in between):
#   - it points at the code itself (這段程式 / 程式碼 / 第 3 行 / a traceback);
#   - it names a language or says something went wrong, AND asks for a change or reports
#     trouble, and names nothing else (a file, an alarm, a page) and asks nothing about the
#     world (版本 / 安裝 / 下載);
#   - a short change naming nothing at all (「改成印出 0 到 9」) - only when the code answer
#     is still the last thing 小言 said in this conversation.
_POINTS_AT_THE_CODE_RE = re.compile(
    r"(?:這|那|剛剛|剛才|上面|前面|你寫)[^，,。？?]{0,4}(?:程式|code|函式|腳本|script)|程式碼|"
    r"第\s*[\d一二三四五六七八九十]+\s*行|traceback|縮排|語法錯|syntax\s*error|\w+Error\b", re.I)
_CODE_WORD_RE = re.compile(r"程式|code|函式|function|變數|註解|語法|import|模組|套件|python|javascript|"
                           r"typescript|java|html|css|sql|vba|c\+\+|c#|golang|kotlin|swift|rust|php|"
                           r"react|node", re.I)
_TROUBLE_RE = re.compile(r"錯誤|報錯|出錯|有錯|error|bug|exception|不能跑|跑不動|跑不起來|不會動|沒反應|"
                         r"執行(?:結果|不了|失敗)", re.I)
_CHANGE_RE = re.compile(r"改成|改為|改一下|改用|換成|加上|加入|再加|拿掉|刪掉|去掉|優化|簡化|修正|修改|修一下|"
                        r"解釋|說明|為什麼|怎麼用|再短|再長|再快")
_NAMES_SOMETHING_ELSE_RE = re.compile(r"檔案|資料夾|桌面|下載|文件|行程|提醒|鬧鐘|行事曆|影片|照片|圖片|圖|"
                                      r"音樂|歌|網頁|網站|分頁|視窗|文章|貼文|信|簡報|表格|excel|word|line|fb|"
                                      r"臉書|脆|天氣|音量|亮度|"
                                      r"(?:\d|[二三四五六七八九十兩]|十[一二])\s*點\s*(?:半|\d+\s*分)?$", re.I)
_ABOUT_THE_WORLD_RE = re.compile(r"版本|安裝|下載|更新|官網|教學|課程|新聞|是多少|多少錢|是誰|哪一年|"
                                 r"是什麼(?:時候|語言)?[？?]?$|推薦|比較好", re.I)

# Conversations where 小言 has said something else since the code answer.
_ANSWERED_SINCE: set[str] = set()


def note_reply(conversation_id: str, reason: str) -> None:
    """Every reply passes here (router._with_conv): one that is not the web chat's code
    ends the 「straight after the code」 stretch for that conversation."""
    key = conversation_id or ""
    if key in _LAST_CODE and reason != "task_brain_web":
        _ANSWERED_SINCE.add(key)


def _is_follow_up(message: str, *, straight_after: bool = True) -> bool:
    """About the code just written - not 「把開機程式關掉」, which names a program here."""
    from app.agent import task_complexity

    text = (message or "").strip()
    if task_complexity._PROGRAM_ON_THIS_PC_RE.search(text):
        return False
    if _POINTS_AT_THE_CODE_RE.search(text):
        return True
    names_else = bool(_NAMES_SOMETHING_ELSE_RE.search(text) or _ABOUT_THE_WORLD_RE.search(text))
    wants_change = bool(_CHANGE_RE.search(text) or _TROUBLE_RE.search(text))
    if (_CODE_WORD_RE.search(text) or _TROUBLE_RE.search(text)) and wants_change and not names_else:
        return True
    return bool(straight_after and len(text) <= 24 and _CHANGE_RE.search(text) and not names_else)


def _follows(message: str, conversation_id: str) -> bool:
    key = conversation_id or ""
    last = _LAST_CODE.get(key)
    return bool(last and time.time() - last[0] < FOLLOW_UP_S
                and _is_follow_up(message, straight_after=key not in _ANSWERED_SINCE))


def web_ai_for_turn(message: str, conversation_id: str = "") -> str:
    """The web chat that writes this turn's code ('' = the owner's brain does the turn)."""
    last = _LAST_CODE.get(conversation_id or "")
    follows = _follows(message, conversation_id)
    code = _asks_for_code(message)
    if not (code or follows):
        return ""                                   # most turns: no browser check at all
    key = web_ai_for("code")
    if not key or (not code and last[1] != key):
        return ""
    return key


# More than writing it: the code is also to be run, saved or installed - the owner's brain
# does that part with its own tools, using the code the web chat wrote.
_MORE_THAN_CODE_RE = re.compile(r"執行|跑一下|跑跑看|跑一次|幫我跑|run\b|存成|存到|存在|存檔|另存|儲存|放到|放在|"
                                r"做成.{0,6}檔|寫成.{0,6}檔|建立.{0,6}檔|產生.{0,6}檔|安裝|部署|上傳", re.I)


def asks_more_than_code(message: str) -> bool:
    return bool(_MORE_THAN_CODE_RE.search(message or ""))


_CODE_TAIL = ("\n\n（請把完整的程式碼直接寫在回答裡的程式碼區塊中，不要放在 Artifact、Canvas 或側邊面板；"
              "說明請用繁體中文，簡短就好。）")


def code_question(message: str, conversation_id: str = "") -> str:
    question = (message or "").strip()
    last = _LAST_CODE.get(conversation_id or "")
    if last and _follows(question, conversation_id) and not _asks_for_code(question):
        question = (f"先前的要求：{last[2]}\n\n你先前寫的回答：\n{last[3][:6000]}\n\n"
                    f"現在的要求：{question}")
    return question + _CODE_TAIL


# A pause shorter than this is waited out (a person asking a follow-up a minute later);
# a longer one goes to the owner's brain this time.
MAX_PACE_WAIT_S = 75.0


def ask_web_for_code(key: str, message: str, conversation_id: str = "", *,
                     ask: Optional[Callable[..., dict]] = None,
                     sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Have the web chat write the code. {answer, ai, complete} or {error_type, why}."""
    from app.agent import cancellation
    from app.browser import ask_ai

    name = web_name(key)
    wait = ask_ai.seconds_until_free(name)
    if 0 < wait <= MAX_PACE_WAIT_S:
        try:
            from app.agent import progress_bus

            progress_bus.report(f"剛剛才問過 {name}，等 {int(wait)} 秒再問，免得網站起疑")
        except Exception:  # noqa: BLE001
            pass
        until = time.monotonic() + wait
        while time.monotonic() < until:
            if cancellation.active_cancelled():
                return {"error_type": "task_cancelled", "ai": name, "why": ""}
            sleep(min(1.0, max(0.0, until - time.monotonic())))
    if ask is None:
        ask = ask_ai.ask
    r = ask(key, code_question(message, conversation_id), wait_s=180.0,
            copy=ask_ai.copy_by_page_button)
    if r.get("success") and str(r.get("answer") or "").strip():
        answer = str(r["answer"]).strip()
        _LAST_CODE[conversation_id or ""] = (time.time(), key, (message or "").strip(), answer)
        _ANSWERED_SINCE.discard(conversation_id or "")
        return {"answer": answer, "ai": name, "complete": bool(r.get("complete")),
                "copied": bool(r.get("copied"))}
    error_type = str(r.get("error_type") or "no_answer")
    if error_type == "task_cancelled":
        return {"error_type": error_type, "ai": name, "why": ""}
    return {"error_type": error_type, "ai": name, "why": rest_web(key, error_type),
            "said": str(r.get("error_message") or "")}


def code_reply(got: dict) -> str:
    tail = "" if got.get("complete", True) else "\n\n（它還沒寫完，這是目前寫好的部分；網頁上可以看到後續。）"
    return f"這是 {got.get('ai')} 網頁版寫的：\n\n{got.get('answer', '')}{tail}"


def code_note(got: dict) -> str:
    """The loop's note when the request asks for more than the code (run / save it)."""
    return (f"\n寫程式的部分已交給 {got.get('ai')} 網頁版，它寫好的回答如下。直接使用裡面的程式碼，"
            "不要自己重寫或改動；接著用你的工具完成使用者其餘的要求（存檔、執行…），"
            f"回覆時說程式是 {got.get('ai')} 寫的。\n---\n{got.get('answer', '')[:12000]}\n---\n")
