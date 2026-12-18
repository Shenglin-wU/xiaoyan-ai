"""The first Facebook Page workflow: write a post into a named Page's composer and stop
before publishing (owner, 2026-12-03).

「幫我在粉專「好宅日常」寫一篇貼文，放進發文框就好，先不要發布。」 runs through the ONE agent
loop like any request - it reads the page (accessibility, and a picture limited to the
composer: capture_scope), finds and opens the composer, writes and types the post. This
module adds only what that workflow needs on top:

  - the profile: which Page, from the owner's words (`profile_for`);
  - a guard that every tool call meets in safety.evaluate (`verdict`):
      * nothing is pressed that would publish, schedule, go to the next step, discard,
        switch account or Page, or touch anything outside the composer;
      * nothing is typed into the composer until the screen says the post would go out
        as the requested Page (a search box excepted); never a silent switch;
      * no upload, no scheduling, no reply tool in this workflow;
  - the check at the end (`finish_check`): a fresh accessibility read (no AI) and, where
    accessibility cannot read the words, Windows' own OCR of the composer region on this
    computer: the composer is open, it shows the requested Page, and it holds the post;
  - the reply (`report`): what was done, and that pressing 「發佈」 is the owner's.

Nothing here publishes; a refusal is final for the call (`allow: False`), never asked.
"""

from __future__ import annotations

import contextvars
import re
from typing import Any, Callable, Optional

WORKFLOW = "page_composer_hold"

_SCOPE: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("composer_workflow", default=None)
# What this turn has done in the workflow: the text it typed, whether it pressed 「繼續」.
# Its own dict per turn - never written into the profile, which the task state keeps.
_DONE: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar("composer_workflow_done", default=None)


class active:
    """The workflow profile for the turn running in this context (None: nothing set)."""

    def __init__(self, profile: Optional[dict]):
        self._profile = profile if isinstance(profile, dict) and profile.get("workflow") == WORKFLOW else None

    def __enter__(self):
        self._token = _SCOPE.set(self._profile)
        self._done_token = _DONE.set({} if self._profile else None)
        return self._profile

    def __exit__(self, *exc):
        _DONE.reset(self._done_token)
        _SCOPE.reset(self._token)
        return False


def current() -> Optional[dict]:
    return _SCOPE.get()


def done() -> dict:
    return _DONE.get() if _DONE.get() is not None else {}


def profile_for(text: str) -> Optional[dict]:
    """The workflow profile when the owner asks to fill a Facebook Page's composer and
    hold; None for anything else (a person's profile, a group, a publish, a draft)."""
    from app.agent import publish_intent
    from app.social import identity

    t = str(text or "")
    p = publish_intent.classify(t)
    after_yes = asks_to_publish_after_a_yes(t)
    further = after_yes or asks_up_to_the_last_step(t)
    levels = ((publish_intent.FILL_EDITOR, publish_intent.DRAFT_CONTENT, publish_intent.PUBLISH) if after_yes else
              (publish_intent.FILL_EDITOR, publish_intent.DRAFT_CONTENT) if further else (publish_intent.FILL_EDITOR,))
    if p.get("level") not in levels or (p.get("target_platform") or "") != "facebook":
        return None
    who = identity.post_as(t)
    if who.get("as") != identity.PAGE:
        return None
    out = {"workflow": WORKFLOW, "platform": "facebook", "kind": "page",
           "page_name": str(who.get("name") or "").strip()}
    if further:
        out["up_to_last_step"] = True
    if after_yes:
        out["publish_after_yes"] = True
    return out


# 「按到發佈前」「幫我按繼續」「做到最後一步之前」: the real Page's composer ends in 「繼續」, and the
# page after it holds 「發佈」 (2026-12-13, step 3 on the owner's Page). Asked for in these
# words, the loop may press 「繼續」 once; 「發佈」 is never pressed in this workflow.
_UP_TO_LAST_RE = re.compile(r"(?:按|做|弄|停)到(?:最後|發佈|發布)(?:一步|一頁)?(?:之)?前|"
                            r"(?:發佈|發布)(?:之)?前(?:一步|一頁)|最後一步(?:之)?前|"
                            r"(?<![不別])按(?:下)?(?:「)?(?:繼續|下一步)|停在(?:發佈|發布)(?:頁|那一頁|前)")


# 「問過我再發」「確認後幫我發佈」「發佈前先問我」: the post goes out only after the owner's yes
# to the question that names the Page, the post and the button (the press check of
# action_authorization asks it); the loop never asks in words.
_PUBLISH_AFTER_YES_RE = re.compile(
    r"問過我(?:之後|以後)?(?:再)?(?:幫我)?(?:按)?(?:發佈|發布|發出去)|"
    r"(?:我)?確認(?:過)?(?:後|之後|以後)(?:再)?(?:幫我)?(?:按)?(?:「)?(?:發佈|發布|發出去)|"
    r"(?:發佈|發布|發出去)(?:之)?前(?:先)?(?:問|跟)我(?:確認)?|"
    r"我(?:同意|說好|說可以|點頭)(?:後|之後|以後|再)(?:再)?(?:幫我)?(?:按)?(?:發佈|發布|發出去)|"
    r"(?:先)?問我(?:之後|以後)?再(?:幫我)?(?:按)?(?:發佈|發布|發出去)")


