"""Tying a destination to its page - the step between 「a name the owner typed」 and 「a page
小言 has looked at」 (2026-12-09).

A standing assignment made in the chat knows its destination only by name. Until it is
bound, nothing is opened for it: the drafts are prepared and the owner is told. Binding is:

  1. the owner gives the page's address (「綁定「好宅日常」的網址 http…」);
  2. 小言 LOOKS at that address in a window of its own, with its own browser profile -
     reading only, nothing typed or pressed, no picture to any model;
  3. the look must show: the page opened, no sign-in / verification / account warning on
     it, and the page itself names who posts there as this destination's identity (a strong
     sign - an avatar is not one);
  4. the owner is asked ONCE, with what was seen; only the owner's yes writes the binding.

What a binding is NOT:

  * It is not a permission to publish. Publishing has its own authorisation, its own scope
    and end date, and its own checks before every press.
  * A binding made on a LOCAL TEST PAGE is a binding to that test page. It says nothing
    about any real site: a real address is bound only by a record made for that very
    address (`destinations.binding_problem`), and in this phase a real address cannot be
    bound at all - who acts as a real Page has not been verified on a real screen yet.
  * Even a bound real destination is not published to: the visible publisher refuses every
    address that is not local, and a real destination is capped at 「the owner presses」.

Nothing here opens a real site.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

PROPOSAL_VALID_S = 300          # the owner's yes must follow the look it answers
REAL_SITES_OPEN = False         # binding a real address: not in this phase (see the module text)

_LOCK = threading.Lock()
_PROPOSED: dict[int, dict[str, Any]] = {}       # assignment id -> what the last look saw (memory only)


def forget_all() -> None:
    with _LOCK:
        _PROPOSED.clear()


def normal_address(url: str) -> str:
    """The address as a binding keeps and compares it: no query, no fragment, no trailing slash
    (a numeric page id in the query is the page, and stays)."""
    from app.social import observation_record

    ref = observation_record.page_ref(str(url or "").strip(), keep_address=True)
    if ref.get("address"):
        return str(ref["address"])
    from urllib.parse import urlsplit, urlunsplit

    try:
        p = urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.netloc:
        return ""
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", "", ""))


def _refuse(reason: str, message: str) -> dict[str, Any]:
    return {"ok": False, "reason": reason, "message": message}


def look(assignment: dict, url: str) -> dict[str, Any]:
    """Look at `url` for this assignment's destination. {ok, evidence} or {ok: False, reason,
    message}. Reading only."""
    from app.browser import job_window
    from app.social import account_guard, destinations, observation, observation_record
    from app.social import visible_publisher as vp

    spec = assignment.get("spec") or {}
    dest = dict(spec.get("destination") or {})
    name = str(dest.get("name") or assignment.get("title") or "")
    who = str(dest.get("identity") or dest.get("name") or "")
    platform = str(dest.get("platform") or spec.get("platform") or "")
    if spec.get("publisher") != "visible" or not dest:
        return _refuse("not_a_screen_destination", f"「{assignment.get('title')}」是模擬平台的任務，沒有頁面可以綁定。")
    address = normal_address(url)
    if not address:
        return _refuse("no_address", "這不是一個可以打開的網址。請給我這個頁面在瀏覽器網址列上的完整網址（http 開頭）。")
    local = destinations.is_local(address)
    ref = observation_record.page_ref(address, keep_address=True)
    if not local:
        if not ref.get("identifies_one_page"):
            return _refuse("address_names_no_page", "這個網址指不到單一一個頁面（像首頁或功能頁）。請給我粉專自己的網址。")
        if not REAL_SITES_OPEN:
            return _refuse("real_binding_not_open", (
                f"「{name}」的真實頁面現在還不能綁定：小言還沒有在真實畫面上驗證過怎麼認出粉專的發文身分，"
                "所以不會打開這個網址。綁定之前我仍然只準備草稿、通知你，不會發布。"))
    held = account_guard.paused(platform) if platform else None
    if held:
        return _refuse("platform_paused", (
            f"{account_guard.name_of(platform)} 的自動操作還在暫停中（{held.get('reason') or '帳號有狀況'}），"
            "先解除暫停再綁定。"))
    if not observation._visible_runtime():
        return _refuse("no_visible_browser", "現在沒有看得見的瀏覽器可以打開頁面核對，沒有綁定。")
    candidate = {**dest, "entry_url": address}
    with job_window.window(profile_dir=destinations.browser_profile(candidate)) as win:
        if not win.get("ok"):
            return _refuse("window_did_not_open", f"沒能開自己的瀏覽器視窗來核對（{win.get('reason')}），沒有綁定。")
        seen = vp.find_on_screen(candidate, "", window=win["handle"])
    if seen.get("seen") is None:
        wall = str(seen.get("wall") or "")
        if wall in account_guard.CHALLENGE_REASONS or wall == "account_warning":
            account_guard.pause_for_wall(platform, wall, str(seen.get("message") or "")[:80])
        return _refuse("page_needs_the_owner", f"看了一次這個頁面：{seen.get('message') or '頁面沒有打開'}。沒有綁定。")
    now, strength = str(seen.get("account_now") or ""), str(seen.get("account_now_strength") or "")
    if now == "another":
        return _refuse("another_identity", (
            f"看了一次這個頁面：上面的發文身分是「{seen.get('account_now_shown') or '別的帳號'}」，不是「{who}」。沒有綁定。"))
    if now != "same":
        return _refuse("identity_unreadable", f"看了一次這個頁面：讀不到發文身分，無法確認是「{who}」。沒有綁定。")
    if strength != "strong":
        return _refuse("avatar_only", (
            f"看了一次這個頁面：只看得到「{who}」的大頭貼，畫面沒有明確寫出發文身分。不能只憑大頭貼綁定。"))
    evidence = {"address": address, "address_kind": str(ref.get("kind") or ""), "local": bool(local),
                "platform": platform, "kind": str(dest.get("kind") or ""), "name": name, "identity": who,
                "identity_strength": "strong", "looked_at": time.time()}
    return {"ok": True, "evidence": evidence}


def question(evidence: dict) -> str:
    """The ONE question: what will be tied to what, what was seen, and what it does not allow."""
    where = "（這是本機的測試頁，不是真實的平台）" if evidence.get("local") else ""
    return (f"要把「{evidence['name']}」綁定到這個頁面嗎？{where}網址：{evidence['address']}。"
            "我剛剛只看了一次、沒有點任何東西：頁面打得開，沒有登入、驗證或帳號警告，"
            f"而且畫面明確寫出發文身分是「{evidence['identity']}」。"
            "綁定只代表「這個任務之後在這個頁面上操作」；要不要自動發布是另一個授權，每次發布前也還會再核對身分。")


def propose(assignment: dict, url: str) -> dict[str, Any]:
    """Look, and - when the look is good - keep what was seen for the owner's answer."""
    out = look(assignment, url)
    if not out.get("ok"):
        return out
    with _LOCK:
        _PROPOSED[int(assignment["id"])] = dict(out["evidence"])
    return {"ok": True, "needs_confirmation": True, "evidence": out["evidence"], "message": question(out["evidence"])}


