"""Is this file dialog the test's own? - for the P0f upload-dialog test only (2026-12-02, after 16:45).

At 16:45 the page proved its file input was activated and a #32770 owned by the test's Chrome
window appeared - in a process the test's Chrome had started, not in its main process. The test's
detector took only the main process, so B0 stayed incomplete. This module is the corrected
detector. It is used by the session (tests/integration/p0f_live_operation) and the separate
cleanup (scripts/p0f_live_cleanup.py); the P0f production code is not touched.

A dialog is the test's own in exactly two cases:

  A  main   a #32770 of the test Chrome's main process (pid AND creation time of the proven
            launch), owned (the system's GW_OWNER, to its root) by the proven test window;
  B  child  a #32770 of a process that is a descendant of that same main process, where EVERY
            one of these holds:
              1. ancestry: each step's parent is the next process, read from the system's process
                 table, up to the main process; no step's parent was created after its child
                 (a reused parent id), at most MAX_DEPTH steps, never through another program;
              2. program and role: the same executable file as the test Chrome (full path), a
                 Chrome child role (`--type=` on its command line), and - when its command line
                 names a profile - the test's own isolated profile;
              3. id and creation time: read now and compared again before every operation (a pid
                 that is reused has another creation time);
              4. owner: GW_OWNER's root is the proven test window;
              5. it appeared after the click: not in the windows seen just before it, and the page
                 reported the file input activated;
              6. the session: the test Chrome is still the proven launch (pid, start, program,
                 profile), checked by the caller;
              7. re-checked immediately before every operation (`still_ours`).
Never because of a name like chrome.exe, a title, or appearing recently. Anything not proven is
refused, with the reason. Nothing here sends input; it reads windows and the process table.
Command lines are read only for the dialog's process and its ancestors up to the test Chrome, and
are not kept - only the role and whether the profile matches.
"""

from __future__ import annotations

import ntpath
from typing import Optional

MAX_DEPTH = 6
START_TOLERANCE_S = 0.5        # a child is never created before its parent; clocks are read apart
SAME_START_S = 0.001


def _norm(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(str(path or ""))) if path else ""


def _role(cmdline: str) -> str:
    for part in str(cmdline or "").split():
        p = part.strip('"')
        if p.startswith("--type="):
            return p[len("--type="):]
    return ""


# ---- reading (counted reads under the guard; no input) -----------------------------------------
def _user32():
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32")
    H, D, U = wintypes.HWND, wintypes.DWORD, wintypes.UINT
    u.GetWindow.argtypes, u.GetWindow.restype = [H, U], H
    u.GetAncestor.argtypes, u.GetAncestor.restype = [H, U], H
    u.IsWindow.argtypes = [H]
    u.GetWindowThreadProcessId.argtypes, u.GetWindowThreadProcessId.restype = [H, ctypes.POINTER(D)], D
    u.GetClassNameW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
    return u


def read_facts(handle, *, stop_at: int) -> dict:
    """What the system says about one window and its process line up to `stop_at` (the test
    Chrome's main process). Reads only; command lines only for that line, and not kept whole."""
    import ctypes
    from ctypes import wintypes

    from app.bootstrap import procs
    from tests.integration import live_session_guard as guard

    u = _user32()
    h = int(handle or 0)
    if not h or not u.IsWindow(h):
        return {"exists": False}
    buf = ctypes.create_unicode_buffer(64)
    u.GetClassNameW(h, buf, 64)
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    owner = int(u.GetWindow(h, 4) or 0)                                  # GW_OWNER
    owner_root = int(u.GetAncestor(owner, 2) or owner) if owner else 0   # GA_ROOT
    table = procs.snapshot()
    chain, p = [], int(pid.value)
    for _ in range(MAX_DEPTH + 1):
        if not p or p not in table:
            chain.append({"pid": p, "missing": True})
            break
        parent = int(table[p][0] or 0)
        entry = {"pid": p, "parent": parent, "image": procs.image_path(p) or "",
                 "started": float(procs.creation_time(p) or 0.0)}
        if p != int(stop_at):
            cmd = procs.command_line(p) or ""
            entry["role"] = _role(cmd)
            entry["profile"] = guard.profile_in(cmd) or ""
        chain.append(entry)
        if p == int(stop_at):
            break
        p = parent
    return {"exists": True, "handle": str(h), "class": buf.value, "pid": int(pid.value), "owner_root": owner_root,
            "chain": chain}


