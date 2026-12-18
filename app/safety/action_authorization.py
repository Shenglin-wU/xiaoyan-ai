"""What an outward browser action is authorized for, and the check right before it is pressed.

Before this (production window-selection audit, 2026-11-30, P0-1 / P0-2): a publish in the
owner's own Chrome was allowed by ONE boolean. Nothing in code looked at which account the
page was signed in to (the model was only told to look), a booked post pressed with nobody
there, and the owner's 「好」 was tied to no window, account or content.

Here an AUTHORIZATION is a record bound to
    platform · account · action · content (its hash) · the window's whole identity · scope
and it exists only because
    the owner answered a question that NAMED those things, or
    a job the owner booked runs and the account passes the unattended rule.
Right before the press everything is read again and compared (`revalidate`): the window is
still that window, the address is still that platform, the page still shows that account,
the content is still that content, the button is that button. One miss and nothing is
pressed. A website account is never taken from the browser profile or the address.

Pure decisions over what the caller read; the only state is the authorizations and the
accounts the owner confirmed. Nothing here reads a page or sends input.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

from app.browser.window_identity import WindowIdentity

PUBLISH, REPLY, UPLOAD, PRESS, LIKE = "publish", "reply", "upload", "press", "like"
ASK, GRANT, REFUSE = "ask", "grant", "refuse"

STRONG, WEAK, ATTESTED, LOCAL = "on_screen", "on_screen_weak", "owner_attested", "local_page"
# The page after a Facebook Page composer's 「繼續」 names nobody; the composer's own author line,
# read by the accessibility tree before 「繼續」 in the same window and tab, is what says who
# posts (app/social/composer_workflow.vouches). Enough for a question the owner answers and
# for the check again at the press - never for creating anything, never unattended.
COMPOSER_CHECKED = "composer_author_line"
# A site 小言 has no way to read an account from. Attended only, and the question says so.
UNVERIFIABLE = "site_without_account_check"
REPLY_LIST = "reply_list"

ATTENDED_TTL_S = 600.0            # the owner's yes to one press
UNATTENDED_TTL_S = 300.0          # a booked job's own grant, made right before its press
LIST_TTL_S = 1800.0               # an approved list of replies; an upload and its publish
CONFIRM_DAYS = 7                  # how long the owner's confirmation of an account stands
                                  # in for strong evidence when nobody is there
CONTEXT_FRESH_S = 300.0

_SETTING = "confirmed_accounts"
_DIRTY = {"store": False, "approved": False}   # a test wrote one: the next test starts without it
_LOCK = threading.RLock()
CLOCK = time.time

PLATFORM_HOSTS = {
    "facebook": ("facebook.com", "fb.com"),
    "threads": ("threads.net", "threads.com"),
    "instagram": ("instagram.com",),
    "x": ("x.com", "twitter.com"),
    "youtube": ("youtube.com",),
    "tiktok": ("tiktok.com",),
    "linkedin": ("linkedin.com",),
    "gmail": ("mail.google.com",),
}


# ---- where --------------------------------------------------------------------------------
def host_of(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    return (urlparse(u if "://" in u else "https://" + u).hostname or "").lower()


def is_local(url: str) -> bool:
    u = str(url or "").strip().lower()
    if u.startswith("file:"):
        return True
    host = host_of(u)
    return host in ("127.0.0.1", "localhost", "::1") or host.endswith(".localhost") or host.endswith(".test")


def platform_of(url: str) -> str:
    """The platform an address belongs to: a known name, 「local」 for a page on this
    computer, else the site's own registrable name; "" when the address is not a site."""
    if is_local(url):
        return "local"
    host = host_of(url)
    if not host or "." not in host:
        return ""
    for name, hosts in PLATFORM_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return name
    try:
        from app.browser import site_profiles

        return site_profiles.registrable(host) or host
    except Exception:  # noqa: BLE001
        return host


def is_account_platform(platform: str) -> bool:
    return platform in PLATFORM_HOSTS


def platform_name(platform: str) -> str:
    if platform == "local":
        return "這台電腦上的頁面"
    try:
        from app.agent import site_catalog

        return site_catalog.platform_name(platform, platform) or platform
    except Exception:  # noqa: BLE001
        return platform


# ---- the accounts the owner confirmed -----------------------------------------------------
def _store() -> dict:
    try:
        from app.db import database

        value = database.get_setting(_SETTING, None)
        return value if isinstance(value, dict) else {}
    except Exception:  # noqa: BLE001 - no store is 「none confirmed」
        return {}


def confirmed(platform: str) -> list[dict]:
    return [dict(a) for a in (_store().get(platform) or []) if isinstance(a, dict) and a.get("name")]


def confirm(platform: str, name: str, *, kind: str = "person", source: str = "owner",
            profile_key: str = "", profile_kind: str = "") -> dict:
    """The owner said (or answered a question that named it): this is my account there.

    `profile_key` binds the account the owner confirmed to what the platform itself showed as
    that signed-in account's own profile (2026-12-05) - a KEYED HASH, never the address. Two
    accounts with the same display name are then two records; a record bound that way is never
    replaced by one the owner only named."""
    from app.db import database

    name = " ".join(str(name or "").split())[:80]
    if not platform or not name:
        raise ValueError("platform and name are needed")
    with _LOCK:
        store = _store()
        rows = [a for a in (store.get(platform) or []) if isinstance(a, dict)]
        if profile_key:
            # The same profile again replaces itself; a same-name record WITHOUT a profile (the
            # owner named it before profiles were read) is this one, now bound.
            rows = [a for a in rows if a.get("profile_key") != profile_key
                    and not (not a.get("profile_key") and _norm(a.get("name")) == _norm(name))]
        else:
            if any(a.get("profile_key") and _norm(a.get("name")) == _norm(name) for a in rows):
                # Already confirmed WITH its profile: a name alone adds nothing and must not
                # stand beside it as a second, weaker 「same」 account.
                return next(dict(a) for a in rows if a.get("profile_key") and _norm(a.get("name")) == _norm(name))
            rows = [a for a in rows if _norm(a.get("name")) != _norm(name)]
        entry = {"name": name, "kind": kind if kind in ("person", "page") else "person",
                 "at": float(CLOCK()), "source": source}
        if profile_key:
            entry.update(profile_key=str(profile_key), profile_kind=str(profile_kind or ""))
        store[platform] = (rows + [entry])[-10:]
        database.set_setting(_SETTING, store)
        _DIRTY["store"] = True
        return entry


def forget_account(platform: str, name: str = "") -> int:
    from app.db import database

    with _LOCK:
        store = _store()
        rows = list(store.get(platform) or [])
        kept = [a for a in rows if name and _norm(a.get("name")) != _norm(name)]
        store[platform] = kept
        database.set_setting(_SETTING, store)
        return len(rows) - len(kept)


