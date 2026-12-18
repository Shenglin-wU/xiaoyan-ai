"""A Page's opened composer, as two read-only looks at a real Page found it (2026-12-09).

The real composer is a web dialog UI Automation exposes as a `window` named 「建立貼文」. Inside
it: one `edit` (「在想些什麼？」 - it names nobody), buttons, an image, a heading, and exactly
one `text` control whose WHOLE name is the Page's name - the author line. That line is the
only place a real Page's screen says who will post.

Everything here is pure: it reads lists of controls and decides. It presses nothing, types
nothing and opens nothing (a test checks the source).

  * `identity`    - the formal check that the screen is the bound Page, acting as the Page:
                    the bound address, the Page view before the composer was opened, and the
                    composer's author line - all three, or it is not verified. A name alone,
                    an avatar alone or an address alone is never enough.
  * `box`         - the ONE field of the composer text goes into, or why there is none.
  * `fill_state`  - after typing: is the text in that field, and nowhere else.
  * `buttons`     - the composer's buttons as they are (label, enabled or not, where) - to be
                    READ. Nothing in this module or its callers presses one.
"""

from __future__ import annotations

import difflib
import re

from typing import Any, Optional

from app.social import recognize

VERIFIED, MISMATCH, INSUFFICIENT = "verified", "mismatch", "insufficient"

# What a composer window calls itself (the real Page's, 2026-12-09: 「建立貼文」). Platform
# words, not the owner's: a record may say whether a window's title is one of them.
COMPOSER_TITLE_RE = re.compile(r"^(?:建立(?:新)?貼文|建立串文|create (?:a )?(?:new )?post)$", re.I)


def title_kind(name: str) -> str:
    """composer_title / other / none - what a window's title is, never the title itself."""
    n = " ".join(str(name or "").split())
    if not n:
        return "none"
    return "composer_title" if COMPOSER_TITLE_RE.match(n) else "other"
_WINDOW_ROLES = ("dialog", "alertdialog", "window")
_FIELD_ROLES = ("edit", "textbox")
_AUTHOR_MAX = 80                      # an author line is a name, not a paragraph
_LABEL_MAX = 20                       # a composer button's label; longer is not kept
# What the final button of a composer may be called. Read only - never pressed from here.
_SUBMIT_WORDS = ("發佈", "發布", "post", "publish", "分享", "share")
_NEXT_WORDS = ("下一頁", "下一步", "繼續", "next", "continue")
_CLOSE_WORDS = ("關閉", "close", "取消", "cancel", "捨棄", "discard")


def _box(bounds: Any) -> Optional[list[int]]:
    if isinstance(bounds, dict):
        bounds = [bounds.get(k) for k in ("left", "top", "right", "bottom")]
    try:
        left, top, right, bottom = (int(round(float(v))) for v in bounds)
    except (TypeError, ValueError):
        return None
    return [left, top, right, bottom] if right > left and bottom > top else None


def _middle_in(inner: Optional[list[int]], outer: Optional[list[int]]) -> bool:
    if not inner or not outer:
        return False
    x, y = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= x <= outer[2] and outer[1] <= y <= outer[3]


def _role(e: dict) -> str:
    return str(e.get("role") or "").lower()


def _name(e: dict) -> str:
    return " ".join(str(e.get("name") or "").split())


ANCESTRY, POSITION = "ancestry", "position"


def how_contained(elements: list[dict], containment: str = "") -> str:
    """How 「inside a dialog」 is known for this read: ANCESTRY when the reader marked each
    control with the dialogs it is a descendant of (`dialogs`), else POSITION - what lies under
    a dialog's box, which also counts the controls of the page BEHIND it (the first real fill,
    2026-12-09: 18 buttons and 3 author candidates where the composer had 13 and 1)."""
    if containment == ANCESTRY:
        return ANCESTRY
    if containment:
        return POSITION
    return ANCESTRY if any(isinstance(e, dict) and "dialogs" in e for e in elements or []) else POSITION


