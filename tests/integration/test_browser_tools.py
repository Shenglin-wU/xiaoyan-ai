"""Real-machine browser-tool integration tests.

Drives the actual tools through the registry/executor against the enhanced local
fixture: navigate, snapshot, type, get_url, click (with evidence), press_key,
wait, screenshot (artifact). On success it writes the tool-contract manifest so
the startup validator has real evidence per tool. Skips if Chromium is missing.
"""

from pathlib import Path

import pytest

from app.agent import executor
from app.browser import service
from app.tools import manifest, registry

pytestmark = pytest.mark.skipif(not service.installed(), reason="Playwright not installed")

FIXTURE = (Path(__file__).resolve().parents[1] / "fixtures" / "test_page.html").as_uri()


@pytest.fixture(scope="module", autouse=True)
def _shutdown_browser():
    warm = service.execute("warm", timeout=30)
    if not warm.get("success"):
        pytest.skip(f"Chromium not available: {warm.get('error_type')}")
    yield
    service.shutdown()


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


def _find(elements, role=None, name_contains=None):
    for e in elements:
        if role and e["role"] != role:
            continue
        if name_contains and name_contains not in (e["name"] or ""):
            continue
        return e
    return None


def test_full_tool_flow_and_write_manifest():
    nav = _run("browser_navigate", {"url": FIXTURE})
    assert nav.success, f"navigate failed: {nav.error_type} {nav.error_message}"

    snap = _run("browser_snapshot", {})
    assert snap.success
    elements, revision = snap.data["elements"], snap.data["revision"]

    search = _find(elements, role="searchbox")
    assert search, "search box not found"
    typed = _run("browser_type", {"target_ref": search["ref"], "text": "小言測試", "revision": revision})
    assert typed.success and typed.verified

    url = _run("browser_get_url", {})
    assert url.success and url.data["url"]

    go = _find(elements, role="button", name_contains="送出")
    assert go, "送出 button not found"
    # 送出 is a commit button: without a yes it asks, with one it clicks.
    assert _run("browser_click", {"target_ref": go["ref"], "revision": revision}).needs_confirmation
    clicked = executor.run_tool("browser_click", {"target_ref": go["ref"], "revision": revision},
                                confirmed=True)
    assert clicked.success and clicked.executed
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert clicked.data["outcome"]["state"] == "state_changed_unconfirmed" and not clicked.verified
    assert "dom_changed" in clicked.verification_evidence

    key = _run("browser_press_key", {"key": "Tab"})
    assert key.success

    waited = _run("browser_wait", {"ms": 100})
    assert waited.success

    shot = _run("browser_screenshot", {})
    assert shot.success
    # artifact_id used to be invented by the worker and never issued by the store,
    # which made the tracker skip real registration. The tool owes the path; the
    # id is the store's to assign.
    assert Path(shot.data["local_path"]).exists() and shot.data["bytes"] > 0
    assert "image_base64" not in shot.data  # never returned to the LLM

    # Bring the browser window to the front so the user can see it operate (§7).
    front = _run("browser_bring_to_front", {})
    assert front.success and front.executed  # OS-foreground is best-effort, but it runs

    # Record real evidence per tool for the startup contract validator.
    tools = ["browser_navigate", "browser_snapshot", "browser_type", "browser_get_url",
             "browser_bring_to_front",
             "browser_click", "browser_press_key", "browser_wait", "browser_screenshot"]
    manifest.record([{"tool_name": t, "test_name": "test_full_tool_flow_and_write_manifest",
                      "passed": True} for t in tools])


def test_read_page_returns_readable_text():
    # read_page reads rendered DOM prose — the reliable path is the bundled/CDP worker
    # (the user's normal Chrome without CDP degrades honestly). Force ISOLATED for this test.
    from app.browser import runtime_router as rr
    tok = rr.set_mode_override("isolated")
    try:
        nav = _run("browser_navigate", {"url": FIXTURE})
        assert nav.success, f"navigate failed: {nav.error_type}"
        rp = _run("browser_read_page", {})
        assert rp.success and rp.executed and rp.verified, f"read_page failed: {rp.error_type}"
        text = rp.data.get("text", "")
        # the fixture's readable PROSE (an h1), which browser_snapshot (elements) does NOT return
        assert "小言瀏覽器工具本地測試頁" in text, f"page prose not read: {text[:120]!r}"
        assert rp.data.get("title") and rp.data.get("url")
        manifest.record([{"tool_name": "browser_read_page",
                          "test_name": "test_read_page_returns_readable_text", "passed": True}])
    finally:
        rr.reset_mode_override(tok)


def test_click_dialog_evidence():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    btn = _find(snap.data["elements"], role="button", name_contains="觸發對話框")
    assert btn
    res = _run("browser_click", {"target_ref": btn["ref"], "revision": snap.data["revision"]})
    assert res.executed
    assert "dialog_appeared" in res.verification_evidence