def bound_to_profile(platform: str) -> bool:
    """A person account confirmed here was bound to its profile: from then on a name on the
    screen alone never confirms it again."""
    return any(a.get("profile_key") and (a.get("kind") or "person") == "person" for a in confirmed(platform))


def listed_for_owner(platform: str = "") -> list[dict]:
    """What the owner may see of the accounts they confirmed: platform, name, kind, when, and
    whether it is bound to a profile - never the key."""
    store = _store()
    out = []
    for p in ([platform] if platform else sorted(store)):
        for a in confirmed(p):
            out.append({"platform": p, "name": a["name"], "kind": a.get("kind") or "person",
                        "at": a.get("at"), "bound_to_profile": bool(a.get("profile_key"))})
    return out


# ---- the signed-in account's own profile, as a keyed hash -----------------------------------
def profile_key(platform: str, kind: str, value: str) -> str:
    """A keyed hash of the profile the platform opened as the signed-in account's own (its
    numeric id or its username). The key is this install's own secret in the secure store, so
    the record says nothing outside this computer; the address itself is never kept."""
    import hmac

    value = str(value or "").strip().casefold()
    if not (platform and kind and value):
        return ""
    from app.security import keystore

    base = hmac.new(keystore.get_or_create_app_secret().encode("utf-8"), b"account-profile-key",
                    hashlib.sha256).digest()
    return "p1:" + hmac.new(base, f"{platform}|{kind}|{value}".encode("utf-8"), hashlib.sha256).hexdigest()[:40]


# What the account check just read off the screen, for the owner to confirm ONCE. In memory
# only, per conversation and platform, for a short while; it is what the first confirmation
# binds to (never a name the model types on its own).
CANDIDATE_TTL_S = 900.0
_CANDIDATES: dict[tuple[str, str], dict] = {}


def note_candidate(task: str, platform: str, name: str, key: str, kind: str) -> None:
    with _LOCK:
        if name and key:
            _CANDIDATES[(str(task or ""), platform)] = {"name": " ".join(str(name).split()), "key": key,
                                                        "kind": kind, "at": float(CLOCK())}
        else:
            _CANDIDATES.pop((str(task or ""), platform), None)


def candidate(task: str, platform: str, name: str = "") -> Optional[dict]:
    """The account the screen showed in this conversation a moment ago (and, when a name is
    given, only if it is that one)."""
    with _LOCK:
        c = _CANDIDATES.get((str(task or ""), platform))
    if not c or float(CLOCK()) - float(c["at"]) > CANDIDATE_TTL_S:
        return None
    if name and _norm(name) != _norm(c["name"]):
        return None
    return dict(c)


def confirmed_recently(platform: str, name: str, days: float = CONFIRM_DAYS) -> bool:
    for a in confirmed(platform):
        if _norm(a.get("name")) == _norm(name):
            return float(CLOCK()) - float(a.get("at") or 0) <= days * 86400.0
    return False


def _norm(text: Any) -> str:
    return "".join(str(text or "").split()).casefold()


# The page each conversation's post was asked to go out as, named on an EARLIER turn
# (「在粉專「X」寫一篇」, then 「發布」). Set by the router at the start of every request from
# the conversation's Task State; the owner's words on THIS turn still come first.
_REQUESTED_PAGE: dict[str, dict] = {}


def note_requested_page(task: str, page: Optional[dict]) -> None:
    with _LOCK:
        if isinstance(page, dict) and str(page.get("name") or "").strip():
            _REQUESTED_PAGE[str(task or "")] = {"platform": str(page.get("platform") or ""),
                                                "name": str(page["name"]).strip()}
        else:
            _REQUESTED_PAGE.pop(str(task or ""), None)


def requested_page(task: str, platform: str = "") -> str:
    with _LOCK:
        page = _REQUESTED_PAGE.get(str(task or "")) or {}
    want = str(page.get("platform") or "")
    if want and platform and want != platform:
        return ""
    return str(page.get("name") or "")


def intended_account(platform: str, owner_text: str = "", explicit: Optional[dict] = None) -> dict:
    """Which account this action is meant for: {name, kind, why}. name "" = not known.

    A page the owner named is that page. Otherwise the ONE personal account the owner
    confirmed for the platform. Two confirmed accounts and nothing said: not known."""
    if isinstance(explicit, dict) and str(explicit.get("name") or "").strip():
        return {"name": str(explicit["name"]).strip(), "kind": str(explicit.get("kind") or "person"),
                "why": "named"}
    booked = BOOKED_ACCOUNT_RE.search(owner_text or "")
    if booked:
        # A booked post carries the account its booking question named.
        return {"name": booked.group(1).strip(), "kind": "person", "why": "booked"}
    try:
        from app.social import identity

        who = identity.post_as(owner_text or "")
        if who.get("as") == identity.PAGE:
            name = str(who.get("name") or "").strip()
            if not name:
                pages = identity.known_pages(platform)
                name = pages[0] if len(pages) == 1 else ""
            return {"name": name, "kind": "page", "why": "page_named" if name else "which_page"}
    except Exception:  # noqa: BLE001
        pass
    people = [a for a in confirmed(platform) if a.get("kind") != "page"]
    if len(people) == 1:
        return {"name": str(people[0]["name"]), "kind": "person", "why": "confirmed"}
    return {"name": "", "kind": "person", "why": "which_account" if people else "no_confirmed_account"}


# ---- reading the account off the page -----------------------------------------------------
_NAMED_ROLES = ("button", "link", "image", "img", "menuitem", "tab", "listitem", "text")
_READ_BY_THEIR_OWN_SIGNS = ("facebook", "instagram", "threads")


BOOKED_ACCOUNT_RE = __import__("re").compile(r"發文帳號[:：]\s*「([^」\n]{1,80})」")
_MAIL_RE = __import__("re").compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def account_status(elements: list[dict], text: str, expected: str = "", aliases=(), *,
                   platform: str = "", title: str = "") -> dict[str, Any]:
    """Who the page says is signed in, against who it should be.
    status: ok | weak_ok | mismatch | conflict | unknown | seen (no expectation, one account
    named). `strength` strong / weak / none."""
    from app.social import recognize

    els = [e for e in elements or [] if isinstance(e, dict)]
    if platform == "gmail":
        # Gmail writes the mailbox's address into the tab's own title.
        shown = sorted({m.casefold() for m in _MAIL_RE.findall(title or "")})
        if shown:
            want = [n.casefold() for n in [expected, *aliases] if n]
            if len(shown) > 1:
                status = "conflict"
            elif not want:
                status = "seen"
            else:
                status = "ok" if shown[0] in want else "mismatch"
            return {"status": status, "seen": shown, "other": [] if status in ("ok", "seen") else shown,
                    "sources": ["title"], "strength": "strong" if status in ("ok", "seen") else "none"}
    out = dict(recognize.identity_status(els, text or "", expected, tuple(aliases or ())))
    status = out.get("status")
    if status == "unknown" and expected and platform not in _READ_BY_THEIR_OWN_SIGNS:
        # A platform whose own identity signs are not known here: the expected name on a
        # control of the page is weak evidence. (On the social platforms a name is on every
        # post of that account in anyone's feed - only their own signs count there.)
        want = _norm(expected)
        if len(want) >= 2 and any(
                want in _norm(e.get("name") or e.get("label"))
                and str(e.get("role") or "").lower() in _NAMED_ROLES for e in els):
            out["status"], out["seen"] = "weak_ok", [expected]
            status = "weak_ok"
    out["strength"] = "strong" if status in ("ok", "seen") else "weak" if status == "weak_ok" else "none"
    return out


