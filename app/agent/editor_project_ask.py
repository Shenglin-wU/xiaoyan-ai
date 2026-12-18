"""Whether a film is also saved as a CapCut / 剪映 project is the owner's choice, and 小言
asks it itself.

Owner, 2026-10-27: 「使用者說幫我做影片，小言會不會問要不要做成專案，並告知做成專案可以
上剪映軟體做修改？」 - chosen: ask BEFORE the work starts when CapCut or 剪映 is installed;
where neither is, mention it once. And 「不是程式，是要寫進小言內，讓他知道要問這個，讓
使用者選擇」: no fixed question in the router - the brain is told (`note`) and asks in its
own words, then passes the answer as the film tools' `editor_draft`.
"""

from __future__ import annotations

import json
import re
import time
from typing import Optional

# Making or cutting a film - not playing one, reading its words, or a picture for it.
_MAKES_A_FILM_RE = re.compile(r"做(?:一|成|個|支|部|段)|製作|產生|生成|剪|合成")
_NOT_A_NEW_FILM_RE = re.compile(r"逐字稿|聽寫|翻(?:成|譯)|配音成|封面|縮圖|播放|播一|看一下|上傳|下載")

# 「不用存 CapCut 專案」 is a no: the words between can be longer than six (「存CapCut」 read
# as a YES, 2026-11-02), but never cross a comma or a 要 (「不要字幕，要剪映專案」 is a yes).
_SAYS_NO_RE = re.compile(r"(?:不要|不用|不需要|免了?|別)[^，,。！？!?；;要]{0,14}?(?:專案|草稿)", re.I)
_SAYS_YES_RE = re.compile(r"專案|草稿|剪映|capcut", re.I)


def owner_choice(text: str) -> Optional[bool]:
    """What the owner's words say about the project: True, False, or None (not said)."""
    t = text or ""
    if _SAYS_NO_RE.search(t):
        return False
    if _SAYS_YES_RE.search(t):
        return True
    return None


def _installed_app() -> str:
    from app.media import capcut_draft

    found = capcut_draft.editors()
    return found[0]["app"] if found else ""


def note(message: str) -> str:
    """The loop note for a request that makes or cuts a film on a computer with CapCut or
    剪映: ask the owner first, in your own words. "" otherwise."""
    from app.agent import media_intent

    t = message or ""
    if not media_intent.is_video_request(t) or not _MAKES_A_FILM_RE.search(t) or _NOT_A_NEW_FILM_RE.search(t):
        return ""
    app = _installed_app()
    if not app:
        return ""
    said = owner_choice(t)
    if said is not None:
        return (f"使用者這句已經說了{'要' if said else '不要'}另外存 {app} 專案：呼叫影片工具時 "
                f"editor_draft 給 {'true' if said else 'false'}，不用再問。")
    remembered = answered()
    if remembered is not None:
        return (f"這段對話裡使用者已經回答過要不要存 {app} 專案（{'要' if remembered else '不要'}）："
                f"editor_draft 給 {'true' if remembered else 'false'}，不要再問。")
    conv = _conversation()
    if conv:
        # The question is asked in the model's own words, this turn: the owner's next
        # words are the answer. (It used to count only when the TOOL had refused - so
        # 「我要存」 to the model's question was refused and asked again.)
        _ASKED[conv] = {"at": time.time(), "asked": t, "answer": None}
    return (f"這台電腦有裝 {app}。這是要做或剪一支新影片：開始做之前，先用你自己的話問使用者一句，"
            f"要不要另外存一份 {app} 專案（存了可以用 {app} 或剪映打開，自己修改轉場、字型和字幕），"
            "這一輪只問這一句、先不要呼叫影片工具；等他回答後再做，並照他的選擇給 editor_draft"
            "（要 = true，不用 = false）。修改剛做好的那支片時不用再問，沿用上次的選擇。")


def _hint_file():
    from pathlib import Path

    from app import paths

    return Path(paths.DATA_ROOT) / "editor_project_hint.json"


def not_installed_note() -> str:
    """Once ever, where neither CapCut nor 剪映 is installed: say what they would add."""
    if _installed_app():
        return ""
    path = _hint_file()
    try:
        if path.exists():
            return ""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"told": True}), encoding="utf-8")
    except OSError:
        return ""
    return "如果你的電腦有裝 CapCut 或剪映，我做影片時還能另外存一份專案，讓你用它們自己修改。"