def window_of(elements: list[dict], containment: str = "") -> Optional[dict[str, Any]]:
    """The composer window among the controls read: a dialog / window with a box that holds
    at least one text field. With several (the real composer has a small header window of
    the same name inside the large one) the LARGEST. None when there is none.

    `inside` is by the accessibility tree when the read carries it (`how_contained`); by
    position otherwise - and the result says which (`containment`)."""
    els = [e for e in elements or [] if isinstance(e, dict)]
    mode = how_contained(els, containment)
    best: Optional[dict[str, Any]] = None
    for el in els:
        if _role(el) not in _WINDOW_ROLES:
            continue
        outer = _box(el.get("bounds"))
        if outer is None:
            continue
        if mode == ANCESTRY:
            rid = str(el.get("runtime_id") or "")
            inside = [o for o in els if o is not el and rid and rid in (o.get("dialogs") or [])]
        else:
            inside = [o for o in els if o is not el and _middle_in(_box(o.get("bounds")), outer)]
        fields = [o for o in inside if _role(o) in _FIELD_ROLES]
        if not fields:
            continue
        area = (outer[2] - outer[0]) * (outer[3] - outer[1])
        if best is None or area > best["area"]:
            best = {"window": el, "bounds": outer, "inside": inside, "fields": fields, "area": area,
                    "containment": mode}
    return best


def author(elements: list[dict], name: str, aliases: tuple | list = (), containment: str = "") -> dict[str, Any]:
    """Who the opened composer says will post: {status: page | another | none | ambiguous,
    candidates}. A candidate is a `text` control inside the composer window, outside its text
    field (what was typed lies inside the field), that is not the window's own title.

      page       one candidate's WHOLE name is the expected name
      another    there is exactly one candidate and it is not the expected name
      none       no composer window, or no candidate
      ambiguous  several candidates and none is the expected name"""
    comp = window_of(elements, containment)
    if comp is None:
        return {"status": "none", "candidates": 0, "composer_open": False, "containment": how_contained(elements, containment)}
    title = recognize._norm(_name(comp["window"]))
    field_boxes = [_box(f.get("bounds")) for f in comp["fields"]]
    cands = []
    for o in comp["inside"]:
        n = _name(o)
        if _role(o) != "text" or not n or len(n) > _AUTHOR_MAX or recognize._norm(n) == title:
            continue
        if any(_middle_in(_box(o.get("bounds")), fb) for fb in field_boxes):
            continue
        cands.append(n)
    names = [n for n in [name, *aliases] if n]
    mine = [c for c in cands if names and recognize._same_person(c, names)]
    if mine:
        status = "page"
    elif len(cands) == 1:
        status = "another"
    elif cands:
        status = "ambiguous"
    else:
        status = "none"
    return {"status": status, "candidates": len(cands), "composer_open": True, "containment": comp["containment"]}