# ---- content ------------------------------------------------------------------------------
_FIELD_ROLES = ("edit", "textbox", "document", "combobox")


def digest(text: Any) -> str:
    return hashlib.sha256("".join(str(text or "").split()).encode("utf-8")).hexdigest()


def content_of(elements: list[dict], given: str = "") -> tuple[str, bool]:
    """(the text about to go out, whether it was read off a field of the page)."""
    fields = [str(e.get("value") or "") for e in elements or []
              if isinstance(e, dict) and str(e.get("role") or "").lower() in _FIELD_ROLES
              and str(e.get("value") or "").strip()]
    if fields:
        want = "".join(str(given or "").split())
        if want:
            held = [v for v in fields if want in "".join(v.split())]
            if held:
                return max(held, key=len), True
        return max(fields, key=len), True
    return str(given or ""), False


_AUDIENCE_RE = __import__("re").compile(
    r"(?:分享對象|觀看對象|發佈對象|發布對象|對象|誰可以看到|瀏覽權限|隱私設定|audience|who can see|visibility)\s*[:：]",
    __import__("re").I)


# Checkboxes, radio buttons and switches: WHO sees a post and WHERE ELSE it goes are often
# one of these, and their state was in no authorization - the same page with 「私人」 changed
# to 「公開」 and 「同時分享到 Instagram」 ticked had the same hash (P0c T6, B18 / B19).
_TOGGLE_ROLES = ("checkbox", "radio", "radiobutton", "switch", "menuitemcheckbox", "menuitemradio")
ON, OFF, UNKNOWN = "on", "off", "unknown"
_SCOPE_RE = __import__("re").compile(
    r"公開|私人|私密|隱私|朋友|好友|摯友|所有人|任何人|只限|僅限|本人|自己|粉絲|追蹤者|訂閱者|會員|對象|誰可以|可見|"
    r"瀏覽權限|同時|也發|也分享|分享到|發佈到|發布到|張貼到|轉貼|限時動態|動態消息|社團|粉絲專頁|排定|排程|定時|"
    r"兒童|限制級|付費|合作|public|private|unlisted|friends|everyone|anyone|only me|audience|visib|"
    r"share to|also (?:post|share)|cross-?post|schedule|story|stories", __import__("re").I)
_SELECTED_SHOWN = 6


def is_toggle(element: Any) -> bool:
    return isinstance(element, dict) and (
        str(element.get("role") or "").lower() in _TOGGLE_ROLES or "checked" in element)


def toggles_of(elements: list[dict]) -> list[tuple[str, str]]:
    """Every checkbox / radio button / switch of the page: (name, on | off | unknown), in a
    fixed order. One with the same name twice is there twice."""
    out = []
    for e in elements or []:
        if not is_toggle(e):
            continue
        state = e.get("checked")
        out.append((" ".join(str(e.get("name") or "").split()),
                    ON if state is True else OFF if state is False else UNKNOWN))
    return sorted(out)


def scope_unreadable(elements: list[dict]) -> list[str]:
    """Names of the toggles that say who sees it or where else it goes, whose state could
    not be read: nothing is published on a page like that (P0c T6.5)."""
    return [n for n, state in toggles_of(elements) if state == UNKNOWN and n and _SCOPE_RE.search(n)]


def fields_of(elements: list[dict]) -> list[tuple[str, str]]:
    """Every field of the page that holds something, and every control that says who will
    see it: (name, value), in a fixed order. What an authorization to publish covers - a
    title, a description, a link or an audience changed after the yes is another post."""
    out = []
    for e in elements or []:
        if not isinstance(e, dict):
            continue
        role, name = str(e.get("role") or "").lower(), " ".join(str(e.get("name") or "").split())
        value = "".join(str(e.get("value") or "").split())
        if role in _FIELD_ROLES and value:
            out.append((name, value))
        elif name and _AUDIENCE_RE.search(name):
            out.append(("audience", name))
    return sorted(set(out))


def fields_digest(elements: list[dict]) -> str:
    found = fields_of(elements)
    toggles = toggles_of(elements)
    if toggles:
        # A page with none hashes exactly as before (P0c T6.6).
        found = found + [("toggles", repr(toggles))]
    chosen = selections_of(elements)
    if chosen:
        # What a type-ahead holds after a choice (Facebook's 「類別」): a token with its own
        # remove button, not a field value. A page with none hashes exactly as before.
        found = found + [("selected", repr(chosen))]
    return hashlib.sha256(repr(found).encode("utf-8")).hexdigest() if found else ""


# ---- creating a Page / group / event (2026-12-04) ------------------------------------------
# A choice made in a type-ahead shows as a token the owner can remove: 「移除運動和休閒」. That
# token, not the words typed to search, is what was chosen.
_CHIP_RE = __import__("re").compile(r"^\s*(?:移除|刪除|取消選取|remove|delete|clear)\s*[「『\"]?(.{1,40}?)[」』\"]?\s*$",
                                    __import__("re").I)
_CHIP_ROLES = ("button", "listitem", "option")
_REQUIRED_RE = __import__("re").compile(r"必填|required|\*\s*$|＊", __import__("re").I)
_TYPE_AHEAD_RE = __import__("re").compile(r"類別|分類|category", __import__("re").I)
_NAME_FIELD_RE = __import__("re").compile(r"名稱|name", __import__("re").I)


def selections_of(elements: list[dict]) -> list[str]:
    """The values a type-ahead holds as chosen tokens, in a fixed order."""
    out = []
    for e in elements or []:
        if not isinstance(e, dict) or str(e.get("role") or "").lower() not in _CHIP_ROLES:
            continue
        m = _CHIP_RE.match(" ".join(str(e.get("name") or "").split()))
        if m and m.group(1).strip():
            out.append(m.group(1).strip())
    return sorted(set(out))


