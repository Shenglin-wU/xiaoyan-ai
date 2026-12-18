"""Answer 「你學會了哪些技能？」 and 「把某某技能刪掉」 from the real inventory.

Both capabilities already existed in `app/skills/store.py`; nothing routed to them.
So a product whose selling point is learning answered 「你目前學會了哪些技能？」 with
「請問您今天需要我用網路搜尋幫您查些什麼？」, and a request to delete one asked the
user for the skill's file path — something they should never have to know.

Deterministic and local: listing is a read, deletion resolves the name to an id
itself and then asks for one confirmation.
"""

from __future__ import annotations

import re

# The skills are 小言's: 「這個職缺會需要什麼能力？」 listed 小言's skills.
_LIST_RE = re.compile(
    r"(?:你|小言)(?:目前|現在)?(?:學(?:會|過)了?|會(?:哪些|什麼)?|有(?:哪些|什麼))"
    r".{0,6}(?:技能|本事|能力)"
    r"|(?:技能|我的技能)(?:清單|列表|有哪些)"
    r"|列出.{0,6}技能"
)
_DELETE_VERB_RE = re.compile(r"(?:刪(?:掉|除)?|移除|忘掉|拿掉)")
_QUOTED_RE = re.compile(r"[「『\"']([^」』\"']{1,32})[」』\"']")
# The name may itself contain 「技能」 (臨時測試技能), and the word may sit anywhere in
# the sentence rather than right after the name. Requiring it as a separate marker
# after the name meant 「把「臨時測試技能」刪掉」 was not recognised at all.
_BARE_NAME_RE = re.compile(
    r"(?:把|將)?\s*([^「』\"'，,。\s]{1,24}?)\s*(?:這個)?技能\s*(?:" + _DELETE_VERB_RE.pattern + ")"
    r"|(?:" + _DELETE_VERB_RE.pattern + r")\s*([^「』\"'，,。\s]{1,24}?)\s*(?:這個)?技能"
)


def is_list_request(message: str) -> bool:
    return bool(_LIST_RE.search(message or ""))


def deletion_target(message: str) -> str:
    """The skill NAME the user asked to remove, or "" when this is not that ask.

    Requires BOTH a delete verb and the word 技能 somewhere in the sentence. That
    second condition is what keeps 「把「報表.xlsx」刪掉」 a file deletion rather than a
    skill one, while still recognising a skill whose own name ends in 技能.
    """
    text = message or ""
    if "技能" not in text or not _DELETE_VERB_RE.search(text):
        return ""
    quoted = _QUOTED_RE.search(text)
    if quoted:
        return quoted.group(1).strip()
    match = _BARE_NAME_RE.search(text)
    if not match:
        return ""
    return next((g for g in match.groups() if g), "").strip()


def _is_builtin(skill: dict) -> bool:
    from app.skills.store import BUILTIN_MANAGED_BY

    return str(skill.get("managed_by") or "") == BUILTIN_MANAGED_BY


def describe_inventory(skills: list[dict]) -> str:
    """Plain-language answer, separating what it was taught from what shipped."""
    usable = [s for s in skills if not s.get("error")]
    if not usable:
        return ("我目前沒有學會任何額外技能。你可以教我，例如："
                "「教你一個技能，叫『早報』，內容是列今天財經和科技各五則新聞」。")
    taught = [s for s in usable if not _is_builtin(s)]
    builtin = [s for s in usable if _is_builtin(s)]

    def _line(skill: dict) -> str:
        name = skill.get("name") or skill.get("id") or "未命名"
        note = "" if skill.get("enabled", True) else "（已停用）"
        summary = (skill.get("description") or "").strip().replace("\n", " ")
        return f"・{name}{note}" + (f"：{summary[:60]}" if summary else "")

    parts: list[str] = []
    if taught:
        parts.append("你教我的技能：\n" + "\n".join(_line(s) for s in taught))
    if builtin:
        # Naming them, not counting them. With nothing taught yet the whole answer
        # was 「另外還有 5 個內建技能。」 - 「另外」 with nothing before it, and the skills
        # that actually do the work (台灣房仲專業助理 among them) never mentioned. A
        # capability the owner cannot see is one they cannot use.
        heading = "我本來就會的還有：" if taught else "我本來就會的："
        parts.append(heading + chr(10) + chr(10).join(_line(s) for s in builtin))
    return "\n\n".join(parts)


def find_by_name(skills: list[dict], name: str) -> dict | None:
    """Match on the display name or the id, so the user never needs the id."""
    wanted = (name or "").strip().casefold()
    if not wanted:
        return None
    for skill in skills:
        for field in ("name", "id"):
            value = str(skill.get(field) or "").strip().casefold()
            if value and (value == wanted or wanted in value or value in wanted):
                return skill
    return None