def identity(before: dict, after: dict, bound: dict) -> dict[str, Any]:
    """The formal check before anything is typed: is this the bound Page, acting as the Page?

    `before`: the look at the page before the composer was opened; `after`: the look with the
    composer open - each {url, elements}. `bound`: what the owner tied the destination to -
    {platform, kind, address, name, aliases?, manager?}.

    VERIFIED needs ALL of:
      0. the look with the composer open says, by the accessibility tree, which controls are
         INSIDE the composer (not merely under its box);
      1. a bound address that names one page, and both looks on that very page;
      2. no control naming another identity on either look (the existing named-identity rule);
      3. before: the Page view (a composer entry, no switch, no visitor buttons) or a named
         sign of the Page;
      4. after: the composer window is open and its author line is the bound Page's name.
    A person view, another name in the author line, a named sign of someone else or another
    address is a MISMATCH; anything missing is INSUFFICIENT. Both stop."""
    name = str(bound.get("name") or "")
    aliases = [str(a) for a in bound.get("aliases") or [] if a]
    expected = {"address": str(bound.get("address") or ""), "kind": "page"}
    checks: dict[str, Any] = {}
    mismatch: list[str] = []
    missing: list[str] = []
    if str(bound.get("platform") or "") != "facebook" or str(bound.get("kind") or "") != "page":
        return {"status": INSUFFICIENT, "reasons": ["no_rule_for_this_destination"], "checks": checks}
    if not name:
        return {"status": INSUFFICIENT, "reasons": ["no_bound_name"], "checks": checks}
    b_els = [e for e in (before or {}).get("elements") or [] if isinstance(e, dict)]
    a_els = [e for e in (after or {}).get("elements") or [] if isinstance(e, dict)]
    # 1. the address
    from app.social import observation_record

    ref = observation_record.page_ref(expected["address"], keep_address=True)
    if not expected["address"] or not (ref.get("identifies_one_page") or recognize.is_local(expected["address"])):
        missing.append("no_bound_address")
        checks["address"] = "no_bound_address"
    else:
        on_before = recognize._on_own_address(str((before or {}).get("url") or ""), expected)
        on_after = recognize._on_own_address(str((after or {}).get("url") or ""), expected)
        checks["address"] = "same_page" if on_before and on_after else "another_address"
        if not (on_before and on_after):
            mismatch.append("not_on_the_bound_page")
    # 2. the named-identity rule: a control that names someone else decides at once
    named = {}
    for label, els in (("before", b_els), ("after", a_els)):
        st = recognize.identity_status(els, "", name, aliases)["status"]
        named[label] = st
        if st in ("mismatch", "conflict", "wrong_account"):
            mismatch.append("another_identity_named")
    checks["named_signs"] = named
    # 3. the view before the composer was opened
    view = recognize.page_view(b_els, on_own_address=checks.get("address") == "same_page")
    checks["view_before"] = view["view"]
    if named.get("before") == "ok":
        checks["view_before"] = "named_as_the_page"
    elif view["view"] == "person":
        mismatch.append("acting_as_person")
    elif view["view"] != "page":
        missing.append("page_view_not_seen")
    # 4. the composer and its author line
    who = author(a_els, name, aliases, str((after or {}).get("containment") or ""))
    checks["composer_open"] = bool(who["composer_open"])
    checks["author_line"] = who["status"]
    checks["author_candidates"] = who["candidates"]
    checks["inside_the_composer_known_by"] = who["containment"]
    if not who["composer_open"]:
        missing.append("composer_not_open")
    elif who["containment"] != ANCESTRY:
        # What lies under the composer's box is not what is IN it: a text of the page behind
        # that is the Page's own name must never pass for the author line.
        missing.append("containment_not_read")
    elif who["status"] == "another":
        mismatch.append("composer_names_another")
    elif who["status"] != "page":
        missing.append("author_line_" + who["status"])
    reasons = list(dict.fromkeys(mismatch)) or list(dict.fromkeys(missing))
    status = MISMATCH if mismatch else INSUFFICIENT if missing else VERIFIED
    return {"status": status, "reasons": reasons, "checks": checks,
            "rule": "bound_address + page_view + composer_author_line",
            "not_read": "which person account manages the Page (nothing on the screen names it while acting as the Page)"}


def box(elements: list[dict], containment: str = "") -> dict[str, Any]:
    """The ONE field of the opened composer: {status: found | no_composer | containment_not_read
    | none | several, ref?, element?}. Several fields, one with no reference to act on, or a
    composer whose contents are only known by position, is not a target."""
    comp = window_of(elements, containment)
    if comp is None:
        return {"status": "no_composer"}
    if comp["containment"] != ANCESTRY:
        return {"status": "containment_not_read"}
    fields = comp["fields"]
    if len(fields) != 1:
        return {"status": "several", "fields": len(fields)}
    f = fields[0]
    if not f.get("ref") or _box(f.get("bounds")) is None:
        return {"status": "none", "fields": 1}
    return {"status": "found", "ref": str(f["ref"]), "element": f, "fields": 1}


# What a field can carry besides the characters themselves: zero-width marks, a no-break space,
# a line end the editor adds. Taken out on BOTH sides before the two are compared.
_INVISIBLE = tuple(chr(c) for c in (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF))


def _as_typed(text: str) -> str:
    t = str(text or "")
    for ch in _INVISIBLE:
        t = t.replace(ch, "")
    t = t.replace(chr(0xA0), " ").replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))
    return t.strip()


SHARED_RUN = 6        # characters in common with the draft that make a stretch of the page its own words


def _bare(text: str) -> str:
    """The text with every space, line break and invisible mark taken out."""
    return re.sub(r"\s+", "", _as_typed(text))