def creation_problem(elements: list[dict], platform: str, account: str = "") -> Optional[tuple[str, str]]:
    """Why a creating press cannot be approved as it stands, or None. Everything it would
    create must be readable: every required field filled, a type-ahead (a category) holding a
    CHOSEN value - not only the words typed to search - and no Page of that name already
    known to belong to the account creating it (`account`, named by the page itself). Another
    account's Page of the same name does not stop it (Facebook allows that, and it is not this
    account's); with no account named, every list kept is checked (the cautious side)."""
    els = [e for e in elements or [] if isinstance(e, dict)]
    chosen = selections_of(els)
    for e in els:
        role, name = str(e.get("role") or "").lower(), " ".join(str(e.get("name") or "").split())
        value = "".join(str(e.get("value") or "").split())
        type_ahead = role == "combobox" or bool(e.get("suggests")) or (role in _FIELD_ROLES and _TYPE_AHEAD_RE.search(name))
        if type_ahead and not chosen:
            what = name or "選單欄位"
            return ("selection_unverified",
                    f"「{what}」看不出有從選單選定的項目（只讀得到打進去的字，或什麼都沒有），"
                    "沒辦法確認要建立的是什麼類別，所以我沒有按。請先從選單選好，或這一步由你自己按。")
        if role in _FIELD_ROLES and _REQUIRED_RE.search(name) and not value and not type_ahead:
            return ("required_field_empty",
                    f"必填的「{name}」是空的，沒辦法確認要建立的內容，所以我沒有按。")
    try:
        from app.social import identity

        names = ["".join(str(e.get("value") or "").split()).casefold() for e in els
                 if str(e.get("role") or "").lower() in _FIELD_ROLES and _NAME_FIELD_RE.search(str(e.get("name") or ""))
                 and str(e.get("value") or "").strip()]
        known = {"".join(str(p).split()).casefold() for p in (identity.known_pages(platform, account) if str(account or "").strip()
                                                                   else identity.known_pages(platform, every=True))}
        same = [n for n in names if n in known]
    except Exception:  # noqa: BLE001 - the owner's known Pages unreadable: no duplicate claim
        same = []
    if same:
        return ("page_already_exists",
                "你已經有一個同名的粉絲專頁（在你管理的專頁清單裡），我不會再建立一個重複的。")
    return None


# Text (and files) the owner approved word for word for an unattended job: kept by hash, used once.
_APPROVED = "approved_content"
APPROVED_DAYS = 45


def _approved() -> list[dict]:
    try:
        from app.db import database

        rows = database.get_setting(_APPROVED, None)
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    except Exception:  # noqa: BLE001
        return []


def approve_content(platform: str, text: str = "", *, account: str = "", file_path: str = "",
                    source: str = "booking") -> str:
    """The owner said yes to a question that showed THIS text (or named this file) for an
    unattended post: its hash, for one use. Returns the hash ("" when there was nothing)."""
    from app.db import database

    key = file_fingerprint(file_path) if file_path else (digest(text) if str(text or "").strip() else "")
    if not platform or not key:
        return ""
    now = float(CLOCK())
    with _LOCK:
        rows = [r for r in _approved() if now - float(r.get("at") or 0) <= APPROVED_DAYS * 86400.0]
        rows.append({"platform": platform, "hash": key, "account": account, "at": now, "source": source,
                     "kind": "file" if file_path else "text"})
        database.set_setting(_APPROVED, rows[-300:])
        _DIRTY["approved"] = True
    return key


def content_approved(platform: str, content_hash: str) -> bool:
    now = float(CLOCK())
    return bool(content_hash) and any(
        r.get("platform") == platform and r.get("hash") == content_hash and not r.get("used")
        and now - float(r.get("at") or 0) <= APPROVED_DAYS * 86400.0 for r in _approved())


def consume_content(platform: str, content_hash: str) -> bool:
    """That approval was used: one attempt, whatever came of it (P0b S5.12)."""
    from app.db import database

    with _LOCK:
        rows, used = _approved(), False
        for r in rows:
            if not used and r.get("platform") == platform and r.get("hash") == content_hash and not r.get("used"):
                r["used"] = float(CLOCK())
                used = True
        if used:
            database.set_setting(_APPROVED, rows)
        return used


def file_fingerprint(path: str) -> str:
    """A file's size, time and the first and last megabyte: which file, without reading a
    whole video."""
    try:
        st = os.stat(path)
        h = hashlib.sha256(f"{st.st_size}:{int(st.st_mtime)}".encode())
        with open(path, "rb") as fh:
            h.update(fh.read(1 << 20))
            if st.st_size > (2 << 20):
                fh.seek(-(1 << 20), os.SEEK_END)
                h.update(fh.read(1 << 20))
        return h.hexdigest()
    except OSError:
        return ""


def _preview(text: str, n: int = 40) -> str:
    body = " ".join(str(text or "").split())
    return body[:n] + ("…" if len(body) > n else "")


# ---- what the caller read -----------------------------------------------------------------
@dataclass
class Context:
    task: str
    window: Optional[WindowIdentity]
    url: str = ""
    elements: list = field(default_factory=list)
    text: str = ""
    inputs: int = 0
    typed: str = ""
    title: str = ""
    at: float = field(default_factory=lambda: float(CLOCK()))

    @property
    def platform(self) -> str:
        return platform_of(self.url)

    def account(self, expected: str = "") -> dict[str, Any]:
        out = account_status(self.elements, self.text, expected, platform=self.platform, title=self.title)
        if out.get("status") == "unknown" and expected:
            try:
                from app.social import composer_workflow

                if composer_workflow.vouches(expected, self.task, self.window, self.url, self.elements):
                    return {"status": "ok", "seen": [expected], "other": [], "sources": [COMPOSER_CHECKED],
                            "strength": "strong"}
            except Exception:  # noqa: BLE001 - nothing vouched: the page alone decides
                pass
        return out


@dataclass
class Authorization:
    id: str
    task: str
    platform: str
    account: str
    basis: str
    action: str
    content_hash: str
    content_readable: bool
    window: dict
    scope: str
    source: str
    button: str = ""
    inputs: int = 0
    expires_at: float = 0.0
    uses_left: int = 1
    void_on_input: bool = True
    texts: dict = field(default_factory=dict)       # reply lists: {content hash: uses left}
    like: bool = False
    preview: str = ""
    voided: str = ""
    fields_hash: str = ""                           # every field of the page (publish / press)
    likes_left: int = 0                             # a reply list that included likes: one per reply

    def public(self) -> dict:
        return {"id": self.id, "platform": self.platform, "account": self.account, "basis": self.basis,
                "action": self.action, "scope": self.scope, "source": self.source, "button": self.button,
                "content_hash": self.content_hash, "window": dict(self.window), "uses_left": self.uses_left,
                "expires_at": self.expires_at, "voided": self.voided}