# 「我要存」 answered the question and was not heard as a yes (installed log, 2026-11-15).
_SHORT_YES_RE = re.compile(r"^(?:我|那|好[，,]?)?(?:要|好|好的|好啊|可以|存|需要|嗯|對|ok|要啊|要存|麻煩了?|存一份|要存一份|幫我存)"
                           r"[啊喔呀吧]?[。！!～~ ]*$", re.I)
_SHORT_NO_RE = re.compile(r"^(?:我|那)?(?:不要|不用|不需要|免了?|算了|不必|跳過|不存)[啊喔吧]?[。！!～~ ]*$", re.I)


def choice_for_call(value, text: str) -> Optional[bool]:
    """The choice for this film tool call: the model's explicit `editor_draft`, else what the
    owner's words say, else a bare 「要」/「不用」 - this turn answers 小言's question."""
    if isinstance(value, bool):
        return value
    said = owner_choice(text)
    if said is not None:
        return said
    t = (text or "").strip()
    if _SHORT_YES_RE.match(t):
        return True
    if _SHORT_NO_RE.match(t):
        return False
    # Then the words every yes / no question takes: 「好喔」 and 「取消」 answered nothing here.
    from app.agent import confirmation_resolver

    said = confirmation_resolver.short_answer(t)
    return True if said == "yes" else False if said == "no" else None


# When 小言 asked, per conversation, and the owner's words at that moment: the asking turn
# itself keeps refusing the model's guess; a later turn carries the owner's answer.
_ASKED: dict[str, dict] = {}
ASK_WINDOW_S = 1800.0


def answered() -> Optional[bool]:
    """The owner's answer in this conversation, when it said yes or no; None otherwise."""
    asked = _ASKED.get(_conversation())
    if not asked or asked.get("answer") is None or time.time() - asked["at"] >= ASK_WINDOW_S:
        return None
    return choice_for_call(None, asked["answer"])


def _conversation() -> str:
    from app.agent import cancellation

    return str(cancellation.active() or "")


def ask_first(value, text: str, revision: bool) -> str:
    """The film tools' backstop: a NEW film, CapCut / 剪映 installed, and nobody has chosen
    yet - the tool stops and tells the brain to ask (it did not, live, with only the loop
    note). "" when the call may go on.

    Not only when this sentence names the film: on another computer the film was made in
    the turn 「為甚麼無法做」 (the earlier request continued) and nobody was asked
    (2026-10-27). Once asked in this conversation, a later turn's call goes on - with the
    model's `editor_draft`, which then carries the owner's answer (「好啊存一份」 matches no
    fixed word)."""
    if revision:
        return ""
    if choice_for_call(None, text) is not None:
        asked = _ASKED.get(_conversation())
        if asked and asked.get("answer") is None and (text or "") != asked["asked"]:
            asked["answer"] = text or ""      # 「我要存」: kept for the conversation's later films
        return ""
    try:
        from app.runtime import proactive

        if proactive.executing_routine():
            return ""                         # a booked run: nobody is there to answer
    except Exception:  # noqa: BLE001
        pass
    app = _installed_app()
    if not app:
        return ""
    conv, said = _conversation(), text or ""
    asked = _ASKED.get(conv)
    if asked and time.time() - asked["at"] < ASK_WINDOW_S and said != asked["asked"]:
        # The turn that answers, and every film call after it in this conversation: one
        # question, answered once. 「那要自己加字」 after the answer was asked a third time
        # (installed log, 2026-11-15).
        if asked["answer"] is None:
            asked["answer"] = said
        return ""
    # Only the OWNER's words count while the question has not been answered: a value the
    # model filled in itself is its guess - live it passed editor_draft=false and nobody
    # was asked (2026-10-27).
    _ASKED[conv] = {"at": time.time(), "asked": said, "answer": None}
    return (f"還沒問使用者要不要另外存一份 {app} 專案。先用你自己的話問他一句（存了可以用 {app} 或剪映"
            "打開，自己修改轉場、字型和字幕），這一輪不要再呼叫影片工具；他回答後再呼叫，editor_draft 照他的"
            "回答給 true（要）或 false（不用）。")


def not_installed_answer() -> str:
    """The owner asked for a project and neither editor is installed: said every time it is
    asked (the once-only hint stays quiet the second time)."""
    return ("這台電腦沒有裝 CapCut 或剪映，所以專案存不了，影片本身已經剪好。CapCut 是免費的，"
            "要的話我可以幫你裝（app_find 找 CapCut、app_install 安裝，會先問你一次）；裝好之後打開一次，"
            "再跟我說「存成專案」，我用剛剛剪好的那支直接存，不用重剪。")