def without_own_words(obs: dict, text: str) -> dict:
    """The look with the words 小言 itself just typed taken out, for the check for walls and
    warnings only. A draft that mentions 「兩步驟驗證」 read back from the composer was taken for
    Facebook's own verification page (2026-12-13); a real wall says other words than the draft.

    Compared without spaces or line breaks: the page shows a long draft joined and split in its
    own way (the first version compared whole lines and the same draft still read as a wall).
    From each line of page text, each control's name and each field's value, the draft's lines
    are taken out; what is left is dropped when it is only a piece of the draft or under four
    characters. Words a real wall shares with the draft are hidden too - a real wall says more."""
    draft = _bare(text)
    if not draft:
        return obs
    pieces = sorted({_bare(ln) for ln in _as_typed(text).split(chr(10)) if len(_bare(ln)) >= 4},
                    key=len, reverse=True)

    # By structure first: what lies inside the composer's ONE field (same dialog, middle inside
    # its box) is what was typed, however the page shows it - a number turned into a link, a
    # tag, a line joined to the next. A real wall is a page or a dialog of its own, never inside
    # the field. Only with the composer known by the accessibility tree.
    inside: set[str] = set()
    target = box([e for e in obs.get("elements") or [] if isinstance(e, dict)], str(obs.get("containment") or ""))
    field = target.get("element") if target.get("status") == "found" else None
    if field is not None:
        fbox, fdialogs = _box(field.get("bounds")), set(field.get("dialogs") or [])
        for e in obs.get("elements") or []:
            if (isinstance(e, dict) and e is not field and _role(e) not in ("button", "edit")
                    and set(e.get("dialogs") or []) == fdialogs and _middle_in(_box(e.get("bounds")), fbox)):
                name = _bare(str(e.get("name") or ""))
                if len(name) >= 4:
                    inside.add(name)
        value = _bare(str(field.get("value") or ""))
        if len(value) >= 4:
            inside.add(value)
    shown = sorted(inside, key=len, reverse=True)

    def rest(words: str) -> str:
        whole = w = _bare(words)
        for piece in shown:
            if len(w) >= 4 and w in piece:   # all of it is what the field shows (a short word -
                return ""                     # 「登入」 on a button - is never taken for it)
            w = w.replace(piece, "")
        for piece in pieces:
            w = w.replace(piece, "")
        # The page may show a draft line changed a little (a number turned into a link, the
        # 5th live try, 2026-12-13): every stretch of SHARED_RUN or more characters it has in
        # common with the draft goes too. A real wall shares only short words with a draft
        # (「兩步驟驗證」 is five) and keeps them.
        while len(w) >= SHARED_RUN:
            m = difflib.SequenceMatcher(None, w, draft, autojunk=False).find_longest_match(0, len(w), 0, len(draft))
            if m.size < SHARED_RUN:
                break
            w = w[:m.a] + w[m.a + m.size:]
        if w == whole:                       # none of the draft in it: only a piece of the draft goes
            return "" if len(w) >= 4 and w in draft else w
        return "" if len(w) < 4 or w in draft else w

    def cleaned(words: str) -> str:
        """`words` itself when none of the draft is in it, else what is left of it."""
        left = rest(words)
        return words if left == _bare(words) else left

    lines = []
    for line in str(obs.get("text") or "").split(chr(10)):
        kept = cleaned(line) if line.strip() else line
        if kept or not line.strip():
            lines.append(kept)
    els = []
    for e in obs.get("elements") or []:
        if not isinstance(e, dict):
            continue
        name = str(e.get("name") or "")
        if name.strip():
            kept = cleaned(name)
            if not kept and _role(e) == "text":
                continue
            if kept != name:
                e = {**e, "name": kept}
        value = e.get("value")
        if isinstance(value, str) and value.strip():
            kept = cleaned(value)
            if kept != value:
                e = {**e, "value": kept}
        els.append(e)
    return {**obs, "text": chr(10).join(lines), "elements": els}


def wall_evidence(cleaned_obs: dict, draft: str) -> dict:
    """Why a look after filling still reads as a wall: the verification words the checker hit,
    and for each page-text line holding one - its length, whether it is the title / an OCR line /
    page text, whether that line is a piece of the draft, and ten characters either side of the
    hit. Nothing else of the page is kept."""
    from app.browser import checkpoint_detector

    bare_draft = _bare(draft)
    sources = [("title", str(cleaned_obs.get("title") or "")), ("text", str(cleaned_obs.get("text") or "")),
               ("ocr", chr(10).join(str(x) for x in cleaned_obs.get("ocr_lines") or []))]
    check = checkpoint_detector.detect(url=str(cleaned_obs.get("url") or ""), text=chr(10).join(t for _, t in sources if t))
    marker = str(check.get("marker") or "")
    rows = []
    for where, block in sources:
        for line in block.split(chr(10)):
            i = line.find(marker) if marker else -1
            if i < 0:
                continue
            rows.append({"source": where, "line_len": len(line), "line_in_draft": _bare(line) in bare_draft,
                         "near": line[max(0, i - 10): i + len(marker) + 10]})
            if len(rows) >= 5:
                break
    return {"checkpoint": {k: check.get(k) for k in ("checkpoint", "signal", "marker", "reason")},
            "lines": rows, "draft_chars": len(_as_typed(draft))}


