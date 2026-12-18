"""Contract discipline tests — the core safety net of the new architecture."""

from app import paths
from app.browser import health
from app.tools import manifest, registry
from app.tools.contracts import LOCAL_CONTRACT_ERRORS, valid_json_schema


def test_paths_not_legacy():
    # No resolved runtime path may sit inside the legacy `xiaoyan` tree.
    paths.assert_not_legacy()


def test_all_exposed_tools_have_real_handlers():
    # Invariant that must ALWAYS hold: anything exposed has a complete contract.
    report = registry.validate_tool_contracts()
    for c in report:
        if not c["exposed_to_llm"]:
            continue
        assert c["schema"], f"{c['tool']} missing schema"
        assert c["route"], f"{c['tool']} missing route"
        assert c["handler"], f"{c['tool']} missing handler"
        assert c["mapper"], f"{c['tool']} missing explicit mapper"
        assert c["capability"], f"{c['tool']} missing capability"
        assert c["integration_test"], f"{c['tool']} lacks integration-test evidence"
        assert c["state"] == "stable", f"{c['tool']} exposed but not stable"


def test_browser_tools_exposed_when_healthy():
    # Exposure is gated on real browser health + manifest evidence. Only assert
    # presence when both hold on this machine.
    if not health.capability_ok():
        import pytest

        pytest.skip("browser not healthy on this machine")
    if not manifest.has_passing_test("browser_navigate"):
        import pytest

        pytest.skip("tool contract manifest has no current-version evidence yet")
    names = set(registry.exposed_tool_names())
    expected = {
        "browser_navigate", "browser_snapshot", "browser_click", "browser_type",
        "browser_press_key", "browser_get_url", "browser_screenshot", "browser_wait",
    }
    assert expected.issubset(names), f"missing exposed browser tools: {expected - names}"


def test_invalid_schema_is_rejected():
    assert not valid_json_schema({"type": "array"})
    assert not valid_json_schema({"type": "object", "required": ["x"], "properties": {}})
    assert valid_json_schema({"type": "object", "properties": {"x": {"type": "string"}}})


def test_unknown_tool_is_rejected():
    r = registry.dispatch("definitely_not_a_tool", {})
    assert not r.success
    assert r.error_type == "unknown_tool"


def test_no_staged_tool_is_exposed():
    for spec in registry.all_specs():
        c = spec.contract()
        if spec.state != "stable":
            assert not c["exposed_to_llm"], f"non-stable tool {spec.name} is exposed"


# Stable tools whose live test needs hardware this machine does not have yet.
_EVIDENCE_PENDING = {"phone_status", "phone_setup", "phone_screen", "phone_do", "phone_get_photos",
                     # Needs a real newsletter in the owner's Gmail to unsubscribe from (2026-11-06:
                     # list / read / sort / trash were checked live on test mail; this was not).
                     "gmail_unsubscribe"}


def test_every_stable_tool_ships_with_its_evidence():
    # 0.1.82 shipped security_scan / security_check hidden: their integration test had
    # run, but the manifest entries it wrote were never committed, so the release
    # checks passed and the owner's 「幫我掃毒」 had no tool. A stable tool that
    # declares a test must have a passing entry for this version in the manifest.
    manifest.reload()
    missing = [s.name for s in registry.all_specs()
               if s.state == "stable" and s.has_integration_test
               and s.name not in _EVIDENCE_PENDING and not manifest.has_passing_test(s.name)]
    assert not missing, f"no committed integration-test evidence for {missing}"


def test_local_contract_error_constants():
    # These markers must never be the success path; they signal a local bug.
    assert "unknown_action" in LOCAL_CONTRACT_ERRORS
    assert "staged_not_wired" in LOCAL_CONTRACT_ERRORS