# ---- deciding (pure) -----------------------------------------------------------------------------
def verify(facts: dict, chrome: dict, *, before_windows: Optional[set] = None,
           activated: Optional[bool] = None) -> tuple[bool, str, dict]:
    """(ok, why, proof). `chrome` = the session's proven launch: {handle, pid, proof: {pid, started,
    exe/image, profile}}. `before_windows` / `activated`: given when the dialog is first taken
    (rule 5); left out when it is checked again later or by the cleanup."""
    proof = dict((chrome or {}).get("proof") or {})
    own_handle, own_pid = str((chrome or {}).get("handle") or proof.get("handle") or ""), int(proof.get("pid") or 0)
    own_started = float(proof.get("started") or 0.0)
    own_exe = _norm(proof.get("exe") or proof.get("image") or "")
    own_profile = _norm(proof.get("profile") or "")
    if not facts.get("exists"):
        return False, "dialog_gone", {}
    if facts.get("class") != "#32770":
        return False, "not_a_file_dialog", {}
    if not facts.get("owner_root"):
        return False, "owner_unknown", {}
    if str(facts["owner_root"]) != own_handle:
        return False, "owner_not_the_test_window", {}
    if before_windows is not None and str(facts["handle"]) in {str(h) for h in before_windows}:
        return False, "present_before_the_click", {}
    if activated is not None and not activated:
        return False, "file_input_not_activated", {}
    if not own_pid or not own_started or not own_exe:
        return False, "test_browser_not_proven", {}
    chain = list(facts.get("chain") or [])
    if not chain or chain[0].get("missing"):
        return False, "process_unreadable", {}
    first = chain[0]
    if int(first.get("pid") or 0) != int(facts.get("pid") or 0):
        return False, "process_unreadable", {}
    out = {"handle": str(facts["handle"]), "pid": int(first["pid"]), "started": float(first.get("started") or 0.0),
           "owner_root": str(facts["owner_root"])}
    if int(first["pid"]) == own_pid:
        if abs(float(first.get("started") or 0.0) - own_started) > SAME_START_S:
            return False, "browser_process_changed", {}
        return True, "main", {**out, "case": "main", "chain": [own_pid]}
    # B: a child of the same isolated Chrome.
    if _norm(first.get("image")) != own_exe:
        return False, "executable_differs", {}
    if not first.get("role"):
        return False, "not_a_child_process_role", {}
    if first.get("profile") and _norm(first["profile"]) != own_profile:
        return False, "another_profile", {}
    if float(first.get("started") or 0.0) + START_TOLERANCE_S < own_started:
        return False, "created_before_the_test_browser", {}
    path = [int(first["pid"])]
    for i, entry in enumerate(chain):
        if entry.get("missing") or not float(entry.get("started") or 0.0):
            return False, "ancestry_not_linked", {}
        if int(entry["pid"]) == own_pid:
            if abs(float(entry["started"]) - own_started) > SAME_START_S:
                return False, "browser_process_changed", {}
            return True, "child", {**out, "case": "child", "role": first["role"], "chain": path}
        if i > 0:
            if _norm(entry.get("image")) != own_exe:
                return False, "ancestry_through_another_program", {}
            if entry.get("profile") and _norm(entry["profile"]) != own_profile:
                return False, "another_profile", {}
        if i + 1 >= len(chain) or i + 1 > MAX_DEPTH:
            return False, "ancestry_not_linked", {}
        parent = chain[i + 1]
        if parent.get("missing") or int(parent.get("pid") or 0) != int(entry.get("parent") or -1):
            return False, "ancestry_not_linked", {}
        if float(parent.get("started") or 0.0) > float(entry["started"]) + START_TOLERANCE_S:
            return False, "parent_id_reused", {}
        path.append(int(parent["pid"]))
    return False, "ancestry_not_linked", {}


def still_ours(proof: dict, facts_now: dict, chrome: dict) -> tuple[bool, str]:
    """Rule 7: the same window, the same process (id AND creation time), the same owner, and
    every other rule still holding - read again now."""
    if not proof:
        return False, "no_proof"
    ok, why, now = verify(facts_now, chrome)
    if not ok:
        return False, why
    if now["pid"] != proof["pid"] or abs(now["started"] - proof["started"]) > SAME_START_S:
        return False, "dialog_process_changed"
    if now["handle"] != proof["handle"] or now["owner_root"] != proof["owner_root"] or now["case"] != proof["case"]:
        return False, "dialog_changed"
    return True, now["case"]
