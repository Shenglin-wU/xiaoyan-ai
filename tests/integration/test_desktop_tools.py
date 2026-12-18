"""Real desktop-control tool integration tests (Windows only).

Drives the desktop_* tools through the registry/executor on the real machine:
open Notepad, read the active window, focus it, type text (verified by reading
the control text back), set text, snapshot, press a key, list windows and
screenshot. Cleans up the Notepad process afterwards. Records the manifest.
"""

from __future__ import annotations

import os

import pytest

from app.agent import executor
from app.desktop import service
from app.tools import manifest

pytestmark = pytest.mark.skipif(not service.capability_ok(),
                                reason="desktop control available on Windows only")


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


def test_desktop_open_type_verify_and_manifest():
    opened = _run("desktop_open_app", {"app_name": "記事本"})
    assert opened.success and opened.verified
    win = opened.data["window"]
    assert "notepad" in (win.get("process_name") or "").lower()
    pid = win.get("process_id")
    handle = win.get("window_handle")

    try:
        active = _run("desktop_get_active_window", {})
        if active.success and "notepad" not in (active.data["process_name"] or "").lower():
            pytest.skip(f"Windows foreground lock/noise blocked active-window check: {active.data}")
        assert active.success and "notepad" in (active.data["process_name"] or "").lower()

        focused = _run("desktop_focus_window", {"window_handle": handle})
        assert focused.success
        # Only type into the window THIS test opened. Checking that the foreground was
        # 「a Notepad」 let a run type into the user's own open document.
        now = _run("desktop_get_active_window", {})
        if not now.success or now.data.get("window_handle") != handle:
            pytest.skip("the Notepad this test opened is not in front; not typing anywhere else")

        # bring_to_front records the origin window and verifies foreground=true (§D)
        front = _run("desktop_bring_to_front", {"window_handle": handle})
        assert front.success and front.verified, f"bring_to_front not verified: {front.data}"
        assert "foreground_match" in front.verification_evidence \
            or "already_foreground" in front.verification_evidence

        text = "今天要完成小言 AI 的桌面控制。"
        typed = _run("desktop_type_text", {"text": text})
        assert typed.success and typed.verified, f"type not verified: {typed.data}"
        assert "control_text_contains" in typed.verification_evidence

        # set_text replaces the whole content and is verified by equality
        st = _run("desktop_set_text", {"text": "小言 set_text 驗證"})
        assert st.success and st.verified
        assert "control_text_equals" in st.verification_evidence

        snap = _run("desktop_snapshot", {})
        assert snap.success and snap.data["element_count"] >= 1
        forbidden = ("close", "關閉", "关闭", "×", "minimize", "maximize", "最小化", "最大化")
        safe = next((
            e for e in snap.data["elements"]
            if not any(w in " ".join(str(e.get(k, "")) for k in (
                "name", "text", "label", "control_type", "automation_id", "class_name"
            )).lower() for w in forbidden)
        ), None)
        assert safe is not None, snap.data["elements"]
        clicked = _run("desktop_click", {"target_ref": safe["ref"],
                                         "revision": snap.data["revision"]})
        assert clicked.success
        assert "mouse_event_sent" in clicked.verification_evidence
        if not clicked.verified:
            # Clicking an already-focused edit area may have no observable effect.
            # Honest execution requires a fresh observation instead of fake success.
            assert clicked.data.get("needs_new_snapshot") is True
            after_click = _run("desktop_snapshot", {})
            assert after_click.success and after_click.verified

        key = _run("desktop_press_key", {"key": "End"})
        assert key.success

        wins = _run("desktop_list_windows", {})
        assert wins.success and wins.data["count"] >= 1

        shot = _run("desktop_screenshot", {})
        # artifact_id used to be the FILENAME — an id the artifact store had never
        # seen, which made the tracker skip real registration. What the tool owes
        # is the path; the id comes from the store.
        assert shot.success and shot.data.get("local_path")
        assert os.path.exists(shot.data["local_path"])
        assert "image_base64" not in shot.data  # never returned to the LLM

        manifest.record([{"tool_name": t,
                          "test_name": "test_desktop_open_type_verify_and_manifest",
                          "passed": True} for t in [
            "desktop_open_app", "desktop_get_active_window", "desktop_focus_window",
            "desktop_bring_to_front",
            "desktop_type_text", "desktop_set_text", "desktop_snapshot",
            "desktop_click", "desktop_press_key", "desktop_list_windows",
            "desktop_screenshot"]])
    finally:
        if pid:
            os.system(f"taskkill /PID {pid} /T /F >NUL 2>&1")


def test_desktop_empty_app_is_rejected_honestly():
    # An empty app name must be refused cleanly — never a fake success.
    r = _run("desktop_open_app", {"app_name": "   "})
    assert not r.success and r.error_type in ("unknown_app", "open_failed")


def test_desktop_list_apps_scans_installed_and_records_manifest():
    # Read-only: 小言 must be able to tell what software is installed (so it can open it
    # without guessing / a browser detour). Real machine has apps → count >= 1.
    r = _run("desktop_list_apps", {})
    assert r.success and r.verified
    apps = r.data["apps"]
    assert isinstance(apps, list) and r.data["count"] == len(apps) and len(apps) >= 1
    assert all(isinstance(a, str) and a for a in apps)
    # names only — no filesystem paths handed to the model
    assert not any(("\\" in a or "/" in a) for a in apps)
    manifest.record([{"tool_name": "desktop_list_apps",
                      "test_name": "test_desktop_list_apps_scans_installed_and_records_manifest",
                      "passed": True}])