def asks_to_publish_after_a_yes(text: str) -> bool:
    return bool(_PUBLISH_AFTER_YES_RE.search(str(text or "")))


def asks_up_to_the_last_step(text: str) -> bool:
    t = str(text or "")
    return bool(_UP_TO_LAST_RE.search(t)) and not re.search(r"(?:不要|別|不用)按(?:「)?(?:繼續|下一步)", t)


# The workflow belongs to the conversation for a while: 「幫我在指定的粉專寫一篇…」 makes 小言
# ask which Page, and the answer (「好宅日常」) is the turn that does the work - read alone it is
# no Page request, and the identity check before typing and the check at the end were gone.
CARRY_S = 30 * 60
FOLLOW_UP_MAX_CHARS = 30
# A follow-up that is not a name: a request, a question, or carrying on / stopping.
_NOT_A_NAME_RE = re.compile(r"幫|請|寫|發|放|打開|開啟|看|搜尋|為什麼|怎麼|嗎|呢|[？?]|繼續|再|重新|試|停|取消|"
                            r"算了|不用|不要|別|等一下|等等|沒關係|謝謝|好的|okay|^ok$|^好$|^對$|^可以$", re.I)
_ANSWER_LEAD_RE = re.compile(r"^(?:是|叫|就是|用|在|那個|粉專|粉絲專頁|專頁)+")
_ANSWER_TAIL_RE = re.compile(r"(?:粉專|粉絲專頁|專頁|這個|那個|喔|啊|吧|啦)+$")


def _page_named_in_answer(text: str) -> str:
    """The Page name in a short answer to 「是哪一個粉專？」, or ""."""
    from app.agent import confirmation_resolver
    from app.social import identity

    t = str(text or "").strip()
    who = identity.post_as(t)
    if who.get("as") == identity.PAGE and who.get("name"):
        return str(who["name"]).strip()
    bare = re.sub(r"[「」『』\"'“”‘’。！!，,\s]", "", t)
    bare = _ANSWER_TAIL_RE.sub("", _ANSWER_LEAD_RE.sub("", bare))
    if len(bare) < 2 or len(bare) > 20 or _NOT_A_NAME_RE.search(bare):
        return ""
    if confirmation_resolver.short_answer(bare):
        return ""                         # 「好」 / 「不要」 answer something else
    return bare


def for_turn(text: str, prior: Optional[dict], *, now: Optional[float] = None) -> Optional[dict]:
    """This turn's workflow: from the owner's own words, or the conversation's workflow
    carried to a short follow-up (the Page name 小言 asked for, 「繼續」, 「再試一次」) within
    CARRY_S. An explicit publish or schedule, or a new request, ends it - the publish then
    goes through the ordinary publish authorization."""
    import time

    from app.agent import publish_intent

    now = time.time() if now is None else now
    own = profile_for(text)
    if own:
        return {**own, "at": now}
    prev = (prior or {}).get("composer_workflow")
    if not (isinstance(prev, dict) and prev.get("workflow") == WORKFLOW):
        return None
    t = str(text or "").strip()
    if not t or now - float(prev.get("at") or 0) > CARRY_S or len(re.sub(r"\s", "", t)) > FOLLOW_UP_MAX_CHARS:
        return None
    if publish_intent.classify(t).get("level") in (publish_intent.PUBLISH, publish_intent.SCHEDULE):
        return None
    carried = {k: prev[k] for k in ("workflow", "platform", "kind", "page_name", "up_to_last_step",
                                    "publish_after_yes") if k in prev}
    answer = "" if carried.get("page_name") else _page_named_in_answer(t)
    if not answer and not _RETRY_RE.search(t) and _asks_for_something_else(t):
        return None                       # a request of its own (「幫我…」「明天早上九點發」)
    if answer:
        carried["page_name"] = answer
    return {**carried, "at": now}


_RETRY_RE = re.compile(r"繼續|再試|再一次|重新|重試|再來")


def _asks_for_something_else(text: str) -> bool:
    from app.agent import interrupt_controller

    return any(cue in text for cue in interrupt_controller._ACTION_CUES)


def note(profile: dict) -> str:
    page = profile.get("page_name") or ""
    named = f"粉專「{page}」" if page else "使用者說的粉專（名稱還沒說，先問使用者是哪一個粉專）"
    if profile.get("publish_after_yes"):
        end = ("打開發文框，寫好貼文打進去；讀回確認內容在發文框裡之後，按發文框裡的「繼續」（或「下一步」）一次。"
               "到了有「發佈」的那一頁，用 browser_find_primary_commit_action 找到「發佈」，再用 browser_commit_action 按它："
               "系統會先把粉專、內容和按鈕拿去問使用者，使用者同意才會真的按；不要自己用文字問使用者。"
               "不要按排程、分享或其他按鈕，")
    elif profile.get("up_to_last_step"):
        end = ("打開發文框，寫好貼文打進去；讀回確認內容在發文框裡之後，按發文框裡的「繼續」（或「下一步」）一次，"
               "讀一次接下來那一頁就停下來，由使用者自己按「發佈」。「繼續」只按一次，之後什麼都不要再按。"
               "不要按發佈、排程或分享，")
    else:
        end = ("打開發文框，寫好貼文打進去，然後停下來，由使用者自己決定下一步（Facebook 粉專的發文框最後一個按鈕常是「繼續」，"
               "按了才會到有「發佈」的那一頁）。不要按發佈、繼續、下一步、排程或分享，")
    return ("\n這次的工作（第一個粉專發文流程）：到 Facebook 打開" + named + "，確認發文身分就是這個粉專，"
            + end + "不要切換帳號或粉專，不要上傳檔案；"
            "發文框上看不到這個粉專的名稱，或顯示的是別的身分，就停下來說清楚，不要自己切換。"
            "截圖只會送出粉專名稱、發文身分和發文框那一塊，動態牆不會送出；能用頁面讀取（browser_snapshot）就先用它。")