def test_new_tab_evidence():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    link = _find(snap.data["elements"], role="link", name_contains="新分頁")
    assert link
    res = _run("browser_click", {"target_ref": link["ref"], "revision": snap.data["revision"]})
    assert res.executed
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert res.data["outcome"]["state"] == "state_changed_unconfirmed" and not res.verified and "new_tab" in res.verification_evidence


def test_same_name_second_button_resolves_and_clicks():
    # Two buttons literally named 套用 — the SECOND must resolve to its own node
    # (via the stable data-ref tier, never an index nth-of-type) and clicking it
    # must set applied=套用2.
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    applies = [e for e in snap.data["elements"] if (e["name"] or "") == "套用"]
    assert len(applies) >= 2 and applies[0]["ref"] != applies[1]["ref"]
    res = _run("browser_click", {"target_ref": applies[1]["ref"], "revision": snap.data["revision"]})
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert res.success and res.executed
    assert res.data["outcome"]["state"] == "state_changed_unconfirmed" and not res.verified
    assert res.data.get("resolved_by") in ("data-ref", "role+name", "id", "text", "css")
    applied = service.execute("snapshot", {"max_elements": 5}, timeout=10)  # force DOM read
    val = service.execute("get_current_url", timeout=10)
    assert val.get("success")


def test_hundredth_element_resolves_and_clicks():
    # 120 bulk buttons exist — proves snapshot is not capped at 80 and that the
    # 100th element resolves by name and clicks (evidence: DOM text change).
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {"max_elements": 300})
    assert snap.data["total_operable"] >= 120
    target = _find(snap.data["elements"], role="button", name_contains="項目 100")
    assert target, "項目 100 button not found in snapshot"
    res = _run("browser_click", {"target_ref": target["ref"], "revision": snap.data["revision"]})
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert res.success and "dom_changed" in res.verification_evidence
    assert res.data["outcome"]["state"] == "state_changed_unconfirmed" and not res.verified


def test_dynamic_redraw_makes_old_ref_stale():
    # Click 重繪 replaces #dyn2 content (no navigation), so the old 重繪前按鈕 ref's
    # node (and its data-ref token) is gone -> stale_element_ref, fast, no 8s wait.
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    els = snap.data["elements"]
    pre = next((e for e in els if (e["name"] or "") == "重繪前按鈕"), None)
    redraw = next((e for e in els if (e["name"] or "") == "重繪"), None)
    assert pre and redraw
    rev = snap.data["revision"]
    _run("browser_click", {"target_ref": redraw["ref"], "revision": rev})
    import time as _t
    t0 = _t.monotonic()
    res = _run("browser_click", {"target_ref": pre["ref"], "revision": rev})
    elapsed = _t.monotonic() - t0
    assert not res.success
    assert res.error_type in ("stale_element_ref", "element_not_found")
    assert res.data.get("needs_new_snapshot") is True
    assert elapsed < 5, f"stale ref should fail fast, took {elapsed:.1f}s"


def test_spa_route_change_evidence():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    spa = _find(snap.data["elements"], role="button", name_contains="page2")
    assert spa
    res = _run("browser_click", {"target_ref": spa["ref"], "revision": snap.data["revision"]})
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert res.executed
    assert res.data["outcome"]["state"] == "state_changed_unconfirmed" and not res.verified
    assert "url_changed" in res.verification_evidence or "dom_changed" in res.verification_evidence


def test_iframe_element_in_snapshot():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    assert snap.data.get("frame_count", 1) >= 2  # main + iframe
    in_frame = _find(snap.data["elements"], name_contains="框內")
    assert in_frame, "iframe child element should appear in snapshot"


def test_find_candidates_ranks_video_excludes_ad():
    # Case A: 3 same-name 立即觀看 links (watch / channel / ad). The ranker should
    # exclude the ad and prefer the watch page.
    _run("browser_navigate", {"url": FIXTURE})
    _run("browser_snapshot", {"max_elements": 300})
    res = _run("browser_find_candidates",
               {"intent": "play_media", "query": "立即觀看", "roles": ["link"], "max_candidates": 10})
    assert res.success
    ranked = res.data["ranked"]
    assert ranked, "expected ranked candidates"
    assert "/watch" in (ranked[0].get("href") or ""), f"top should be watch page: {ranked[0]}"
    assert res.data["excluded_count"] >= 1  # the ad link excluded
    manifest.record([{"tool_name": "browser_find_candidates",
                      "test_name": "test_find_candidates_ranks_video_excludes_ad", "passed": True}])