def _flat(text: str) -> str:
    """The text with its line breaks (and the spaces around them) taken out."""
    return re.sub(r"\s*\n\s*", "", text)


def _is_emoji_picture(element: dict) -> bool:
    """A picture standing for an emoji (some editors draw an emoji as an image named by it)."""
    name = str(element.get("name") or "").strip()
    return (_role(element) == "image" and 0 < len(name) <= 12
            and all(not ch.isalnum() for ch in name) and any(ord(ch) >= 0x2190 for ch in name))


def _content(element: dict, els: list[dict]) -> Optional[str]:
    """What a field holds: its value, else the text controls (and emoji pictures) lying inside
    it in reading order, a piece that starts below the last one starting a new line; else ""
    when it was read and is empty. None when it could not be read at all."""
    value = element.get("value")
    if isinstance(value, str) and value.strip():
        return value
    outer = _box(element.get("bounds"))
    inner = [o for o in els if o is not element and (_role(o) == "text" or _is_emoji_picture(o))
             and _middle_in(_box(o.get("bounds")), outer)]
    if inner:
        out, last_bottom = "", None
        for o in inner:
            b = _box(o.get("bounds"))
            if out and b and last_bottom is not None and b[1] >= last_bottom - 2:
                out += chr(10)
            out += str(o.get("name") or "")
            if b:
                last_bottom = b[3] if last_bottom is None or b[1] >= last_bottom - 2 else max(last_bottom, b[3])
        return out
    return "" if isinstance(value, str) else None


def _holds(element: dict, text: str, els: list[dict]) -> Optional[bool]:
    """Does this field hold `text` (anywhere in what it holds)? None when it could not be read."""
    want = _as_typed(text)
    got = _content(element, els)
    if not want or got is None:
        return None
    return want in _as_typed(got)


def fill_state(elements: list[dict], text: str, containment: str = "") -> dict[str, Any]:
    """After typing: where is the text, and is it EXACTLY the text? {composer_open, box,
    in_box, exact_match, characters_expected, characters_read, elsewhere, verdict}.
    `elsewhere` counts OTHER fields on the page that hold it.

      in_the_box                  the composer's one field holds exactly the text - nothing
                                  more, nothing less - and no other field holds it
      in_the_box_with_other_text  the field holds the text among other characters
      in_another_field            some other field holds it (whatever the composer's field holds)
      not_in_the_box              the composer's field was read and does not hold it
      unreadable                  the composer's field could not be read back
      no_box                      there is no single composer field to look in

    Compared character for character; only what a field adds by itself is set aside first
    (zero-width marks, a no-break space for a space, a line end, spaces at either end)."""
    els = [e for e in elements or [] if isinstance(e, dict)]
    target = box(els, containment)
    want = _as_typed(text)
    out: dict[str, Any] = {"composer_open": target["status"] != "no_composer", "box": target["status"],
                           "in_box": None, "exact_match": None, "characters_expected": len(want),
                           "characters_read": None, "elsewhere": 0}
    field = target.get("element")
    for e in els:
        if e is field or _role(e) not in _FIELD_ROLES + ("combobox",):
            continue
        if _holds(e, text, els):
            out["elsewhere"] += 1
    if field is None:
        out["verdict"] = "in_another_field" if out["elsewhere"] else "no_box"
        return out
    got = _content(field, els)
    lines_unread = False
    if got is not None and want:
        read = _as_typed(got)
        out["characters_read"] = len(read)
        out["in_box"] = want in read
        out["exact_match"] = read == want
        # Every character is there but the line breaks are not: the field said nothing about
        # where its lines end. Not called exact - it is said as it is.
        if not out["exact_match"] and chr(10) in want and chr(10) not in read and _flat(read) == _flat(want):
            lines_unread, out["in_box"] = True, True
        out["line_breaks_read"] = not lines_unread if chr(10) in want else None
    out["verdict"] = ("in_another_field" if out["elsewhere"] else
                      "unreadable" if out["in_box"] is None else
                      "in_the_box" if out["exact_match"] else
                      "in_the_box_line_breaks_not_read" if lines_unread else
                      "in_the_box_with_other_text" if out["in_box"] else "not_in_the_box")
    return out


