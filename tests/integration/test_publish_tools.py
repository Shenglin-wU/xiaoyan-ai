"""Real-browser publish tool integration tests (§5-6).

Drives browser_find_primary_commit_action / browser_commit_action /
browser_inspect_dialogs against a generic local publish fixture: finds the
primary publish button (excluding the destructive one), proves a commit is
verified only with real outcome evidence, handles a secondary confirmation, and
that an unauthorized commit is gated by safety. No per-site logic.
"""

from pathlib import Path

import pytest

from app.agent import executor
from app.browser import service
from app.tools import manifest

pytestmark = pytest.mark.skipif(not service.installed(), reason="Playwright not installed")

FIXTURE = (Path(__file__).resolve().parents[1] / "fixtures" / "publish_page.html").as_uri()


@pytest.fixture(scope="module", autouse=True)
def _browser():
    warm = service.execute("warm", timeout=30)
    if not warm.get("success"):
        pytest.skip(f"Chromium not available: {warm.get('error_type')}")
    yield
    service.shutdown()


def _run(name, args=None, confirmed=False):
    return executor.run_tool(name, args or {}, confirmed=confirmed)


def _snap():
    _run("browser_navigate", {"url": FIXTURE})
    return _run("browser_snapshot", {"max_elements": 200})


def _find(snap, name):
    return next((e for e in snap.data["elements"] if (e.get("name") or "") == name), None)


def test_find_primary_commit_excludes_destructive_and_manifest():
    snap = _snap()
    r = _run("browser_find_primary_commit_action", {"action_type": "publish"})
    assert r.success
    names = [c["name"] for c in r.data["candidates"]]
    assert "刪除草稿" not in names                  # destructive excluded
    assert r.data["primary"] and r.data["primary"]["name"] == "發布"
    manifest.record([{"tool_name": "browser_find_primary_commit_action",
                      "test_name": "test_find_primary_commit_excludes_destructive_and_manifest",
                      "passed": True}])


def test_commit_verified_only_with_real_evidence():
    snap = _snap()
    btn = _find(snap, "直接發布")
    assert btn
    res = _run("browser_commit_action",
               {"target_ref": btn["ref"], "authorization_id": "auth-test-1",
                "revision": snap.data["revision"]}, confirmed=True)
    assert res.success and res.verified
    assert res.data["post_url"] and res.data["content_id"]
    manifest.record([{"tool_name": "browser_commit_action",
                      "test_name": "test_commit_verified_only_with_real_evidence",
                      "passed": True}])


def test_secondary_confirmation_is_detected():
    snap = _snap()
    btn = _find(snap, "發布")
    assert btn
    # pressing 發布 opens a confirmation dialog → not verified yet
    res = _run("browser_commit_action",
               {"target_ref": btn["ref"], "authorization_id": "auth-test-2",
                "revision": snap.data["revision"]}, confirmed=True)
    # A dialog that only asks 確定要公開發布嗎 is inside the authorization already
    # given: the word 公開 there is the action describing itself, not a chooser.
    assert not res.success and res.error_type == "secondary_confirmation_in_scope"
    # the dialog is visible to inspect_dialogs
    dlg = _run("browser_inspect_dialogs", {})
    assert dlg.success and dlg.data["confirmation_dialogs"]
    manifest.record([{"tool_name": "browser_inspect_dialogs",
                      "test_name": "test_secondary_confirmation_is_detected", "passed": True}])
    # confirming on the secondary button completes the publish (within authorization)
    snap2 = _run("browser_snapshot", {"max_elements": 200})
    confirm_btn = _find(snap2, "確定發布")
    assert confirm_btn
    done = _run("browser_commit_action",
                {"target_ref": confirm_btn["ref"], "authorization_id": "auth-test-2",
                 "revision": snap2.data["revision"]}, confirmed=True)
    assert done.success and done.verified


def test_unauthorized_commit_is_gated_by_safety():
    snap = _snap()
    btn = _find(snap, "直接發布")
    # no authorization_id and not confirmed → safety requires confirmation, not executed
    res = _run("browser_commit_action",
               {"target_ref": btn["ref"], "revision": snap.data["revision"]}, confirmed=False)
    assert not res.success and res.needs_confirmation


def test_a_second_screen_that_offers_a_choice_stops():
    """The one case the policy exists for, on a real page.

    A second confirmation carrying a visibility chooser asks something the user has
    not decided. Pressing it under the authorization given for the article would
    publish to an audience they never picked, so the tool refuses and says so.
    """
    snap = _snap()
    btn = _find(snap, "發布並選對象")
    assert btn
    res = _run("browser_commit_action",
               {"target_ref": btn["ref"], "authorization_id": "auth-test-3",
                "revision": snap.data["revision"]}, confirmed=True)
    assert res.error_type == "secondary_confirmation_needs_user"
    assert res.data["secondary"]["visibility_choice_required"] is True
    assert res.data["decision"]["may_proceed"] is False