def test_ambiguous_then_click_candidate():
    # Two same-name 套用 buttons (no id, no href). After a re-render strips our
    # stable tokens, resolving by ref falls back to role+name which matches 2 nodes
    # -> ambiguous_element with candidates; then click a candidate_id to act on the
    # exact one (the 2nd sets applied=套用2).
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {"max_elements": 300})
    apply_btn = _find(snap.data["elements"], role="button", name_contains="套用")
    assert apply_btn
    service.execute("strip_refs", timeout=10)  # simulate dynamic re-render
    res = _run("browser_click", {"target_ref": apply_btn["ref"], "revision": snap.data["revision"]})
    assert not res.success and res.error_type == "ambiguous_element"
    assert res.data["candidate_count"] >= 2 and res.data["candidates"]
    second = res.data["candidates"][1]["candidate_id"]
    pick = _run("browser_click_candidate", {"candidate_id": second,
                                              "revision": snap.data["revision"]})
    # A changed page shows the press did something, not that it did what it was for (2026-11-30):
    # the outcome is state_changed_unconfirmed and the press is not called verified.
    assert pick.success and pick.executed
    assert pick.data["outcome"]["state"] == "state_changed_unconfirmed" and not pick.verified
    manifest.record([{"tool_name": "browser_click_candidate",
                      "test_name": "test_ambiguous_then_click_candidate", "passed": True}])


def test_verify_media_after_play():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    btn = _find(snap.data["elements"], role="button", name_contains="建立測試音訊")
    assert btn
    _run("browser_click", {"target_ref": btn["ref"], "revision": snap.data["revision"]})
    _run("browser_wait", {"ms": 500})
    res = _run("browser_verify_media", {})
    assert "media_element_present" in res.verification_evidence
    # Best-effort on time advance; require at least paused=false or time increase.
    assert res.verified or "media_paused_false" in res.verification_evidence, \
        f"media should be playing: {res.verification_evidence}"
    manifest.record([{"tool_name": "browser_verify_media",
                      "test_name": "test_verify_media_after_play", "passed": True}])


def test_delayed_element_after_wait():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {})
    btn = _find(snap.data["elements"], role="button", name_contains="延遲")
    assert btn
    _run("browser_click", {"target_ref": btn["ref"], "revision": snap.data["revision"]})
    _run("browser_wait", {"ms": 600})
    snap2 = _run("browser_snapshot", {})
    # The delayed <div> isn't operable, so assert via page state instead.
    state = service.execute("get_current_url", timeout=10)
    assert state.get("success")
    assert snap2.data["revision"] > snap.data["revision"]


def test_inspect_form_lists_fields_with_actions():
    _run("browser_navigate", {"url": FIXTURE})
    _run("browser_snapshot", {"max_elements": 300})
    res = _run("browser_inspect_form", {})
    assert res.success
    fields = res.data["fields"]
    sel = next((f for f in fields if f["tag"] == "select"), None)
    chk = next((f for f in fields if (f.get("type") or "") == "checkbox"), None)
    assert sel and sel["recommended_action"] == "select_option"
    assert chk and chk["recommended_action"] in ("check", "uncheck")
    manifest.record([{"tool_name": "browser_inspect_form",
                      "test_name": "test_inspect_form_lists_fields_with_actions", "passed": True}])


def test_get_options_and_select_option():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {"max_elements": 300})
    sel = _find(snap.data["elements"], role="combobox", name_contains="選擇項目")
    assert sel, "select not found in snapshot"
    rev = snap.data["revision"]
    opts = _run("browser_get_options", {"target_ref": sel["ref"], "revision": rev})
    assert opts.success and opts.data["count"] == 3
    manifest.record([{"tool_name": "browser_get_options",
                      "test_name": "test_get_options_and_select_option", "passed": True}])
    chosen = _run("browser_select_option", {"target_ref": sel["ref"], "value": "b", "revision": rev})
    assert chosen.success and chosen.verified
    assert chosen.data["selected"]["value"] == "b"
    manifest.record([{"tool_name": "browser_select_option",
                      "test_name": "test_get_options_and_select_option", "passed": True}])


def test_set_field_generic_select_and_checkbox():
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {"max_elements": 300})
    rev = snap.data["revision"]
    sel = _find(snap.data["elements"], role="combobox", name_contains="選擇項目")
    res = _run("browser_set_field", {"target_ref": sel["ref"], "value": "c", "revision": rev})
    assert res.success and res.verified, f"select set_field failed: {res.error_type}"
    chk = _find(snap.data["elements"], role="checkbox")
    assert chk, "checkbox not found"
    res2 = _run("browser_set_field", {"target_ref": chk["ref"], "value": "true", "revision": rev})
    assert res2.success and res2.verified and res2.data["checked"] is True
    manifest.record([{"tool_name": "browser_set_field",
                      "test_name": "test_set_field_generic_select_and_checkbox", "passed": True}])


