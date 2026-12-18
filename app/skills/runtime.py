"""Runtime skill selection and prompt injection.

Installed skills are guidance only. They never bypass the single agent loop,
registry, safety gate, confirmation policy, or verification gate.
"""

from __future__ import annotations

from typing import Any

from app.skills import catalog, store


MAX_SKILL_CHARS = 1800


def select_for_task(text: str, understanding: dict | None = None, *, limit: int = 3) -> list[dict[str, Any]]:
    q = _query(text, understanding)
    installed: list[tuple[int, dict[str, Any]]] = []
    for skill in store.list_skills():
        if not skill.get("enabled") or skill.get("error"):
            continue
        score = _score(q, skill)
        if score > 0:
            installed.append((score, skill))
    installed.sort(key=lambda item: (-item[0], item[1]["id"]))
    if installed:
        return [{**skill, "score": score, "installed": True} for score, skill in installed[:limit]]
    return [{**skill, "installed": False} for skill in catalog.suggest(q, limit=limit)]


def triggered_skill(text: str) -> dict[str, Any] | None:
    """The installed skill whose trigger phrase the user just said, if any.

    A taught skill was installed with its trigger 「下班了」, and saying 「下班了」 got
    「辛苦了」 back: the message named no work the classifier knew, so the turn ran
    without tools and the skill's steps could not be carried out. Saying a phrase
    the user taught is asking for that work.
    """
    compact = "".join(str(text or "").lower().split())
    if not compact:
        return None
    try:
        skills = store.list_skills()
    except Exception:  # noqa: BLE001 - a broken skill folder must not break routing
        return None
    for skill in skills:
        if not skill.get("enabled") or skill.get("error"):
            continue
        for trigger in _triggers_of(skill):
            phrase = "".join(str(trigger).lower().split())
            if len(phrase) >= 2 and phrase in compact:
                return skill
    return None


def _triggers_of(skill: dict[str, Any]) -> list[str]:
    """What calls this skill: its own triggers, else its name.

    Marketplace skills published before triggers existed carry none, so 「早報」 found
    the installed 早報 skill and 「幫我做今天的早報」 did not - the name was only matched
    when it was the whole sentence. The name is what people call a skill by.
    """
    triggers = [str(t) for t in (skill.get("triggers") or []) if str(t).strip()]
    if triggers:
        return triggers
    name = str(skill.get("name") or "").strip()
    return [name] if len("".join(name.split())) >= 2 else []


def context_note(text: str, understanding: dict | None = None) -> str:
    selected = select_for_task(text, understanding, limit=2)
    if not selected:
        return ""
    lines = [
        "Skill hints:",
        "Use these only as workflow guidance. Do not bypass tools, safety, confirmation, or verification.",
    ]
    for item in selected:
        kind = "installed" if item.get("installed") else "catalog suggestion"
        lines.append(f"- {item['id']}: {item.get('name', '')} ({kind})")
        if item.get("installed"):
            try:
                detail = store.read_skill(item["id"])
                body = (detail.get("instructions") or "").strip()
                if body:
                    lines.append(body[:MAX_SKILL_CHARS])
            except Exception as exc:  # noqa: BLE001
                lines.append(f"  skill unavailable: {type(exc).__name__}")
        else:
            lines.append(f"  {item.get('description', '')}")
    return "\n".join(lines)


def _query(text: str, understanding: dict | None) -> str:
    u = understanding or {}
    parts = [text or "", u.get("intent", ""), u.get("content_task_level", "")]
    tr = u.get("target_resolution") or {}
    parts.extend([tr.get("task_type", ""), tr.get("platform", ""), tr.get("target_site", "")])
    return " ".join(str(x) for x in parts if x)


def _score(query: str, skill: dict[str, Any]) -> int:
    q = (query or "").lower()
    compact_q = "".join(q.split())
    triggers = [
        str(item).strip().lower()
        for item in _triggers_of(skill)
        if str(item).strip()
    ]
    hay = " ".join([
        str(skill.get("id", "")),
        str(skill.get("name", "")),
        str(skill.get("description", "")),
        " ".join(triggers),
    ]).lower()
    score = 0
    for trigger in triggers:
        compact_trigger = "".join(trigger.split())
        if compact_trigger and compact_trigger in compact_q:
            score += 8 + min(len(compact_trigger), 8)

    normalized = q
    for sep in ("，", "。", "、", "；", ";", ":", "：", "？", "?", "/", "\\", "|", "\n"):
        normalized = normalized.replace(sep, " ")
    for token in normalized.split():
        if len(token) >= 2 and token in hay:
            score += 2
    return score
