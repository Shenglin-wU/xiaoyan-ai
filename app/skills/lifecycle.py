"""Controlled learning lifecycle for user-taught skills.

Only verified outcomes may become drafts. Drafts are privacy-cleaned and stay
disabled until the owner explicitly approves them. Installed guidance still
runs through the normal router, safety, interrupt, and verification layers.
"""

from __future__ import annotations

import difflib
import json
import re
import uuid
from pathlib import Path
from typing import Any

from app import paths
from app.skills import store

_PRIVATE_PATTERNS = (
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("secret", re.compile(r"(?i)\b(password|passwd|token|api[_ -]?key|cookie|secret)\b\s*[:=]\s*\S+")),
    ("bearer", re.compile(r"(?i)Bearer\s+[A-Za-z0-9._~+/=-]+")),
    ("card", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    ("path", re.compile(r"[A-Za-z]:\\[^\r\n]+")),
)


def sanitize_text(value: str) -> tuple[str, list[str]]:
    text = str(value or "")
    findings: list[str] = []
    for kind, pattern in _PRIVATE_PATTERNS:
        text, count = pattern.subn(f"<{kind}_removed>", text)
        if count:
            findings.append(kind)
    return text, sorted(set(findings))


def create_verified_candidate(*, outcome: dict[str, Any], skill: dict[str, Any],
                              instructions: str, trigger: str) -> dict[str, Any]:
    verified = bool(outcome.get("verified") and outcome.get("success"))
    if not verified:
        return {"ok": False, "reason": "verified_success_required"}
    clean_instructions, findings = sanitize_text(instructions)
    clean_trigger, trigger_findings = sanitize_text(trigger)
    if not clean_instructions.strip() or not clean_trigger.strip():
        return {"ok": False, "reason": "empty_after_privacy_cleanup"}
    sid = str(skill.get("id") or "").strip()
    if not re.match(r"^[a-z][a-z0-9_-]{2,63}$", sid):
        return {"ok": False, "reason": "invalid_skill_id"}
    paths.ensure_dirs()
    draft = paths.SKILL_DRAFTS_PATH / f"{sid}__learned_{uuid.uuid4().hex[:8]}"
    draft.mkdir(parents=True, exist_ok=False)
    manifest = {
        "id": sid,
        "name": str(skill.get("name") or sid),
        "description": str(skill.get("description") or ""),
        "version": str(skill.get("version") or "0.1.0"),
        "author": str(skill.get("author") or "local_owner"),
        "permissions": list(skill.get("permissions") or []),
        "allowed_tools": list(skill.get("allowed_tools") or []),
        "triggers": [clean_trigger],
        "applicability": list(skill.get("applicability") or []),
        "success_conditions": list(skill.get("success_conditions") or []),
        "fallback": str(skill.get("fallback") or "general_agent"),
        "risk": str(skill.get("risk") or "low"),
        "enabled": False,
        "generated_from": "verified_success",
    }
    (draft / store.MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    (draft / store.README).write_text(clean_instructions, encoding="utf-8")
    return {
        "ok": True,
        "candidate_dir": str(draft),
        "skill": manifest,
        "privacy_findings_removed": sorted(set(findings + trigger_findings)),
        "requires_owner_confirmation": True,
    }


def approve_candidate(source_dir: str, *, owner_confirmed: bool = False) -> dict[str, Any]:
    if not owner_confirmed:
        return {"ok": False, "reason": "owner_confirmation_required"}
    source = Path(source_dir).expanduser().resolve()
    preview = store.inspect_candidate(str(source))
    if not preview.get("ok"):
        return preview
    manifest_path = source / store.MANIFEST
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["enabled"] = True
    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return store.install_from_local(str(source), owner_confirmed=True)


def diff_candidate(skill_id: str, source_dir: str) -> dict[str, Any]:
    current = store.read_skill(skill_id)
    source = Path(source_dir).expanduser().resolve()
    candidate = store.inspect_candidate(str(source))
    if not candidate.get("ok"):
        return candidate
    old = str(current.get("instructions") or "").splitlines()
    new = (source / store.README).read_text(encoding="utf-8").splitlines()
    return {"ok": True, "skill_id": skill_id, "diff": list(difflib.unified_diff(
        old, new, fromfile="installed", tofile="candidate", lineterm=""
    ))}