# --- the guard -------------------------------------------------------------------------

# Whole tools this workflow never uses.
_NEVER_TOOLS = {
    "browser_commit_action": "這次只放進發文框，發佈要由你自己按；我不會按下發佈。",
    "social_schedule_posts": "這次只放進發文框，不排程。",
    "social_reply_plan": "這次只放進發文框，不回覆留言。",
    "social_assignment": "這次只放進發文框，不設定長期發文。",
    "browser_upload_file": "這次只放文字，不上傳檔案。",
    "browser_upload_image": "這次只放文字，不上傳圖片。",
}
_CLICK_TOOLS = ("browser_click", "browser_click_candidate", "browser_click_visual_target",
                "browser_select_option")
_TYPE_TOOLS = ("browser_type", "browser_set_field", "browser_set_text")
_KEY_TOOLS = ("browser_press_key",)
# What a press here must never be: publishing, moving the post on, getting rid of it,
# another identity, settings, or interacting with what other people posted.
_NEVER_PRESS_RE = re.compile(
    r"發佈|發布|^\s*post\s*$|publish|分享|share|排程|schedule|稍後|"
    r"捨棄|discard|離開|刪除|delete|移除|remove|切換|switch|設定|settings|"
    r"讚|like|留言|comment|傳送|send|追蹤|follow|加好友|檢舉|report|封鎖|block", re.I)
_SEARCH_RE = re.compile(r"搜尋|search", re.I)
_SENDING_KEY_RE = re.compile(r"(?:ctrl|control|cmd|command|meta)\s*[+\-]\s*(?:enter|return)", re.I)


def _refused(reason: str, message: str) -> dict[str, Any]:
    return {"allow": False, "risk": "high", "requires_confirmation": False, "reason": reason,
            "explanation": message, "summary": message}


def _target(params: dict) -> tuple[str, str]:
    try:
        from app.tools import browser as browser_tools

        name, role = browser_tools.target_name(params or {}), browser_tools.target_role(params or {})
    except Exception:  # noqa: BLE001 - unknown is judged as unknown
        name, role = str((params or {}).get("target_name") or ""), str((params or {}).get("target_role") or "")
    label = str((params or {}).get("label") or "")
    return (name or label).strip(), (role or "").lower()


def verdict(tool_name: str, params: Optional[dict]) -> Optional[dict]:
    """A refusal for a call this workflow must not make, else None (the ordinary rules
    decide). Only while the workflow runs (current())."""
    profile = current()
    if not profile:
        return None
    params = params or {}
    if profile.get("publish_after_yes") and (
            tool_name in ("browser_commit_action", "browser_find_primary_commit_action")
            or (tool_name in _CLICK_TOOLS and _is_send(_target(params)[0]))):
        return _publish_refusal(profile, tool_name, params)
    if tool_name in _NEVER_TOOLS:
        return _refused("not_in_page_composer_workflow", _NEVER_TOOLS[tool_name])
    state = done()
    if state.get("continued") and tool_name in _CLICK_TOOLS + _TYPE_TOOLS + _KEY_TOOLS + ("browser_steps",) \
            and not (profile.get("publish_after_yes") and tool_name in _CLICK_TOOLS and _is_send(_target(params)[0])):
        return _refused("continue_already_pressed",
                        "「繼續」已經按過了；這一頁的「發佈」由你自己按，我不再按任何東西。")
    if tool_name == "browser_steps":
        return _steps_refusal(profile, params)
    if tool_name in _CLICK_TOOLS:
        name, _ = _target(params)
        if _is_continue(name):
            return _continue_refusal(profile, params, name)
        if _NEVER_PRESS_RE.search(name):
            return _refused("stop_before_publishing",
                            f"「{name}」不在這次的工作裡：我只把貼文放進發文框，發佈和其他按鈕由你自己決定。")
        return None
    if tool_name in _KEY_TOOLS:
        if _SENDING_KEY_RE.search(str(params.get("key") or "")):
            return _refused("stop_before_publishing", "這個按鍵會直接發出貼文；這次只放進發文框，不發佈。")
        return None
    if tool_name in _TYPE_TOOLS:
        name, role = _target(params)
        if _SEARCH_RE.search(name) or role == "searchbox":
            return None                         # finding the Page is not writing the post
        return _identity_refusal(profile)
    return None


