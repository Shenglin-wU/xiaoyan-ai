"""Module E2 — explicit tool capability category overrides name inference, so a
new tool is classified by its own declaration, not by guessing from its name."""

from __future__ import annotations

from app.agent import tool_permission_matrix as tpm
from app.tools.contracts import ToolSpec


class _FakeRegistry:
    def __init__(self, spec):
        self._spec = spec

    def get(self, name):
        return self._spec if (self._spec and self._spec.name == name) else None


def _spec(name, category):
    return ToolSpec(name=name, description="x", parameters_schema={"type": "object", "properties": {}},
                    capability_category=category)


def test_declared_overrides_name_inference(monkeypatch):
    # A tool whose NAME would infer "browser" but which DECLARES "media".
    spec = _spec("browser_thing", "media")
    monkeypatch.setattr("app.tools.registry.get", _FakeRegistry(spec).get)
    assert tpm.capability_of("browser_thing") == "browser"      # name inference
    assert tpm.declared_capability("browser_thing") == "media"  # explicit
    assert tpm.resolve_capability("browser_thing") == "media"   # explicit wins


def test_declared_capability_is_resolved(monkeypatch):
    # The declaration is what resolve_capability returns (explicit over name).
    # The task-type denylist uses this declaration to block cross-task drift.
    spec = _spec("browser_thing", "media")
    monkeypatch.setattr("app.tools.registry.get", _FakeRegistry(spec).get)
    assert tpm.resolve_capability("browser_thing") == "media"
    assert "media" in tpm.forbidden_reason("social_post", "browser_thing")
    assert tpm.is_allowed("social_post", "browser_thing") is False


def test_falls_back_to_name_when_not_declared(monkeypatch):
    spec = _spec("browser_thing", "")  # no declaration
    monkeypatch.setattr("app.tools.registry.get", _FakeRegistry(spec).get)
    assert tpm.resolve_capability("browser_thing") == "browser"  # name inference


def test_unregistered_tool_uses_name_inference(monkeypatch):
    monkeypatch.setattr("app.tools.registry.get", lambda name: None)
    assert tpm.resolve_capability("browser_commit_action") == "external_commit"