_GRANTED: dict[str, list[Authorization]] = {}


def _refuse(reason: str, message: str, **extra) -> dict:
    return {"state": REFUSE, "ok": False, "reason": reason, "message": message, **extra}


_BASIS_NOTE = {
    UNVERIFIABLE: "（這個網站我沒辦法確認登入的是哪個帳號，請你自己確認）",
    STRONG: "（畫面上顯示的發文帳號）",
    COMPOSER_CHECKED: "（按「繼續」之前在發文框上看到的發文身分）",
    WEAK: "（畫面上只看到這個帳號的大頭貼或名稱，沒有明確寫出發文帳號）",
    ATTESTED: "（畫面上看不到帳號名稱：請你看一眼，確認這個視窗登入的是它）",
    LOCAL: "",
}
_ACTION_WORD = {PUBLISH: "發出這篇", REPLY: "送出回覆", UPLOAD: "上傳檔案", PRESS: "按下按鈕", LIKE: "按讚"}


def _account_for(ctx: Context, *, attended: bool, expected: dict, owner_named_account: bool = False) -> dict:
    """{ok, account, basis} or a refusal. The one rule for which account an action may go
    out as (criteria R3 / R6)."""
    platform = ctx.platform
    name = platform_name(platform)
    if platform == "local":
        return {"ok": True, "account": "", "basis": LOCAL}
    want = str(expected.get("name") or "")
    if not want and not is_account_platform(platform):
        # A site with no account model here (a form, a forum): nothing to read an account
        # from. With the owner there the question says so; with nobody there, nothing goes out.
        if attended:
            return {"ok": True, "account": "", "basis": UNVERIFIABLE}
        return _refuse("account_not_verified",
                       f"我沒辦法確認 {name} 上登入的是哪個帳號，沒人在場時不會自己送出。")
    seen = ctx.account(want)
    status = seen.get("status")
    if status == "conflict":
        return _refuse("account_conflict",
                       f"畫面上同時出現不只一個帳號（{'、'.join(str(s) for s in (seen.get('seen') or [])[:3])}），"
                       "看不出會用哪一個送出，我沒有按。")
    if want:
        if status == "mismatch":
            other = "、".join(str(s) for s in (seen.get("other") or [])[:2])
            return _refuse("wrong_account",
                           f"畫面上的帳號是「{other}」，不是要用的「{want}」，我沒有按。"
                           "請先在平台上切換到正確的帳號，或告訴我這次要用哪一個。")
        if status == "ok":
            if COMPOSER_CHECKED in (seen.get("sources") or []):
                if not attended:
                    return _refuse("account_not_verified",
                                   f"這一頁沒有寫出發文身分，只有前一頁的發文框寫著「{want}」；沒人在場時不會自己送出。")
                return {"ok": True, "account": want, "basis": COMPOSER_CHECKED}
            return {"ok": True, "account": want, "basis": STRONG}
        if status == "weak_ok":
            # An avatar or a name on the page is on every post of that account in anyone's
            # feed: with the owner there the question says so; with nobody there it is not
            # evidence enough, however lately the owner confirmed the account (P0b, B10).
            if attended:
                return {"ok": True, "account": want, "basis": WEAK}
            return _refuse("account_not_verified",
                           f"畫面上只看得到「{want}」的大頭貼或名稱，沒有明確寫出發文帳號。"
                           "沒人在場時這不夠當作帳號的證據，所以沒有自動送出；你在場時再發。")
        # Nothing on the page says who is signed in. What the owner said names who it
        # SHOULD be; it is never evidence of who it is (P0b, B11) - attended or not.
        return _refuse("account_not_verified",
                       f"畫面上看不出現在登入的是哪個帳號，沒辦法確認是「{want}」，所以我沒有按。"
                       "請換到看得到帳號的頁面，或這次由你自己按。")
    # no account is expected
    if status == "seen" and len(seen.get("seen") or []) == 1 and attended:
        return {"ok": True, "account": str(seen["seen"][0]), "basis": STRONG, "first_seen": True}
    why = expected.get("why")
    if why == "which_page":
        return _refuse("account_not_named", "這篇要用粉絲專頁發，但還不知道是哪一個專頁；請告訴我專頁名稱。")
    if why == "which_account":
        names = "、".join(str(a["name"]) for a in confirmed(platform))
        return _refuse("account_not_named", f"你在 {name} 確認過不只一個帳號（{names}），這次要用哪一個？")
    if not attended:
        return _refuse("account_not_verified",
                       f"還沒有確認過你在 {name} 的帳號，沒人在場時我不會自己發。"
                       f"你在場時發一次，或跟我說「我的 {name} 帳號是○○」，之後排程才會自動發。")
    return _refuse("account_not_named",
                   f"畫面上看不出是用哪個帳號，我也還不知道你在 {name} 的帳號名稱，所以沒有按。"
                   f"請告訴我帳號名稱（例如「我的 {name} 帳號是○○」），或這次由你自己按。")