def proposed(assignment_id: int) -> Optional[dict[str, Any]]:
    with _LOCK:
        ev = _PROPOSED.get(int(assignment_id))
    if not ev or time.time() - float(ev.get("looked_at") or 0) > PROPOSAL_VALID_S:
        return None
    return dict(ev)


def confirm(assignment: dict, url: str, *, by: str = "owner") -> dict[str, Any]:
    """The owner said yes to the question of the last look. Writes the binding - only for the
    address that look was made at, only while that look is fresh, and only while the
    destination is still the one that was looked at."""
    from app.assignments import engine, permissions, store

    aid = int(assignment["id"])
    ev = proposed(aid)
    if ev is None:
        return _refuse("no_fresh_look", "綁定前要先看過頁面、問過你一次。請再說一次「綁定…的網址…」。")
    if by != "owner":
        return _refuse("not_the_owner", "綁定只能由你本人確認。")
    if normal_address(url) != ev["address"]:
        return _refuse("address_differs", "你確認的網址和剛剛看的不是同一個，沒有綁定。")
    dest = dict((assignment.get("spec") or {}).get("destination") or {})
    same = (str(dest.get("name") or "") == ev["name"] and str(dest.get("kind") or "") == ev["kind"]
            and str(dest.get("platform") or "") == ev["platform"])
    if not same:
        return _refuse("destination_changed", "這個任務的目的地在看過之後改過了，沒有綁定。請再綁定一次。")
    record = {"at": time.time(), "by": "owner", "address": ev["address"], "address_kind": ev["address_kind"],
              "local": bool(ev["local"]), "platform": ev["platform"], "kind": ev["kind"], "name": ev["name"],
              "identity": ev["identity"], "identity_strength": ev["identity_strength"], "looked_at": ev["looked_at"]}
    spec = dict(assignment.get("spec") or {})
    spec["destination"] = {**dest, "entry_url": ev["address"], "bound": record}
    updated = engine.modify(aid, spec=spec)
    with _LOCK:
        _PROPOSED.pop(aid, None)
    where = "本機測試頁" if record["local"] else "頁面"
    store.note(aid, "bound", f"綁定到{where}：{record['address']}（畫面明確寫出發文身分「{record['identity']}」，由你確認）")
    try:
        permissions.note(aid, "bound", "destination", record["address"], source="owner")
    except Exception:  # noqa: BLE001 - the binding itself stands; the history line above says it too
        pass
    return {"ok": True, "assignment": updated, "binding": record}


def unbind(assignment: dict, *, why: str = "") -> Optional[dict]:
    """Take the binding away (the owner's word, or the destination was changed): the
    assignment goes back to preparing drafts only."""
    from app.assignments import store

    aid = int(assignment["id"])
    dest = dict((assignment.get("spec") or {}).get("destination") or {})
    if not dest.get("bound") and not dest.get("entry_url"):
        return None
    dest.pop("bound", None)
    dest.pop("entry_url", None)
    store.update(aid, spec={"destination": dest})          # one level is merged: the destination is replaced whole
    store.note(aid, "unbound", "解除綁定" + (f"：{why}" if why else ""))
    with _LOCK:
        _PROPOSED.pop(aid, None)
    return store.get(aid)