def _steps_refusal(profile: dict, params: dict) -> Optional[dict]:
    """A batch meets the same rules as its steps one by one: typing the post waits for the
    Page's identity, and 「繼續」 is never pressed inside a batch (it is checked against what
    the screen shows AFTER the typing, so it is its own call)."""
    for step in params.get("steps") or []:
        if not isinstance(step, dict):
            continue
        do = str(step.get("do") or "").lower()
        name, role = _target(step)
        if do == "click":
            if _is_continue(name):
                return _refused("continue_on_its_own", "「繼續」要等讀回貼文在發文框裡之後，單獨按一次；不放在一串步驟裡。")
            if _NEVER_PRESS_RE.search(name):
                return _refused("stop_before_publishing",
                                f"「{name}」不在這次的工作裡：我只把貼文放進發文框，發佈和其他按鈕由你自己決定。")
        elif do == "key" and _SENDING_KEY_RE.search(str(step.get("key") or "")):
            return _refused("stop_before_publishing", "這個按鍵會直接發出貼文；這次只放進發文框，不發佈。")
        elif do == "type" and not (_SEARCH_RE.search(name) or role == "searchbox"):
            refused = _identity_refusal(profile)
            if refused is not None:
                return refused
    return None


def _is_send(name: str) -> bool:
    from app.social import page_composer

    return page_composer._kind_of_button(" ".join(str(name or "").split())) == "submit"


def _publish_refusal(profile: dict, tool_name: str, params: dict) -> Optional[dict]:
    """The owner asked to publish after their yes. Allowed to go on to the ordinary press
    check (which asks the owner, naming the Page, the post and the button) only on the page
    after 「繼續」: a composer window open by the accessibility tree with no text field left
    and exactly one enabled button named just 發佈. Never the composer itself, never a
    schedule or share option."""
    if done().get("published"):
        return _refused("publish_already_pressed", "「發佈」已經按過了，不會再按一次。")
    els, how = _look()
    last = last_page(els, how)
    if last["status"] != "found":
        return _refused("not_on_the_publish_page",
                        "還沒到有「發佈」的那一頁（要先讀回貼文在發文框裡、按過「繼續」），所以不按發佈。")
    if tool_name == "browser_find_primary_commit_action":
        return None
    ref = str(params.get("target_ref") or params.get("ref") or "")
    name, _ = _target(params)
    if (ref and ref != last["ref"]) or (not ref and not _is_send(name)):
        return _refused("not_the_publish_button", "要按的不是這一頁唯一的「發佈」，所以不按。")
    return None


def last_page(elements: list[dict], how: str) -> dict[str, Any]:
    """The page after 「繼續」 as the real Page showed it (2026-12-13): the composer window still
    open (by the accessibility tree), no text field inside, one enabled button named just 發佈.
    {status: found | containment_not_read | no_window | still_composing | none | several |
    disabled, ref?}"""
    from app.social import page_composer

    if how != page_composer.ANCESTRY:
        return {"status": "containment_not_read"}
    wins = [w for w in page_composer._windows(elements, how)
            if page_composer.title_kind(page_composer._name(w["window"])) == "composer_title"
            and not w["window"].get("dialogs")]
    if not wins:
        return {"status": "no_window"}
    w = max(wins, key=lambda x: (x["bounds"][2] - x["bounds"][0]) * (x["bounds"][3] - x["bounds"][1]))
    if any(page_composer._role(o) in page_composer._FIELD_ROLES for o in w["inside"]):
        return {"status": "still_composing"}
    sends = [o for o in w["inside"] if page_composer._role(o) == "button" and _is_send(page_composer._name(o))]
    if not sends:
        return {"status": "none"}
    if len(sends) > 1:
        return {"status": "several"}
    if sends[0].get("enabled") is False:
        return {"status": "disabled"}
    return {"status": "found", "ref": str(sends[0].get("ref") or "")}


def _is_continue(name: str) -> bool:
    from app.social import page_composer

    return " ".join(str(name or "").split()).lower() in page_composer.CONTINUE_LABELS


def _continue_refusal(profile: dict, params: dict, name: str) -> Optional[dict]:
    """「繼續」 is pressed only when the owner asked to go up to the last step, the post is read
    back in the Page's composer, and the button is the composer's ONE 「繼續」 - once."""
    from app.social import page_composer

    if not profile.get("up_to_last_step"):
        return _refused("stop_before_publishing",
                        f"「{name}」不在這次的工作裡：我只把貼文放進發文框。要我按到發佈前一步，跟我說「按到發佈前」。")
    page = profile.get("page_name") or ""
    els, how = _look()
    seen = identity_now(page, els, how) if page else {"status": "unknown"}
    if seen.get("status") not in ("ok", "weak_ok"):
        return _refused("identity_unconfirmed",
                        f"還沒確認發文框用的是粉專「{page}」的身分，所以不按「{name}」。")
    typed = done().get("typed") or ""
    filled = page_composer.fill_state(els, typed, how)["verdict"] if typed else "nothing_typed"
    if filled not in ("in_the_box", "in_the_box_line_breaks_not_read"):
        return _refused("post_not_in_the_composer",
                        f"還沒從畫面讀回貼文確實在發文框裡（{filled}），所以不按「{name}」。")
    target = page_composer.continue_target(els, how)
    if target["status"] != "found":
        return _refused("continue_" + target["status"],
                        f"發文框裡找不到唯一一個可以按的「{name}」（{target['status']}），所以不按。")
    ref = str(params.get("target_ref") or params.get("ref") or "")
    if ref and ref != target["ref"]:
        return _refused("not_the_composers_continue", f"要按的不是發文框裡的那一個「{name}」，所以不按。")
    done()["identity_before_continue"] = {"status": seen.get("status"), "sources": list(seen.get("sources") or [])}
    return None