def decide(ctx: Optional[Context], action: str, *, attended: bool, owner_text: str = "",
           expected: Optional[dict] = None, button: str = "", content: str = "",
           file_path: str = "", scope: str = "single", standing: str = "") -> dict:
    """ask (a question that names everything) | grant (unattended, everything verified) |
    refuse. Never a question that leaves the account, the content or the target unnamed."""
    if ctx is None or ctx.window is None:
        return _refuse("no_bound_window", "還沒有在瀏覽器裡讀過要操作的頁面，沒辦法確認要在哪個視窗、用哪個帳號做這件事。")
    if not ctx.window.complete:
        return _refuse("window_identity_unverifiable",
                       "讀不到這個瀏覽器視窗的完整身分（程序資訊讀不到），我不會在無法確認的視窗上做對外的動作。")
    platform = ctx.platform
    if not platform:
        return _refuse("platform_unknown", "讀不到這個分頁的網址，沒辦法確認是在哪個網站上，所以沒有按。")
    intended = intended_account(platform, owner_text, expected)
    asked_page = "" if (expected and expected.get("name")) else requested_page(ctx.task, platform)
    if asked_page and intended.get("kind") != "page":
        # The post was asked for as a Page on an earlier turn: it never goes out as the
        # person because this turn's 「發布」 named nobody.
        intended = {"name": asked_page, "kind": "page", "why": "page_named_earlier"}
    who = _account_for(ctx, attended=attended, expected=intended,
                       owner_named_account=bool(expected and expected.get("named_by_owner")))
    if not who.get("ok"):
        return who
    if action == UPLOAD:
        body, readable = os.path.basename(file_path or ""), False
        content_hash = file_fingerprint(file_path)
        if not content_hash:
            return _refuse("file_unreadable", "讀不到要上傳的檔案，沒有上傳。")
    else:
        body, readable = content_of(ctx.elements, content)
        content_hash = digest(body)
    if action in (PUBLISH, PRESS):
        unread = scope_unreadable(ctx.elements)
        if unread:
            return _refuse("publish_scope_unreadable",
                           f"頁面上「{unread[0]}」這個選項現在有沒有選取，我讀不到"
                           + (f"（還有 {len(unread) - 1} 個也是）" if len(unread) > 1 else "")
                           + "。這關係到誰看得到、會發到哪裡，所以我沒有問你、也沒有按；這一步請你自己按。")
    if not attended:
        # Nobody is there to read a question: only what the owner approved word for word
        # when they booked it goes out, once (P0b S7). Content written at run time is a draft.
        if action == REPLY or not content_hash or (action != UPLOAD and not readable) \
                or not content_approved(platform, content_hash):
            return _refuse("content_not_approved",
                           "這份內容不是你預約時逐字同意過的那一篇（或那一篇已經試發過一次），"
                           "所以排程沒有自動送出。草稿留著等你看；你在場時說要發，我會把內容給你確認。")
        scope = "booked_post"
    others = [(n, v) for n, v in fields_of(ctx.elements) if v != "".join(str(body).split())]
    selected = [n for n, state in toggles_of(ctx.elements) if state == ON and n]
    proposal = {
        "task": ctx.task, "platform": platform, "account": who["account"], "basis": who["basis"],
        "account_kind": str(intended.get("kind") or "person"),
        "action": action, "content_hash": content_hash, "content_readable": bool(readable),
        "preview": _preview(body), "window": ctx.window.as_dict(), "scope": scope,
        "button": " ".join(str(button or "").split()), "inputs": int(ctx.inputs),
        "made_at": float(CLOCK()), "title": ctx.title[:80], "first_seen": bool(who.get("first_seen")),
        "standing": standing,
        "fields_hash": fields_digest(ctx.elements) if action in (PUBLISH, PRESS) else "",
        "fields": [[n, _preview(v, 30)] for n, v in others[:5]] if action in (PUBLISH, PRESS) else [],
    }
    if action == PRESS:
        from app.safety import outward_controls as _oc

        if _oc.creates(button):
            # Creating a Page / group / event cannot be taken back by a press. The account it
            # is created under must be NAMED by the page itself (「目前身分：」, 「以…身分」):
            # an avatar or a name somewhere on the page is on every post of that person in
            # anyone's feed and never authorizes it, attended or not (owner, 2026-12-04).
            if is_account_platform(platform) and who.get("basis") != STRONG:
                return _refuse("account_not_verified_for_creation",
                               f"畫面上只看得到「{who.get('account') or '這個帳號'}」的大頭貼或名稱，沒有明確寫出"
                               "會用哪個帳號建立。建立粉專不能撤回，所以我沒有問你、也沒有按；"
                               "請換到畫面上寫出目前身分的頁面，或這一步由你自己按。")
            # Everything it would create must be readable now.
            problem = creation_problem(ctx.elements, platform, str(who.get("account") or ""))
            if problem:
                return _refuse(*problem)
            chosen = selections_of(ctx.elements)
            if chosen:
                proposal["fields"] = list(proposal["fields"]) + [["已選定", _preview("、".join(chosen), 40)]]
    if selected and action in (PUBLISH, PRESS):
        # What is ticked now goes out with it: the question names it (P0c T6.4).
        proposal["selected"] = [_preview(n, 30) for n in selected[:_SELECTED_SHOWN]]
        proposal["selected_more"] = max(0, len(selected) - _SELECTED_SHOWN)
    if not attended:
        return {"state": GRANT, "ok": True, "proposal": proposal, "reason": "verified_unattended"}
    return {"state": ASK, "ok": True, "proposal": proposal, "summary": describe(proposal)}


def describe(p: dict) -> str:
    """The question's own words: platform, account, content, window, button."""
    place = platform_name(str(p.get("platform") or ""))
    account = str(p.get("account") or "")
    who = (f"用帳號「{account}」{_BASIS_NOTE.get(str(p.get('basis')), '')}" if account
           else _BASIS_NOTE.get(str(p.get("basis")), "") if p.get("basis") == UNVERIFIABLE else "")
    what = _ACTION_WORD.get(str(p.get("action")), "做這個動作")
    body = f"：「{p.get('preview')}」" if p.get("preview") else ""
    button = f"，按下「{p.get('button')}」" if p.get("button") else ""
    window = f"（視窗「{p.get('title')}」）" if p.get("title") else ""
    # Everything else the page holds that goes out with it: a title, a description, who sees it.
    extra = "；".join((f"{n}：「{v}」" if n != "audience" else str(v)) for n, v in (p.get("fields") or []) if v)
    chosen = "、".join(f"「{n}」" for n in (p.get("selected") or []) if n)
    if chosen and int(p.get("selected_more") or 0) > 0:
        chosen += f"（另外還有 {int(p['selected_more'])} 個）"
    return (f"在 {place} {who}{what}{body}{button}{window}" + (f"；頁面上其他欄位：{extra}" if extra else "")
            + (f"；選取中的選項：{chosen}" if chosen else "") + str(p.get("window_note") or ""))


def grant(task: str, proposal: Optional[dict], *, source: str, ttl_s: Optional[float] = None,
          uses: int = 1, void_on_input: bool = True, texts: Optional[list[str]] = None,
          like: bool = False) -> Optional[Authorization]:
    """Make the record. Only from a proposal `decide` built for THIS task."""
    if not isinstance(proposal, dict) or str(proposal.get("task") or "") != str(task or ""):
        return None
    if not WindowIdentity.from_dict(proposal.get("window")) or not proposal.get("platform"):
        return None
    now = float(CLOCK())
    auth = Authorization(
        id=uuid.uuid4().hex[:12], task=str(task), platform=str(proposal["platform"]),
        account=str(proposal.get("account") or ""), basis=str(proposal.get("basis") or ""),
        action=str(proposal.get("action") or ""), content_hash=str(proposal.get("content_hash") or ""),
        content_readable=bool(proposal.get("content_readable")), window=dict(proposal["window"]),
        scope=str(proposal.get("scope") or "single"), source=source,
        button=str(proposal.get("button") or ""), inputs=int(proposal.get("inputs") or 0),
        expires_at=now + float(ttl_s if ttl_s is not None else ATTENDED_TTL_S),
        uses_left=max(1, int(uses)), void_on_input=bool(void_on_input),
        texts={digest(t): 1 for t in (texts or []) if str(t or "").strip()}, like=bool(like),
        preview=str(proposal.get("preview") or ""), fields_hash=str(proposal.get("fields_hash") or ""))
    with _LOCK:
        kept = [a for a in _GRANTED.get(auth.task, []) if a.action != auth.action or a.scope != auth.scope]
        _GRANTED[auth.task] = kept + [auth]
    if source == "owner_confirmation" and auth.account and auth.platform != "local" \
            and auth.basis in (STRONG, WEAK, ATTESTED) and proposal.get("account_kind") != "page":
        # The owner answered a question that named this account: it is confirmed as theirs.
        # (A page is named by the owner each time; it never becomes 「the account」 by itself.)
        try:
            confirm(auth.platform, auth.account, kind="person", source="owner_yes")
        except Exception:  # noqa: BLE001 - the grant stands; only the long-term note is lost
            pass
    return auth


