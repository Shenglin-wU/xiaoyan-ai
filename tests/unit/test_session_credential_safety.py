"""S2-3 hard gate — the user's FB credentials and login session are untouchable.

This locks three guarantees so a future change cannot silently regress them:

  1. 小言 never touches the account/password. There is NO auto-login code path,
     and the login session lives in `runtime/browser_profile`, which is a sealed
     zone for the file tools.
  2. The browser profile (cookies / session) is in the safe zone: a file tool
     READ is blocked by the read blacklist, and WRITE / MOVE / RECYCLE / DELETE
     are blocked by the white-wall — through the real `safety.evaluate` verdict
     the loop uses, not just the helper predicates.
  3. No code exports the session: there is no Playwright cookie/storage dump
     (`context.cookies()` / `storage_state` / `add_cookies`) anywhere in `app/`.
     This is an architectural assertion (like the no-hardcoded-model test) so the
     leak vector can never be reintroduced without a failing test.

All pure / offline — no browser, no network.
"""

from __future__ import annotations

import re
from pathlib import Path

from app import paths
from app.agent import safety


# A few representative artifacts inside the real Chromium profile dir.
_PROFILE_FILES = [
    paths.BROWSER_PROFILE_PATH / "Default" / "Cookies",
    paths.BROWSER_PROFILE_PATH / "Default" / "Login Data",
    paths.BROWSER_PROFILE_PATH / "Default" / "Network" / "Cookies",
    paths.BROWSER_PROFILE_PATH / "Local State",
]


# ── 2a. READ of the session/profile is blocked (predicate + real evaluate) ───
def test_read_block_predicate_covers_whole_profile():
    assert safety.is_read_blocked(str(paths.BROWSER_PROFILE_PATH))
    for f in _PROFILE_FILES:
        assert safety.is_read_blocked(str(f)), f


def test_evaluate_file_read_of_session_is_blocked():
    # Even with the whole user home authorized as a workspace, a READ of the
    # browser profile must be refused by the blacklist (reason read_path_blocked).
    home = str(Path.home())
    for tool in ("file_read", "file_read_document", "file_get_info", "file_list"):
        v = safety.evaluate(tool, {"path": str(_PROFILE_FILES[0])}, allowed_roots=[home])
        assert not v["allow"], (tool, v)
        assert v["reason"] == "read_path_blocked", (tool, v)


# ── 2b. WRITE / MOVE / RECYCLE / DELETE of the profile is blocked ────────────
def test_is_forbidden_path_covers_profile():
    assert safety.is_forbidden_path(str(paths.BROWSER_PROFILE_PATH))
    assert safety.is_forbidden_path(str(_PROFILE_FILES[0]))


def test_evaluate_write_move_recycle_delete_of_session_blocked():
    target = str(_PROFILE_FILES[0])
    home = str(Path.home())
    # write / recycle / delete onto the protected profile → blocked, never allowed
    for tool in ("file_write", "file_move_to_recycle_bin", "file_delete"):
        v = safety.evaluate(tool, {"path": target}, allowed_roots=[home])
        assert not v["allow"], (tool, v)
    # move with the profile as source OR destination → blocked
    v_src = safety.evaluate("file_move", {"src": target, "dst": str(Path.home() / "x")},
                            allowed_roots=[home])
    v_dst = safety.evaluate("file_move", {"src": str(Path.home() / "x"), "dst": target},
                            allowed_roots=[home])
    assert not v_src["allow"] and not v_dst["allow"]


# ── 1. blacklist overrides the allow-list (defence in depth) ─────────────────
def test_read_blacklist_overrides_allow_list_for_session():
    # Worst case: the profile dir itself is (absurdly) offered as an allowed root,
    # so within_workspace says "inside the workspace". The read must STILL be
    # blocked — the blacklist wins over the allow-list, so no workspace
    # misconfiguration can ever expose cookies/session.
    target = str(_PROFILE_FILES[0])
    assert safety.within_workspace(target, [str(paths.BROWSER_PROFILE_PATH)])
    v = safety.evaluate("file_read", {"path": target},
                        allowed_roots=[str(paths.BROWSER_PROFILE_PATH)])
    assert not v["allow"] and v["reason"] == "read_path_blocked"


# ── 3. no session-export code anywhere in app/ (architectural lock) ──────────
# Playwright cookie/storage dump APIs — the only realistic session-leak vectors.
_EXPORT_PATTERNS = (
    re.compile(r"\.cookies\s*\("),       # context.cookies() / page.context.cookies()
    re.compile(r"\bstorage_state\b"),    # context.storage_state(path=...)
    re.compile(r"\.add_cookies\s*\("),   # importing cookies into a context
)


def test_no_session_export_apis_in_app_source():
    app_dir = paths.PROJECT_ROOT / "app"
    offenders: list[str] = []
    for py in app_dir.rglob("*.py"):
        text = py.read_text(encoding="utf-8", errors="ignore")
        for pat in _EXPORT_PATTERNS:
            for m in pat.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                offenders.append(f"{py.relative_to(paths.PROJECT_ROOT)}:{line} -> {pat.pattern}")
    assert not offenders, (
        "Session-export API found — 小言 must never dump cookies/storage:\n"
        + "\n".join(offenders))
