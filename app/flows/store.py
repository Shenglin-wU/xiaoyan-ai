"""Storage for named flows. Holds text and bookkeeping; runs nothing.

A flow is a name plus an ordered list of instructions the owner wrote. Keeping the
steps as plain instructions rather than pinned tool calls is deliberate: the one
agent path decides HOW each step is carried out, exactly as it would for the same
sentence typed by hand, so a stored flow cannot smuggle in a tool the owner would
not have been allowed to invoke directly.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from app.db import database

MAX_STEPS = 12
MAX_STEP_CHARS = 300
MAX_NAME_CHARS = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def normalize_name(name: str) -> str:
    """Names are matched the way people say them: trimmed, and without a trailing
    「流程」 so 「週報」 and 「週報流程」 are the same flow."""
    text = re.sub(r"\s+", "", (name or "").strip())
    text = re.sub(r"(流程|工作流|SOP|sop)$", "", text)
    return text


def _validate(name: str, steps: list[str]) -> tuple[str, list[str]]:
    clean_name = normalize_name(name)
    if not clean_name:
        raise ValueError("flow name required")
    if len(clean_name) > MAX_NAME_CHARS:
        raise ValueError("flow name too long")
    clean_steps = [" ".join(str(s).split()) for s in steps or []]
    clean_steps = [s for s in clean_steps if s]
    if len(clean_steps) < 2:
        # A one-step flow is a single instruction wearing a ceremony. Saying so is
        # more useful than storing it and pretending something was gained.
        raise ValueError("a flow needs at least two steps")
    if len(clean_steps) > MAX_STEPS:
        raise ValueError("too many steps")
    if any(len(s) > MAX_STEP_CHARS for s in clean_steps):
        raise ValueError("a step looks like pasted content, not an instruction")
    return clean_name, clean_steps


def _public(row) -> dict[str, Any]:
    try:
        steps = json.loads(row.steps_json or "[]")
    except (ValueError, TypeError):
        steps = []
    return {
        "id": row.id,
        "name": row.name,
        "steps": [str(s) for s in steps if isinstance(s, (str, int, float))],
        "enabled": bool(row.enabled),
        "run_count": int(row.run_count or 0),
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
        "last_outcome": row.last_outcome or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def save(*, name: str, steps: list[str]) -> dict[str, Any]:
    """Create the flow, or replace the steps of one that already has this name.

    Re-teaching a flow by name is a correction, not a duplicate: two flows called
    「週報」 would make 「跑週報流程」 ambiguous forever.
    """
    from sqlmodel import select

    from app.db.models import Flow

    clean_name, clean_steps = _validate(name, steps)
    database.init_db()
    with database.get_session() as s:
        row = s.exec(select(Flow).where(Flow.name == clean_name)).first()
        replaced = row is not None
        if row is None:
            row = Flow(name=clean_name)
            s.add(row)
        row.steps_json = json.dumps(clean_steps, ensure_ascii=False)
        row.enabled = True
        row.updated_at = _now()
        s.commit()
        s.refresh(row)
        out = _public(row)
    out["replaced"] = replaced
    return out


def list_flows(*, include_disabled: bool = False) -> list[dict[str, Any]]:
    from sqlmodel import select

    from app.db.models import Flow

    database.init_db()
    with database.get_session() as s:
        rows = s.exec(select(Flow)).all()
        out = [_public(r) for r in rows if include_disabled or r.enabled]
    out.sort(key=lambda f: (f["name"] or ""))
    return out


def find(name: str) -> dict[str, Any] | None:
    """Find by the name the user said. Exact match first, then a unique prefix or
    containment, so 「跑週報」 finds 「週報彙整」 when that is the only candidate."""
    wanted = normalize_name(name)
    if not wanted:
        return None
    flows = list_flows()
    for f in flows:
        if f["name"] == wanted:
            return f
    partial = [f for f in flows if wanted in f["name"] or f["name"] in wanted]
    return partial[0] if len(partial) == 1 else None


def delete(name: str) -> dict[str, Any]:
    from sqlmodel import select

    from app.db.models import Flow

    found = find(name)
    if not found:
        return {"ok": False, "reason": "not_found", "name": normalize_name(name)}
    database.init_db()
    with database.get_session() as s:
        row = s.get(Flow, found["id"])
        if row is None:
            return {"ok": False, "reason": "not_found", "name": found["name"]}
        s.delete(row)
        s.commit()
    return {"ok": True, "name": found["name"]}


def record_run(flow_id: int, outcome: str, *, when: datetime | None = None) -> None:
    """Bookkeeping only — never a claim that the flow succeeded."""
    from app.db.models import Flow

    database.init_db()
    try:
        with database.get_session() as s:
            row = s.get(Flow, flow_id)
            if row is None:
                return
            row.run_count = int(row.run_count or 0) + 1
            row.last_run_at = when or _now()
            row.last_outcome = str(outcome or "")[:32]
            row.updated_at = _now()
            s.commit()
    except Exception:  # noqa: BLE001 - bookkeeping must never fail a finished run
        pass