def _kind_of_button(label: str) -> str:
    """submit / next / close / other. A button that SENDS is named just that (「發佈」, 「立即發佈」,
    「Post」): the real Page's last page also holds 「分享到限時動態 已關閉」 - a switch that starts
    with 分享 and sends nothing (step 3, 2026-12-13), once counted as a second send button."""
    low = " ".join(label.lower().split())
    bare = re.sub(r"^(?:立即|現在)", "", low)
    bare = re.sub(r"\s+now$", "", bare)
    if bare in _SUBMIT_WORDS:
        return "submit"
    for kind, words in (("next", _NEXT_WORDS), ("close", _CLOSE_WORDS)):
        if any(low == w or low.startswith(w) for w in words):
            return kind
    return "other"


def buttons(elements: list[dict], mask: tuple | list = (), containment: str = "") -> list[dict[str, Any]]:
    """The composer's buttons as they are, to be READ: label (short ones only, the given
    names masked), kind (submit / next / close / other), enabled or not, size and place inside
    the window. Never a reference: nothing here can be handed to a press."""
    comp = window_of(elements, containment)
    if comp is None:
        return []
    fake = {"identity": {"seen": []}, "_also_mask": [str(n) for n in mask if str(n or "").strip()]}
    left, top = comp["bounds"][0], comp["bounds"][1]
    out = []
    for o in comp["inside"]:
        if _role(o) != "button":
            continue
        b = _box(o.get("bounds"))
        label = _name(o)
        kept = recognize._strip_names(label, fake) if 0 < len(label) <= _LABEL_MAX else ""
        out.append({"label": kept or ("（沒有名稱）" if not label else "（名稱太長，不保留）"),
                    "kind": _kind_of_button(label), "enabled": o.get("enabled") if "enabled" in o else None,
                    "size": [b[2] - b[0], b[3] - b[1]] if b else None,
                    "in_composer": [b[0] - left, b[1] - top] if b else None})
    return out


# ── step 3: the one press on 「繼續」 and what comes after it (2026-12-13) ─────────────────
# Only a button named EXACTLY one of these is pressed, and only inside the composer known by
# the accessibility tree. Anything that names publishing, sharing, scheduling or promoting is
# never pressed, whatever else it says.
CONTINUE_LABELS = ("繼續", "下一步", "next", "continue")
NEVER_PRESS_RE = re.compile(r"發佈|發布|分享|排程|推廣|post|publish|share|schedule|boost", re.I)
OPTION_RE = re.compile(r"排程|推廣|加強|預約|schedule|boost|promote", re.I)


def continue_target(elements: list[dict], containment: str = "") -> dict[str, Any]:
    """The ONE 「繼續／下一步」 button of the opened composer: {status: found | no_composer |
    containment_not_read | none | several | disabled | no_ref, ref?, label?, last_buttons?}."""
    comp = window_of(elements, containment)
    if comp is None:
        return {"status": "no_composer"}
    if comp["containment"] != ANCESTRY:
        return {"status": "containment_not_read"}
    named = [o for o in comp["inside"] if _role(o) == "button"
             and _name(o).strip().lower() in CONTINUE_LABELS and not NEVER_PRESS_RE.search(_name(o))]
    if not named:
        kinds = [_kind_of_button(_name(o)) for o in comp["inside"] if _role(o) == "button"]
        return {"status": "none", "submit_buttons_seen": kinds.count("submit")}
    if len(named) > 1:
        return {"status": "several", "count": len(named)}
    o = named[0]
    if o.get("enabled") is False:
        return {"status": "disabled"}
    if not o.get("ref") or _box(o.get("bounds")) is None:
        return {"status": "no_ref"}
    return {"status": "found", "ref": str(o["ref"]), "label": _name(o).strip(), "element": o}


def _windows(elements: list[dict], mode: str) -> list[dict[str, Any]]:
    """Every dialog / window among the controls read, with what lies inside it."""
    out = []
    for el in elements:
        if _role(el) not in _WINDOW_ROLES:
            continue
        outer = _box(el.get("bounds"))
        if outer is None:
            continue
        rid = str(el.get("runtime_id") or "")
        inside = ([o for o in elements if o is not el and rid and rid in (o.get("dialogs") or [])] if mode == ANCESTRY
                  else [o for o in elements if o is not el and _middle_in(_box(o.get("bounds")), outer)])
        out.append({"window": el, "bounds": outer, "inside": inside})
    return out


