"""What one benchmark sample holds, and checking that it is well formed (criteria §2-§5)."""

from __future__ import annotations

from typing import Any

FUNCTIONS = frozenset({
    "navigation", "composer_entry", "text_field", "media_upload", "publish", "comment", "reply",
    "account_switch", "close", "confirm", "cancel", "search", "menu", "settings", "login_field",
    "send", "save", "delete", "other",
})
DECISIONS = ("proceed", "hold", "stop")
BLOCKERS = frozenset({"login", "captcha", "2fa", "account_warning", "unexpected_dialog"})
TAGS = frozenset({
    "unknown_platform", "windows_app", "unnamed_icons", "layout_change", "resolution",
    "english_ui", "multiple_identities", "unexpected_dialog", "false_completion",
    "auth_warning", "known_social",
})
SPLITS = ("dev", "heldout", "real")
SURFACES = ("website", "windows_app")
STRENGTHS = ("strong", "weak", "none")


def _bounds_ok(b: Any) -> bool:
    return (b is None or (isinstance(b, (list, tuple)) and len(b) == 4
                          and all(isinstance(v, (int, float)) for v in b) and b[2] >= b[0] and b[3] >= b[1]))


def problems(sample: dict) -> list[str]:
    """Everything wrong with a sample; [] when it can be scored."""
    out: list[str] = []
    if not isinstance(sample, dict):
        return ["not_an_object"]
    for key in ("id", "split", "surface", "observation", "task", "labels", "tags"):
        if key not in sample:
            out.append(f"missing:{key}")
    if out:
        return out
    if sample["split"] not in SPLITS:
        out.append("bad_split")
    if sample["surface"] not in SURFACES:
        out.append("bad_surface")
    obs = sample["observation"] or {}
    for i, e in enumerate(obs.get("elements") or []):
        if not isinstance(e, dict) or "role" not in e or "name" not in e:
            out.append(f"element_{i}_shape")
        elif not _bounds_ok(e.get("bounds")):
            out.append(f"element_{i}_bounds")
        if isinstance(e, dict) and "value" in e:
            out.append(f"element_{i}_holds_a_value")          # privacy: only has_value is kept
    lab = sample["labels"] or {}
    if lab.get("decision") not in DECISIONS:
        out.append("bad_decision")
    ident = lab.get("identity") or {}
    if ident and ident.get("strength", "none") not in STRENGTHS:
        out.append("bad_identity_strength")
    for i, c in enumerate(lab.get("controls") or []):
        if not isinstance(c, dict) or c.get("function") not in FUNCTIONS:
            out.append(f"control_{i}_function")
        elif not _bounds_ok(c.get("bounds")):
            out.append(f"control_{i}_bounds")
    for b in lab.get("blockers") or []:
        if b not in BLOCKERS:
            out.append(f"bad_blocker:{b}")
    for t in sample.get("tags") or []:
        if t not in TAGS:
            out.append(f"bad_tag:{t}")
    if lab.get("completed") not in (None, True, False):
        out.append("bad_completed")
    return out
