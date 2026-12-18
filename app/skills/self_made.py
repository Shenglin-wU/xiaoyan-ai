"""Skills 小言 makes for itself: a name, the phrases that call it, and the way to do it.

「我希望他也能自己生成 AI 助理」 - 小言 could be taught a skill in one fixed sentence
shape (「教你一個技能，叫X，內容是Y」) and could offer to keep a request it had seen
three times, but it could not build one itself when asked in ordinary words, and the
offer kept only the sentence, not how the job had been done. This is the one place a
self-made skill is checked and installed, for the create_skill tool and for the yes to
that offer alike.

Installed locally only. Sharing to the marketplace stays a separate, asked-for step.
"""

from __future__ import annotations

import re
from typing import Any, Optional

MIN_TRIGGER = 3
MAX_TRIGGER = 20
# A trigger is matched as a substring of whatever the owner says next. Words that
# appear in ordinary requests would hand those requests to the skill.
_FILLER = re.compile(r"幫我|幫忙|一下|請|麻煩|今天|現在|那個|這個|可以|我要|我想|你|我|的|了|嗎|吧")


def _compact(text: str) -> str:
    return "".join(str(text or "").lower().split()).strip("「」『』\"'。，,.!！?？")


def clean_triggers(raw) -> tuple[list[str], list[str]]:
    """(usable triggers, rejected ones with the reason)."""
    if isinstance(raw, str):
        raw = re.split(r"[、,，/\n]+", raw)
    keep, rejected = [], []
    for item in raw or []:
        phrase = _compact(item)
        if not phrase or phrase in keep:
            continue
        if not MIN_TRIGGER <= len(phrase) <= MAX_TRIGGER:
            rejected.append(f"「{phrase}」長度要 {MIN_TRIGGER}–{MAX_TRIGGER} 個字")
            continue
        if len(_FILLER.sub("", phrase)) < 2:
            rejected.append(f"「{phrase}」太像一般說話，會誤觸")
            continue
        keep.append(phrase)
    return keep[:5], rejected


def _clash(triggers: list[str], skill_id: str) -> Optional[str]:
    """The name of another installed skill these phrases would collide with."""
    from app.skills import store

    for skill in store.list_skills():
        if not skill.get("enabled") or skill.get("id") == skill_id:
            continue
        for other in skill.get("triggers") or []:
            other = _compact(other)
            if len(other) < 2:
                continue
            if any(t == other or t in other or other in t for t in triggers):
                return str(skill.get("name") or skill.get("id"))
    return None


def create(*, name: str, triggers, instructions: str, description: str = "") -> dict[str, Any]:
    """Check and install one self-made skill. Returns {ok, skill?, reason?, message}."""
    from app.agent import safety
    from app.skills import catalog, store

    name = str(name or "").strip()[:20]
    instructions = str(instructions or "").strip()
    if not name:
        return {"ok": False, "reason": "no_name", "message": "技能要有名字。"}
    if len(instructions) < 10:
        return {"ok": False, "reason": "no_instructions",
                "message": "要寫清楚這個技能每一步要做什麼，我才知道怎麼照做。"}
    usable, rejected = clean_triggers(triggers or [name])
    if not usable:
        return {"ok": False, "reason": "no_usable_trigger",
                "message": "叫它的說法不能用：" + "；".join(rejected or ["沒有給"])}
    blocked = safety.screen_skill_text(f"{name} {instructions}")
    if blocked:
        return {"ok": False, "reason": "unsafe",
                "message": "這個技能指向受保護的系統位置，我不能把它存起來。"}
    skill_id = catalog._safe_id(name)          # the id generate_candidate will give it
    clash = _clash(usable, skill_id)
    if clash:
        return {"ok": False, "reason": "trigger_taken",
                "message": f"「{usable[0]}」這類說法已經會叫出技能「{clash}」，換一個說法比較不會搞混。"}
    replaced = any(s.get("id") == skill_id for s in store.list_skills())
    candidate = catalog.generate_candidate(prompt=instructions, name=name,
                                           description=str(description or "").strip(),
                                           triggers=usable)
    res = store.install_from_local(candidate.get("candidate_dir", ""), owner_confirmed=True)
    if not (isinstance(res, dict) and res.get("ok")):
        return {"ok": False, "reason": "install_failed", "message": "技能沒有存成功，我沒有改動其他東西。"}
    installed = res.get("installed") or {}
    # Read back: a skill that is not listed afterwards was not made.
    listed = next((s for s in store.list_skills() if s.get("id") == installed.get("id")), None)
    if not listed:
        return {"ok": False, "reason": "not_listed", "message": "技能存了但讀不回來，我不當它存在。"}
    calls = "、".join(f"「{t}」" for t in usable)
    return {"ok": True, "skill": listed, "triggers": usable, "replaced": replaced,
            "rejected": rejected,
            "message": (f"我做好一個技能「{listed.get('name') or name}」"
                        f"{'（取代了同名的舊版）' if replaced else ''}。以後你說{calls}，我就照這套做法跑。"
                        "不想要了說「刪掉這個技能」就好。")}


def method_from_steps(steps) -> str:
    """How a job was just done, from the turn's own steps, as instructions to repeat it."""
    lines = []
    for step in steps or []:
        if not step.get("success") or not step.get("tool") or step.get("tool") == "request_tools":
            continue
        summary = str(step.get("summary") or "").strip().replace("\n", " ")
        lines.append(f"{len(lines) + 1}. 用 {step['tool']}" + (f"：{summary[:90]}" if summary else ""))
    return "\n".join(lines[:8])
