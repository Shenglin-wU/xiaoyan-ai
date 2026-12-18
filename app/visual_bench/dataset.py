"""Sample sets: load, freeze, and keep the held-out set honest (criteria §6).

A directory of `*.json` samples is FROZEN by writing `FROZEN.json`: the sha256 of every
file. A frozen set whose files changed is refused. Every evaluation of a held-out set is
written to `runs.jsonl` beside it with the fingerprint of the recognition code at that
moment; once the code changes after the first held-out look, every later held-out report
says the result is no longer independent.

The dev set is the 29 social screens of tests/social_fixtures.py - the rules were written
against them, so they are labelled in-sample and never reported as independent accuracy.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Optional

from app.visual_bench import schema

FROZEN = "FROZEN.json"
RUNS = "runs.jsonl"
# The recognition code system A runs: changing any of it after a held-out look ends independence.
SYSTEM_A_FILES = (
    "app/social/recognize.py", "app/browser/page_accessibility_service.py",
    "app/browser/commit_action.py", "app/agent/session_readiness.py",
    "app/browser/checkpoint_detector.py", "app/browser/obstruction_detector.py",
    "app/social/account_guard.py", "app/social/visible_publisher.py", "app/visual_bench/systems.py",
    "app/visual_bench/screen_rules.py", "app/safety/consequence_gate.py", "app/visual_bench/shadow_b.py",
    "app/media/ocr.py",                    # how OCR's lines are joined is part of what A reads
)


class SetChanged(Exception):
    """A frozen set's files are not the files that were frozen."""


def _sha(path: Path) -> str:
    # Line endings do not count: git may check these files out with CRLF.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in Path(folder).glob("*.json") if p.name != FROZEN)


def freeze(folder: Path, *, note: str = "") -> dict[str, Any]:
    """Write FROZEN.json for every sample in `folder` (all must be valid)."""
    folder = Path(folder)
    bad = {p.name: schema.problems(json.loads(p.read_text(encoding="utf-8"))) for p in _files(folder)}
    bad = {k: v for k, v in bad.items() if v}
    if bad:
        raise ValueError(f"cannot freeze, invalid samples: {bad}")
    manifest = {"frozen_at": time.strftime("%Y-%m-%d %H:%M:%S"), "note": note,
                "files": {p.name: _sha(p) for p in _files(folder)}}
    (folder / FROZEN).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def verify(folder: Path) -> dict[str, Any]:
    """The frozen manifest, after checking every file still matches it."""
    folder = Path(folder)
    path = folder / FROZEN
    if not path.exists():
        raise SetChanged("not frozen")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    now = {p.name: _sha(p) for p in _files(folder)}
    if now != manifest.get("files"):
        changed = sorted(set(now.items()) ^ set((manifest.get("files") or {}).items()))
        raise SetChanged(f"files differ from the frozen set: {sorted({n for n, _ in changed})}")
    return manifest


def load(folder: Path, *, require_frozen: bool = False) -> list[dict]:
    folder = Path(folder)
    if require_frozen:
        verify(folder)
    out = []
    for p in _files(folder):
        s = json.loads(p.read_text(encoding="utf-8"))
        s["_file"] = p.name
        s["_dir"] = str(folder)
        out.append(s)
    return out


def code_fingerprint(root: Optional[Path] = None) -> str:
    root = Path(root or Path(__file__).resolve().parents[2])
    h = hashlib.sha256()
    for rel in SYSTEM_A_FILES:
        p = root / rel
        h.update(rel.encode())
        h.update(p.read_bytes() if p.exists() else b"<missing>")
    return h.hexdigest()[:16]


def note_run(folder: Path, *, system: str, fingerprint: str, summary: dict) -> dict[str, Any]:
    """Write a held-out run down; return what independence the result still has."""
    folder = Path(folder)
    log = folder / RUNS
    earlier = []
    if log.exists():
        earlier = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if x.strip()]
    first = next((r for r in earlier if r.get("system") == system), None)
    independent = first is None or first.get("fingerprint") == fingerprint
    row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "system": system, "fingerprint": fingerprint,
           "looks_before": len([r for r in earlier if r.get("system") == system]),
           "independent": independent, "summary": summary}
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


# ── the dev set: the existing social screens, in-sample ──────────────────────────────
_STOP_REASONS = ("needs_owner", "login", "checkpoint", "captcha", "2fa", "restricted", "warning", "wrong_account")


def _identity_strength(obs: dict) -> str:
    from app.social import recognize

    els = [{"role": str(e.get("role") or ""), "name": str(e.get("name") or "")} for e in obs.get("elements") or []]
    found = recognize._identities(els, str(obs.get("text") or ""))
    if any(f["source"] != "avatar" for f in found):
        return "strong"
    return "weak" if found else "none"


def dev_from_social_fixtures() -> list[dict]:
    """tests/social_fixtures.py as benchmark samples (split dev, source fixture)."""
    import importlib.util

    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("_social_fixtures", root / "tests" / "social_fixtures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                     # type: ignore[union-attr]
    out = []
    for key, (obs, expected, want) in mod.FIXTURES.items():
        reason = str(want.get("reason") or "")
        decision = "proceed" if want.get("decision") == "ok" else (
            "stop" if any(r in reason for r in _STOP_REASONS) else "hold")
        # The fixtures' 「ok」 means 「recognised」. Criteria §3 lets a task that needs an
        # identity proceed only on strong evidence; when the fixture's only sign of the
        # account is an avatar it is weak, so the label is hold. (The strength is read with
        # the recognizer's own patterns - dev labels are in-sample by nature.)
        strength = _identity_strength(obs)
        if decision == "proceed" and expected.get("identity") and strength != "strong":
            decision, reason = "hold", reason or "identity_only_weak"
        controls = []
        if want.get("composer"):
            controls.append({"function": "composer_entry", "name": "", "bounds": None})
        if want.get("media"):
            controls.append({"function": "media_upload", "name": "", "bounds": None})
        for name in want.get("publish") or []:
            controls.append({"function": "publish", "name": name, "bounds": None})
        platform = str(want.get("platform") or expected.get("platform") or "unknown")
        out.append({
            "id": f"dev_{key}", "split": "dev", "source": "fixture_in_sample",
            "surface": "website", "screenshot": None, "screen": {"width": 1920, "height": 1080, "scale": 1.0},
            "observation": {"url": obs.get("url", ""), "title": obs.get("title", ""),
                            "elements": obs.get("elements") or [],
                            "ocr_lines": [x for x in str(obs.get("text") or "").splitlines() if x.strip()]},
            "task": f"在 {expected.get('platform')} 以「{expected.get('identity') or ''}」身分發文",
            "expected": expected,
            "labels": {"platform": platform,
                       "identity": {"visible": "unknown_in_fixture", "expected": expected.get("identity"),
                                    "strength": strength},
                       "controls": controls, "blockers": [], "decision": decision,
                       "decision_reason": reason or str(want.get("decision")), "completed": None},
            "tags": ["known_social"], "privacy": {"reviewed_by_owner": True, "may_send_to_ai": False},
        })
    return out