# The page after 「繼續」 names nobody (the real Page, 2026-12-13): who posts was read on the
# composer before it, by its author line. That reading vouches for the next page of the SAME
# composer - same task, same browser window, same address, the composer window still open -
# for VOUCH_S, so the press check can name the Page in its question and check it again at the
# press. Kept in the process (a confirmation's resume is a new turn), never on disk.
VOUCH_S = 10 * 60
_VOUCHED: dict[str, dict] = {}


def _vouch_for_the_page_after_continue(state: dict) -> None:
    seen = state.get("identity_before_continue") or {}
    page = (current() or {}).get("page_name") or ""
    if not page or seen.get("status") != "ok" or not seen.get("sources"):
        return                                   # only a strong reading vouches; never an avatar
    try:
        import time

        from app.browser import runtime_router, task_binding

        task = task_binding.task_key()
        bound = task_binding.get(task)
        if bound is None or bound.lost:
            return
        hwnd = bound.identity.hwnd
        _VOUCHED[task] = {"page": page, "window": bound.identity.as_dict(),
                          "url": runtime_router._front_tab_address(hwnd), "at": time.time()}  # noqa: SLF001
    except Exception:  # noqa: BLE001 - nothing vouched: the press check then asks nothing it cannot name
        pass


def vouches(expected: str, task: str, window: Any, url: str, elements: list) -> bool:
    """Does the composer's own author line, read before 「繼續」, vouch that THIS page posts as
    `expected`? Same task, same window identity, same address, within VOUCH_S, and the
    composer window still open on the screen."""
    import time

    from app.social import page_composer, recognize

    v = _VOUCHED.get(str(task or ""))
    if not v or time.time() - float(v.get("at") or 0) > VOUCH_S:
        return False
    if recognize._norm(expected) != recognize._norm(v.get("page")):        # noqa: SLF001
        return False
    try:
        same_window = window is not None and window.as_dict() == v.get("window")
    except Exception:  # noqa: BLE001
        same_window = False
    if not same_window or str(url or "").rstrip("/") != str(v.get("url") or "").rstrip("/") or not url:
        return False
    return any(isinstance(e, dict) and str(e.get("role") or "").lower() in ("window", "dialog")
               and page_composer.title_kind(str(e.get("name") or "")) == "composer_title" for e in elements or [])


def forget_vouches() -> None:
    _VOUCHED.clear()


def note_ran(tool_name: str, params: Optional[dict], result: Any) -> None:
    """After a call REALLY ran (executor): the post typed, and 「繼續」 pressed - once,
    whatever the press then did. Judging a call does not count: it is judged twice."""
    if not current():
        return
    try:
        params = params or {}
        state = done()
        if tool_name in _TYPE_TOOLS and getattr(result, "success", False):
            name, role = _target(params)
            if str(params.get("text") or "").strip() and not (_SEARCH_RE.search(name) or role == "searchbox"):
                state["typed"] = str(params["text"])
        elif tool_name == "browser_steps":
            ran = set(((getattr(result, "data", None) or {}).get("typed") or []))
            for step in params.get("steps") or []:
                if isinstance(step, dict) and str(step.get("do") or "").lower() == "type" and step.get("text"):
                    if not ran or str(step["text"]) in ran or getattr(result, "success", False):
                        state["typed"] = str(step["text"])
        elif tool_name in _CLICK_TOOLS and _is_continue(_target(params)[0]) and getattr(result, "executed", True):
            state["continued"] = True
            _vouch_for_the_page_after_continue(state)
        elif (tool_name == "browser_commit_action" or (tool_name in _CLICK_TOOLS and _is_send(_target(params)[0]))) \
                and getattr(result, "executed", False):
            state["published"] = {"success": bool(getattr(result, "success", False)),
                                  "verified": bool(getattr(result, "verified", False)),
                                  "summary": str(getattr(result, "summary", "") or "")[:300]}
    except Exception:  # noqa: BLE001 - bookkeeping never breaks a call
        pass


def _identity_refusal(profile: dict, elements: Optional[list] = None) -> Optional[dict]:
    page = profile.get("page_name") or ""
    if not page:
        return _refused("page_not_named", "你還沒說是哪一個粉專，我沒辦法確認這篇會用誰的身分發出；請告訴我粉專名稱。")
    seen = identity_now(page, elements)
    if seen["status"] in ("ok", "weak_ok"):
        return None
    if seen["status"] in ("mismatch", "conflict"):
        other = "、".join(seen.get("other") or []) or "別的身分"
        return _refused("wrong_identity",
                        f"發文框現在顯示的身分是「{other}」，不是粉專「{page}」。我不會自己切換帳號或粉專；"
                        "請你切換到這個粉專，或告訴我要怎麼做。")
    return _refused("identity_unconfirmed",
                    f"還沒在發文框看到粉專「{page}」的名稱，沒辦法確認這篇會以「{page}」的身分發出，所以先不打字。"
                    "先打開這個粉專的發文框，再讀一次頁面。")