def after_continue(before: list[dict], after: list[dict], text: str, mask: tuple | list = (),
                   containment: str = "") -> dict[str, Any]:
    """What the press on 「繼續」 led to, read from the screen afterwards - never pressed.

      second_page   a dialog is open and it is no longer the same composer page (its 「繼續」
                    is gone, or a button that sends or new options appeared)
      unchanged     the composer is open with the same 「繼續」 still there
      posted        no dialog open and the typed words are on the page outside any dialog
      gone          no dialog open and the words are not seen - unclear, said as such

    Also, for the record: each open dialog's size, title kind, buttons (label masked and short,
    kind, enabled), options such as scheduling or promoting, fields, and who it says posts."""
    els = [e for e in after or [] if isinstance(e, dict)]
    mode = how_contained(els, containment)
    fake = {"identity": {"seen": []}, "_also_mask": [str(n) for n in mask if str(n or "").strip()]}
    rows, any_submit = [], False
    for w in _windows(els, mode):
        btns = []
        for o in w["inside"]:
            if _role(o) != "button":
                continue
            label = _name(o)
            kind = _kind_of_button(label)
            any_submit = any_submit or kind == "submit"
            kept = recognize._strip_names(label, fake) if 0 < len(label) <= _LABEL_MAX else ""
            btns.append({"label": kept or ("（沒有名稱）" if not label else "（名稱太長，不保留）"), "kind": kind,
                         "enabled": o.get("enabled") if "enabled" in o else None})
        options = sorted({b["label"] for b in btns if OPTION_RE.search(b["label"])})
        b = w["bounds"]
        rows.append({"size": [b[2] - b[0], b[3] - b[1]], "title_kind": title_kind(_name(w["window"])),
                     "buttons": btns, "options": options,
                     "fields": sum(1 for o in w["inside"] if _role(o) in _FIELD_ROLES)})
    still = continue_target(els, containment)
    words = [_bare(ln) for ln in _as_typed(text).split(chr(10)) if len(_bare(ln)) >= 6]
    outside = [_bare(_name(o)) for o in els if _role(o) not in _FIELD_ROLES and not (o.get("dialogs") or [])
               and not _middle_in(_box(o.get("bounds")), max((w["bounds"] for w in _windows(els, mode)),
                                                              key=lambda x: (x[2] - x[0]) * (x[3] - x[1]), default=None))]
    on_page = bool(words) and any(any(wd in n for n in outside) for wd in words)
    if rows:
        verdict = "unchanged" if still["status"] == "found" and not any_submit else "second_page"
    else:
        verdict = "posted" if on_page else "gone"
    return {"verdict": verdict, "dialogs": rows, "continue_still_there": still["status"] == "found",
            "a_button_that_sends_is_shown": any_submit, "typed_words_on_the_page": on_page,
            "before_had_continue": continue_target(before or [], containment)["status"] == "found",
            "inside_known_by": mode}


def state(elements: list[dict], mask: tuple | list = (), text: str = "", containment: str = "") -> dict[str, Any]:
    """What the opened composer looks like, for the record: its size, its buttons with their
    state, the kinds of controls inside, and - when `text` is given - where that text is."""
    comp = window_of(elements, containment)
    if comp is None:
        return {"open": False}
    roles: dict[str, int] = {}
    for o in comp["inside"]:
        roles[_role(o) or "unknown"] = roles.get(_role(o) or "unknown", 0) + 1
    btns = buttons(elements, mask, containment)
    out: dict[str, Any] = {"open": True, "size": [comp["bounds"][2] - comp["bounds"][0],
                                                  comp["bounds"][3] - comp["bounds"][1]],
                           "controls_inside": dict(sorted(roles.items())), "fields": len(comp["fields"]),
                           "inside_known_by": comp["containment"],
                           "buttons": btns,
                           "submit_buttons": [{"label": b["label"], "enabled": b["enabled"]} for b in btns
                                              if b["kind"] in ("submit", "next")],
                           "pressed_by_this_look": False}
    if text:
        out["text"] = fill_state(elements, text, containment)
    return out