# A question put to the owner in words by a path that has no confirmation dialog of its own
# (the router's deterministic publish): what it named, and in which request it was asked.
_OFFERED: dict[str, dict] = {}


def offer(task: str, proposal: dict, request_no: int) -> str:
    """Remember what the question just shown named; returns the question's words."""
    with _LOCK:
        _OFFERED[str(task or "")] = {"proposal": dict(proposal), "request": int(request_no), "at": float(CLOCK())}
    return describe(proposal)


def accept_offer(task: str, ctx: Optional[Context], request_no: int, *, button: str = "",
                 content: str = "") -> Optional[Authorization]:
    """The owner's go-ahead in a LATER request, for exactly what the question named: the same
    window, platform, account, content and fields. Anything else and there is nothing to accept."""
    with _LOCK:
        kept = _OFFERED.get(str(task or ""))
    if not kept or ctx is None or ctx.window is None:
        return None
    p = kept["proposal"]
    if int(request_no) <= int(kept["request"]) or float(CLOCK()) - float(kept["at"]) > ATTENDED_TTL_S:
        return None
    now = decide(ctx, str(p.get("action") or PUBLISH), attended=True, button=button, content=content,
                 expected={"name": p.get("account"), "kind": p.get("account_kind")} if p.get("account") else None)
    q = now.get("proposal") or {}
    same = now.get("state") == ASK and all(q.get(k) == p.get(k) for k in (
        "platform", "account", "basis", "content_hash", "fields_hash", "button")) and q.get("window") == p.get("window")
    with _LOCK:
        _OFFERED.pop(str(task or ""), None)
    return grant(task, q, source="owner_confirmation") if same else None


def granted(task: str, action: str = "") -> list[Authorization]:
    with _LOCK:
        return [a for a in _GRANTED.get(str(task or ""), []) if not action or a.action == action]


def usable(task: str, action: str) -> Optional[Authorization]:
    """An authorization of this task for this action that has not expired, run out or been voided."""
    now = float(CLOCK())
    for a in reversed(granted(task, action)):
        if not a.voided and a.uses_left > 0 and now <= a.expires_at:
            return a
    return None


def holds_anything(task: str) -> bool:
    """This task has an authorization it has not used up, or a question waiting for its
    answer: its window going away is not something to carry on from (P0c T3)."""
    now = float(CLOCK())
    with _LOCK:
        if str(task or "") in _OFFERED:
            return True
        return any(not a.voided and now <= a.expires_at and (a.uses_left > 0 or any(a.texts.values()))
                   for a in _GRANTED.get(str(task or ""), []))


def void_for_lost_window(task: str) -> None:
    """The task's window is gone: every single authorization of it is void and a question
    still waiting is withdrawn - nothing is carried to another window. A list of replies
    stays bound to the window it was first used in (P0c T3.2)."""
    with _LOCK:
        _OFFERED.pop(str(task or ""), None)
        for a in _GRANTED.get(str(task or ""), []):
            if a.scope != REPLY_LIST and not a.voided and a.uses_left > 0:
                a.voided = "bound_window_lost"


def on_input(task: str, inputs: int) -> None:
    """The task sent another input to its window: a single press that was authorized for
    the page as the owner saw it is no longer authorized (criteria R4.14)."""
    with _LOCK:
        for a in _GRANTED.get(str(task or ""), []):
            if a.void_on_input and not a.voided and a.uses_left > 0 and int(inputs) != a.inputs:
                a.voided = "input_after_authorization"


def forget(task: str) -> None:
    with _LOCK:
        _GRANTED.pop(str(task or ""), None)


def new_request(task: str) -> None:
    """A new request of the same conversation: a yes to one press, or to an upload, does not
    carry over. An approved list of replies stays for its own time (it names every reply)."""
    with _LOCK:
        kept = [a for a in _GRANTED.get(str(task or ""), []) if a.scope == REPLY_LIST]
        if kept:
            _GRANTED[str(task)] = kept
        else:
            _GRANTED.pop(str(task or ""), None)


def grant_reply_list(task: str, platform: str, account: str, texts: list[str], *, like: bool = False,
                     window: Optional[WindowIdentity] = None, ttl_s: float = LIST_TTL_S) -> Optional[Authorization]:
    """The owner said yes to a list that named the platform, the account and every reply.
    The window is the one this task is bound to; when it has none yet, the first press
    fixes it (`revalidate`)."""
    texts = [t for t in (texts or []) if str(t or "").strip()]
    if not task or not platform or not account or not texts:
        return None
    auth = Authorization(
        id=uuid.uuid4().hex[:12], task=str(task), platform=platform, account=account, basis=WEAK,
        action=REPLY, content_hash="", content_readable=False,
        window=window.as_dict() if window is not None and window.complete else {},
        scope=REPLY_LIST, source="approved_reply_list", expires_at=float(CLOCK()) + float(ttl_s),
        uses_left=len(texts), void_on_input=False, like=bool(like),
        likes_left=len(texts) if like else 0)
    for t in texts:
        key = digest(t)
        auth.texts[key] = auth.texts.get(key, 0) + 1
    with _LOCK:
        kept = [a for a in _GRANTED.get(auth.task, []) if a.scope != REPLY_LIST]
        _GRANTED[auth.task] = kept + [auth]
    return auth