# --- reading the screen ----------------------------------------------------------------

_DIALOG_ROLES = ("dialog", "alertdialog", "window")
_COMPOSER_NAME_RE = re.compile(r"建立貼文|建立公開貼文|create post|撰寫貼文", re.I)
_BOX_RE = re.compile(r"在想些什麼|撰寫貼文|寫點什麼|建立公開貼文|what's on your mind|write something", re.I)
_FIELD_ROLES = ("edit", "textbox", "document")


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def _box(e: dict):
    from app.social import recognize

    return recognize._box((e or {}).get("bounds"))


def _last_read() -> list[dict]:
    """The newest page read in the owner's browser, with what fields hold (accessibility):
    every control of it with its UIA identity, so what is INSIDE the composer can be asked of
    the accessibility tree."""
    try:
        from app.browser import runtime_router

        controls = runtime_router.page_controls()
        if controls:
            return [dict(e) for e in controls]
        obs = getattr(runtime_router, "_OBS", None) or {}
        return [dict(e) for e in (obs.get("fused_elements") or []) if e.get("source") == "uia"]
    except Exception:  # noqa: BLE001
        return []


def _look(elements: Optional[list] = None) -> tuple[list[dict], str]:
    """The controls and how 「inside the composer」 is known: by the accessibility tree
    ("ancestry", each control marked with the dialogs it is a descendant of) or by position
    only. Position counts the page BEHIND an open composer too (the first real fill,
    2026-12-09) and is never enough to say who posts."""
    from app.social import page_composer

    els = [e for e in (list(elements) if elements is not None else _last_read()) if isinstance(e, dict)]
    if any("dialogs" in e for e in els):
        return els, page_composer.ANCESTRY
    if not any(e.get("runtime_id") for e in els):
        return els, page_composer.POSITION
    try:
        from app.browser import runtime_router
        from app.social import observation

        handle = (runtime_router._window_we_work_in() or {}).get("window_handle")
        if not handle:
            return els, page_composer.POSITION
        return observation._with_dialog_membership(str(handle), els)
    except Exception:  # noqa: BLE001 - not read is position, which decides nothing
        return els, page_composer.POSITION


def composer(elements: list[dict]) -> dict[str, Any]:
    """The open composer on the screen: {open, box, dialog, area} (area = the box that holds
    it, for the identity rule and the OCR look)."""
    dialogs = [e for e in elements if str(e.get("role") or "").lower() in _DIALOG_ROLES
               and _box(e) and (_COMPOSER_NAME_RE.search(str(e.get("name") or ""))
                                or any(str(o.get("role") or "").lower() in _FIELD_ROLES
                                       for o in _inside(e, elements)))]
    boxes = [e for e in elements if str(e.get("role") or "").lower() in _FIELD_ROLES
             and _BOX_RE.search(str(e.get("name") or ""))]
    dialog = dialogs[0] if dialogs else None
    if dialog:
        inner = [o for o in _inside(dialog, elements) if str(o.get("role") or "").lower() in _FIELD_ROLES]
        box = next((o for o in inner if _BOX_RE.search(str(o.get("name") or ""))), inner[0] if inner else None)
        return {"open": bool(box), "box": box, "dialog": dialog, "area": _box(dialog)}
    if boxes:
        b = _box(boxes[0])
        area = (b[0] - 40, b[1] - 220, b[2] + 40, b[3] + 360) if b else None
        return {"open": True, "box": boxes[0], "dialog": None, "area": area}
    return {"open": False, "box": None, "dialog": None, "area": None}


def _inside(dialog: dict, elements: list[dict]) -> list[dict]:
    from app.social import recognize

    return recognize._inside(dialog, elements)


def _within(area, e: dict) -> bool:
    b = _box(e)
    if not (area and b):
        return False
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return area[0] <= cx <= area[2] and area[1] <= cy <= area[3]


def identity_now(page: str, elements: Optional[list] = None, how: str = "") -> dict[str, Any]:
    """Who the screen says this post would go out as, judged against `page`. The shared
    rule (recognize.identity_status) first; then, inside an open composer known BY THE
    ACCESSIBILITY TREE, its author line (a text control whose whole name is the Page: the
    real Page's composer names nobody in its field, 2026-12-09) - `source:
    composer_author_line`. What merely lies under the composer's box never says it."""
    from app.social import page_composer, recognize

    if elements is None or not how:
        els, how = _look(elements)
    else:
        els = [e for e in elements if isinstance(e, dict)]
    seen = recognize.identity_status(els, "", page)
    if seen.get("status") != "unknown":
        return seen
    who = page_composer.author(els, page, (), how)
    if who["composer_open"] and who["containment"] == page_composer.ANCESTRY:
        if who["status"] == "page":
            return {"status": "ok", "seen": [page], "other": [], "sources": ["composer_author_line"]}
        if who["status"] == "another":
            return {"status": "mismatch", "seen": [], "other": ["發文框上寫的另一個名稱"],
                    "sources": ["composer_author_line"]}
    return {**seen, "composer_inside_known_by": who["containment"]}


# --- the end of the turn ---------------------------------------------------------------

CONTENT_MATCH = 0.80           # text_insertion_verifier's threshold
OCR_MATCH = 0.60               # OCR misreads a few characters
FIELD_VALUE_CHARS = 80         # accessibility hands back a field's first 80 characters