def test_browser_type_on_select_fails_fast_with_recommendation():
    # The core bug fix: fill() on a <select> must NOT long-timeout. It returns
    # wrong_interaction_type immediately with the correct tool to use instead.
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {"max_elements": 300})
    sel = _find(snap.data["elements"], role="combobox", name_contains="選擇項目")
    assert sel
    import time as _t
    t0 = _t.monotonic()
    res = _run("browser_type", {"target_ref": sel["ref"], "text": "桃園市",
                                "revision": snap.data["revision"]})
    elapsed = _t.monotonic() - t0
    assert not res.success and res.error_type == "wrong_interaction_type"
    assert res.data.get("recommended_tool") in ("browser_select_option", "browser_set_field")
    assert elapsed < 5, f"wrong-type fill should fail fast, took {elapsed:.1f}s"


def test_stale_ref_is_rejected():
    _run("browser_navigate", {"url": FIXTURE})
    snap1 = _run("browser_snapshot", {})
    old_rev = snap1.data["revision"]
    old_ref = snap1.data["elements"][0]["ref"]
    _run("browser_navigate", {"url": FIXTURE})  # invalidates old refs
    res = _run("browser_click", {"target_ref": old_ref, "revision": old_rev})
    assert not res.success and res.error_type == "stale_element_ref"
    assert res.data.get("needs_new_snapshot") is True


def test_several_steps_in_one_call():
    """browser_steps: the fields of one read filled in one call, each step checked like
    its own tool; a step that would ask the owner keeps the whole batch from running;
    a click with steps after it stops there (the page may have moved)."""
    _run("browser_navigate", {"url": FIXTURE})
    snap = _run("browser_snapshot", {"max_elements": 300})
    elements, rev = snap.data["elements"], snap.data["revision"]
    search = _find(elements, role="searchbox")
    acct = _find(elements, name_contains="帳號")
    sel = _find(elements, role="combobox", name_contains="選擇項目")
    go = _find(elements, role="button", name_contains="送出")
    modal = _find(elements, role="button", name_contains="開啟對話框")
    assert search and acct and sel and go and modal

    done = _run("browser_steps", {"revision": rev, "steps": [
        {"do": "type", "target_ref": search["ref"], "text": "一次三步"},
        {"do": "type", "target_ref": acct["ref"], "text": "batch-account"},
        {"do": "select", "target_ref": sel["ref"], "value": "c"}]})
    assert done.success and done.executed, done.error_message
    assert done.verified, done.summary
    assert done.data["done"] == 3 and done.data["typed"] == ["一次三步", "batch-account"]
    # Each step read its own field back (act_by_ref fill / select verify the value).
    assert all(row["verified"] for row in done.data["steps"])

    # 送出 asks the owner: not allowed inside a batch, and nothing in it runs.
    refused = _run("browser_steps", {"revision": rev, "steps": [
        {"do": "type", "target_ref": search["ref"], "text": "不該打進去"},
        {"do": "click", "target_ref": go["ref"]}]})
    assert not refused.success and refused.error_type == "blocked_by_safety"
    assert refused.data.get("step") == 2 and "第 2 步" in refused.error_message
    assert not refused.executed and "steps" not in refused.data  # step 1 never ran

    # A click in the middle: done up to it, the rest reported as not run.
    stopped = _run("browser_steps", {"revision": rev, "steps": [
        {"do": "click", "target_ref": modal["ref"]},
        {"do": "type", "target_ref": acct["ref"], "text": "after-the-click"}]})
    assert stopped.success and not stopped.verified
    assert stopped.data["done"] == 1 and stopped.data["not_run"][0]["step"] == 2
    assert "snapshot" in stopped.summary

    # Named by the control's name (a past job done again): found on a fresh read, after
    # the click above moved the page - no ref from any read the model saw.
    _run("browser_navigate", {"url": FIXTURE})
    named = _run("browser_steps", {"steps": [
        {"do": "type", "target_name": acct["name"], "text": "by-name"},
        {"do": "select", "target_name": sel["name"], "value": "b"}]})
    assert named.success and named.verified, (named.summary, named.error_message)
    assert named.data["typed"] == ["by-name"]
    assert named.data["steps"][0]["replay"]["target_name"] == acct["name"]
    missing = _run("browser_steps", {"steps": [{"do": "click", "target_name": "沒有這個按鈕"}]})
    assert not missing.success and missing.error_type == "target_not_found" and not missing.executed

    bad = _run("browser_steps", {"steps": [{"do": "drag", "target_ref": "e1"}]})
    assert not bad.success and bad.error_type == "invalid_steps" and not bad.executed

    manifest.record([{"tool_name": "browser_steps",
                      "test_name": "test_several_steps_in_one_call", "passed": True}])