def revalidate(ctx: Optional[Context], action: str, *, attended: bool, button: str = "",
               content: str = "", file_path: str = "") -> dict:
    """Right before the press, on what was read just now. {ok, authorization} or
    {ok: False, reason, message}. Order: authorization → window → platform → account →
    content → button (criteria R5)."""
    if ctx is None:
        return _refuse("no_bound_window", "不知道要在哪個視窗按，沒有按。")
    kinds = (action,) if action != LIKE else (REPLY,)
    with _LOCK:
        mine = [a for a in _GRANTED.get(ctx.task, []) if a.action in kinds]
    now = float(CLOCK())
    if not mine:
        return _refuse("not_authorized", "這個動作還沒有得到針對這個帳號、這份內容和這個視窗的同意，我沒有按。")
    last_why: dict = {}
    for auth in reversed(mine):
        if action != LIKE and auth.scope != REPLY_LIST and auth.uses_left <= 0:
            # Used is used, whatever happened after it was used - further input, the window,
            # the clock (P0d N1.1).
            last_why = _refuse("authorization_spent", "這次的同意已經用過了，不會再按第二次。")
            continue
        if auth.voided == "bound_window_lost":
            last_why = _refuse("bound_window_lost", "同意時的那個瀏覽器視窗已經不算數了，原本的同意跟著作廢；請重新交代一次。")
            continue
        if auth.voided:
            last_why = _refuse("authorization_void", "同意之後頁面又被輸入了別的東西，原本的同意不算數了；要再確認一次。")
            continue
        if now > auth.expires_at:
            last_why = _refuse("authorization_expired", "同意已經過了有效時間，要再確認一次。")
            continue
        if action == LIKE:
            # A like under a list of replies: only a list that included likes, one per reply.
            if not auth.like:
                last_why = _refuse("not_authorized", "這份同意不包含按讚。")
                continue
            if auth.likes_left <= 0:
                last_why = _refuse("authorization_spent", "這份同意包含的按讚次數已經用完了。")
                continue
        elif auth.uses_left <= 0:
            last_why = _refuse("authorization_spent", "這次的同意已經用過了，不會再按第二次。")
            continue
        if auth.void_on_input and int(ctx.inputs) != auth.inputs:
            auth.voided = "input_after_authorization"
            last_why = _refuse("authorization_void", "同意之後頁面又被輸入了別的東西，原本的同意不算數了；要再確認一次。")
            continue
        if ctx.window is None or not ctx.window.complete:
            return _refuse("window_identity_unverifiable", "現在讀不到這個瀏覽器視窗的完整身分，我沒有按。")
        if not auth.window and auth.scope == REPLY_LIST:
            auth.window = ctx.window.as_dict()          # this task's window, from its first press on
        if WindowIdentity.from_dict(auth.window) != ctx.window:
            return _refuse("window_changed", "現在的瀏覽器視窗不是當初同意的那一個，我沒有按。")
        platform = ctx.platform
        if platform != auth.platform:
            return _refuse("platform_changed",
                           f"這個分頁現在不在 {platform_name(auth.platform)} 上，我沒有按。")
        if auth.platform != "local" and auth.basis != UNVERIFIABLE:
            seen = ctx.account(auth.account)
            status = seen.get("status")
            if status in ("mismatch", "conflict"):
                shown = "、".join(str(s) for s in (seen.get("other") or seen.get("seen") or [])[:2])
                return _refuse("wrong_account",
                               f"按下去之前再看了一次：畫面上的帳號是「{shown}」，不是同意時的「{auth.account}」，我沒有按。")
            # Strong evidence; or the weak evidence the owner's yes was told about, and only
            # while the owner is there. Nothing on the page is never enough (P0b section 4).
            enough = status == "ok" or (status == "weak_ok" and auth.basis == WEAK and attended)
            if not enough:
                return _refuse("account_not_verified",
                               f"按下去之前再看了一次，畫面上已經無法確認是「{auth.account}」這個帳號，我沒有按。")
        if action == UPLOAD:
            if file_fingerprint(file_path) != auth.content_hash:
                return _refuse("content_changed", "要上傳的檔案和同意時的不是同一個，我沒有上傳。")
        elif action == REPLY:
            # The reply about to go out is what THIS task typed last, it is one of the
            # approved texts not yet sent, and - where the page's fields can be read - it
            # stands in one of them.
            fields = [str(e.get("value") or "") for e in ctx.elements or [] if isinstance(e, dict)
                      and str(e.get("role") or "").lower() in _FIELD_ROLES and str(e.get("value") or "").strip()]
            wanted = ctx.typed if str(ctx.typed or "").strip() else (content if not fields else "")
            pool = [wanted] if str(wanted or "").strip() else fields
            body = next((v for v in pool if auth.texts.get(digest(v), 0) > 0), "")
            if not body or (fields and digest(body) not in {digest(v) for v in fields}):
                return _refuse("content_not_approved", "要送出的回覆不是你同意的那幾則之一（或已經送過），我沒有送。")
            return {"ok": True, "state": GRANT, "authorization": auth.id, "account": auth.account,
                    "basis": auth.basis, "platform": auth.platform, "content": body}
        elif action in (PUBLISH, PRESS):
            if auth.content_readable:
                body, readable = content_of(ctx.elements, content)
                if not readable or digest(body) != auth.content_hash:
                    return _refuse("content_changed", "發文框裡的內容和你同意時看到的不一樣了，我沒有按；要再確認一次。")
            # Every other field too: a title, a description, a link, who will see it.
            if auth.fields_hash != fields_digest(ctx.elements):
                return _refuse("content_changed", "頁面上的欄位（標題、說明或對象）和你同意時不一樣了，我沒有按；要再確認一次。")
            if auth.scope == "booked_post" and not content_approved(auth.platform, auth.content_hash):
                return _refuse("content_not_approved", "這篇預約的內容已經試發過一次，不會自動再發。")
        if auth.button and button and " ".join(str(button).split()) != auth.button:
            return _refuse("button_changed", f"要按的不是同意時的那顆「{auth.button}」，我沒有按。")
        return {"ok": True, "state": GRANT, "authorization": auth.id, "account": auth.account,
                "basis": auth.basis, "platform": auth.platform}
    return last_why or _refuse("not_authorized", "這個動作沒有可用的同意，我沒有按。")


def spend(task: str, authorization_id: str, *, content: str = "", kind: str = "") -> None:
    """The press went out: this use is gone (a reply list: that reply, or that like, is gone)."""
    with _LOCK:
        for a in _GRANTED.get(str(task or ""), []):
            if a.id != authorization_id:
                continue
            if kind == LIKE:
                a.likes_left -= 1
                continue
            if a.texts:
                key = digest(content)
                if a.texts.get(key, 0) > 0:
                    a.texts[key] -= 1
            a.uses_left -= 1
            if a.void_on_input:
                a.uses_left = min(a.uses_left, 0)
            if a.scope == "booked_post":
                # One attempt: pressed is used, whatever the page shows next.
                try:
                    consume_content(a.platform, a.content_hash)
                except Exception:  # noqa: BLE001
                    a.voided = "booked_post_attempted"


def reset_for_tests() -> None:
    with _LOCK:
        _GRANTED.clear()
        _REQUESTED_PAGE.clear()
        _OFFERED.clear()
        _CANDIDATES.clear()
        if _DIRTY["store"]:
            _DIRTY["store"] = False
            try:
                from app.db import database

                database.set_setting(_SETTING, {})
            except Exception:  # noqa: BLE001
                pass
        if _DIRTY["approved"]:
            _DIRTY["approved"] = False
            try:
                from app.db import database

                database.set_setting(_APPROVED, [])
            except Exception:  # noqa: BLE001
                pass