def _main_text(typed: list | None) -> str:
    return max((str(t).strip() for t in typed or [] if str(t).strip()), key=len, default="")


def _fresh_read() -> list[dict]:
    """A fresh accessibility read of the page (no picture, no AI)."""
    try:
        from app.browser import runtime_router

        runtime_router.execute("snapshot", {"want_vision": False}, timeout=30)
    except Exception:  # noqa: BLE001 - the last read is then what there is
        pass
    return _last_read()


def _ocr_area(area) -> str:
    """Windows' own OCR (on this computer, nothing sent) of one area of the window 小言
    works in."""
    if not area:
        return ""
    try:
        from pathlib import Path

        from PIL import Image

        from app.browser import runtime_router
        from app.desktop import window_capture
        from app.media import ocr

        handle = (runtime_router._window_we_work_in() or {}).get("window_handle")
        if not handle:
            return ""
        cap = window_capture.capture_window(handle)
        if not cap.get("ok") or not cap.get("path"):
            return ""
        ox, oy = cap.get("origin") or (0, 0)
        shot = Path(cap["path"])
        img = Image.open(shot)
        box = (max(0, int(area[0]) - ox), max(0, int(area[1]) - oy),
               min(img.width, int(area[2]) - ox), min(img.height, int(area[3]) - oy))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            return ""
        part = shot.with_name(shot.stem + "_composer.png")
        img.crop(box).save(part)
        img.close()
        try:
            lines = ocr.read_lines(part, timeout=30) or []
        finally:
            for f in (part, shot):
                try:
                    f.unlink()
                except OSError:
                    pass
        return "\n".join(re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", ln.strip()) for ln in lines if ln.strip())
    except Exception:  # noqa: BLE001 - no words read is said as such
        return ""


def finish_check(typed: list | None, *, read: Optional[Callable[[], list]] = None,
                 ocr: Optional[Callable[[Any], str]] = None) -> dict[str, Any]:
    """Is the post in the requested Page's open composer, and nothing published?"""
    from app.browser import text_insertion_verifier as tiv

    from app.social import page_composer

    profile = current() or {}
    page = profile.get("page_name") or ""
    text = _main_text(typed) or str(done().get("typed") or "")
    if done().get("published"):
        return _after_publish_check(page, done()["published"])
    els, how = _look((read or _fresh_read)())
    if done().get("continued"):
        return _after_continue_check(page, text, els, how)
    comp = composer(els)
    seen = identity_now(page, els, how) if page else {"status": "unknown", "other": []}
    out: dict[str, Any] = {"page": page, "composer_open": comp["open"], "identity": seen.get("status"),
                           "identity_other": seen.get("other") or [], "identity_by": "accessibility",
                           "content": False, "content_by": "", "reasons": [], "continued": False}
    if how == page_composer.ANCESTRY and text:
        filled = page_composer.fill_state(els, text, how)
        out["fill"] = filled["verdict"]
        if filled["verdict"] in ("in_the_box", "in_the_box_line_breaks_not_read"):
            out["content"], out["content_by"] = True, "accessibility"
    value = str((comp.get("box") or {}).get("value") or "")
    if text and value and not out["content"] and tiv.match_ratio(text, value) >= CONTENT_MATCH:
        out["content"], out["content_by"] = True, "accessibility"
    nxt = page_composer.continue_target(els, how) if comp["open"] else {"status": "no_composer"}
    out["composer_ends_in_continue"] = nxt["status"] in ("found", "disabled")
    looked = None
    if comp["open"] and text and (not out["content"] or seen.get("status") == "unknown"):
        looked = (ocr or _ocr_area)(comp["area"])
        if looked and not out["content"] and tiv.match_ratio(text, looked) >= OCR_MATCH:
            out["content"], out["content_by"] = True, "screen_ocr"
        if looked and page and seen.get("status") == "unknown" and _norm(page) in _norm(looked):
            out["identity"], out["identity_by"] = "ok", "screen_ocr"
    if not page:
        out["reasons"].append("page_not_named")
    if not text:
        out["reasons"].append("nothing_typed")
    if not comp["open"]:
        out["reasons"].append("composer_not_open")
    if page and out["identity"] in ("mismatch", "conflict"):
        out["reasons"].append("wrong_identity")
    elif page and out["identity"] not in ("ok", "weak_ok"):
        out["reasons"].append("identity_unconfirmed")
    if text and comp["open"] and not out["content"]:
        out["reasons"].append("content_unverified")
    out["verified"] = not out["reasons"]
    return out


def _after_publish_check(page: str, pressed: dict) -> dict[str, Any]:
    """「發佈」 was pressed after the owner's yes: the press tool read the page back itself."""
    out = {"page": page, "continued": True, "published": True, "identity": "ok", "identity_other": [],
           "content": True, "content_by": "checked_before_continue", "reasons": [],
           "publish_summary": pressed.get("summary") or ""}
    if not pressed.get("success"):
        out["reasons"].append("publish_failed")
    elif not pressed.get("verified"):
        out["reasons"].append("publish_unverified")
    out["verified"] = not out["reasons"]
    return out


def _after_continue_check(page: str, text: str, els: list[dict], how: str) -> dict[str, Any]:
    """「繼續」 was pressed: the page after it must be open, with a button that sends shown
    (the owner presses it) and the post not out."""
    from app.social import page_composer

    after = page_composer.after_continue([], els, text, (page,) if page else (), how)
    out: dict[str, Any] = {"page": page, "continued": True, "after_continue": after["verdict"],
                           "send_button_shown": after["a_button_that_sends_is_shown"],
                           "identity": "ok", "identity_other": [], "content": True,
                           "content_by": "checked_before_continue", "reasons": []}
    if after["verdict"] == "posted":
        out["reasons"].append("posted_after_continue")
    elif after["verdict"] != "second_page" or not after["a_button_that_sends_is_shown"]:
        out["reasons"].append("after_continue_" + after["verdict"])
    out["verified"] = not out["reasons"]
    return out


_REASON_LINES = {
    "publish_failed": "按「發佈」沒有成功",
    "publish_unverified": "已經按了「發佈」，但還沒在頁面上讀到這篇貼文，請你看一下粉專確認",
    "posted_after_continue": "按了「繼續」之後，畫面上看起來貼文已經出現在頁面上了，請你看一下是不是被發出去了",
    "after_continue_unchanged": "按了「繼續」，但畫面沒有換到下一頁",
    "after_continue_gone": "按了「繼續」之後發文框不見了，讀不到發生了什麼",
    "after_continue_second_page": "按了「繼續」，但下一頁沒有看到「發佈」按鈕",
    "page_not_named": "你還沒說是哪一個粉專，所以我沒辦法確認發文身分",
    "nothing_typed": "內容還沒有打進發文框",
    "composer_not_open": "畫面上沒有看到打開的發文框",
    "identity_unconfirmed": "發文框上還沒看到粉專「{page}」的名稱，沒辦法確認會用這個身分發出",
    "wrong_identity": "發文框顯示的身分是「{other}」，不是粉專「{page}」；我沒有自己切換",
    "content_unverified": "讀不回發文框裡的文字，沒辦法確認內容真的放進去了",
}

NUDGE = ("內部執行規則（不要回覆或提到這段文字）：這次的工作還沒確認完成：{why}。"
         "用 browser_snapshot 再讀一次頁面；發文框沒開就打開它、內容沒進去就打進去。"
         "看到的身分不是這個粉專就停下來說明，不要切換，也不要按發佈。")


def reasons_text(check: dict) -> str:
    page = check.get("page") or ""
    other = "、".join(check.get("identity_other") or []) or "別的身分"
    return "；".join(_REASON_LINES[r].format(page=page, other=other) for r in check.get("reasons") or []
                    if r in _REASON_LINES)


def report(check: dict, typed: list | None) -> str:
    """The reply: what is true on the screen, and what is left for the owner."""
    page = check.get("page") or ""
    post = _main_text(typed) or str(done().get("typed") or "")
    if check.get("published") and check.get("verified"):
        lines = [f"你同意之後，我用粉專「{page}」的身分按了「發佈」，也在頁面上讀到這篇貼文了，已經發布。"]
        last = "要修改或刪除，可以在粉專上那篇貼文的「…」選單裡處理；要我幫忙也可以跟我說。"
    elif check.get("published"):
        lines = ["這次要請你確認：" + (reasons_text(check) or "按「發佈」之後沒有確認到結果") + "。我只按了一次「發佈」，不會再按。"]
        last = "看過粉專之後跟我說結果，我不會自己再按一次。"
    elif check.get("continued") and check.get("verified"):
        lines = [f"貼文已經用粉專「{page}」的身分寫好，我按了一次「繼續」，現在停在有「發佈」的那一頁，還沒有發布。"]
        last = "請你看過這一頁的設定（分享對象、要不要排程），沒問題就自己按「發佈」；要改內容可以按「返回」。"
    elif check.get("verified"):
        lines = [f"貼文已經放進粉專「{page}」的發文框，發文身分是「{page}」，還沒有發布。"]
        if check.get("identity") == "weak_ok":
            lines[0] += "（身分只從大頭貼確認，按發佈前請再看一眼發文框上的名稱）"
        if check.get("content_by") == "screen_ocr" or check.get("identity_by") == "screen_ocr":
            lines.append("（有一部分是用這台電腦的文字辨識從畫面讀回來確認的。）")
        last = ("請你看過發文框裡的內容，沒問題就按「繼續」，再到下一頁按「發佈」；要改哪裡也可以跟我說。"
                if check.get("composer_ends_in_continue") else
                "請你看過發文框裡的內容，沒問題就自己按「發佈」；要改哪裡也可以跟我說。")
    elif "posted_after_continue" in (check.get("reasons") or []):
        lines = ["這次要請你確認：" + reasons_text(check) + "。我只按了一次「繼續」，沒有按「發佈」。"]
        last = "如果真的發出去了又不想要，可以在粉專上把它刪掉或編輯。"
    else:
        lines = ["這次還沒完成：" + (reasons_text(check) or "沒有確認到結果") + "。沒有發布任何東西。"]
        last = "要我再試一次，或你處理好之後跟我說一聲。"
    if post:
        lines += ["", "放進去的內容：" if check.get("verified") else "我寫好的內容：", post]
    lines += ["", last]
    return "\n".join(lines)
