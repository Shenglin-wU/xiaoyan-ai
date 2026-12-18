from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


PATH = Path(__file__).resolve().parents[2] / "scripts" / "run_local_task_acceptance.py"
SPEC = importlib.util.spec_from_file_location("run_local_task_acceptance", PATH)
runner = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(runner)


def test_runner_has_20_unique_cases_and_four_local_file_checks():
    assert len(runner.CASES) == 20
    assert len({case[0] for case in runner.CASES}) == 20
    assert sum(1 for case in runner.CASES if case[2]) == 4


def test_preview_never_executes(monkeypatch):
    monkeypatch.setattr(runner, "_post",
                        lambda *args, **kwargs: pytest.fail("preview executed a task"))
    result = runner.run(endpoint="http://127.0.0.1:8800/api/chat",
                        execute=False, operator_confirm=False)
    assert result["mode"] == "preview"
    assert result["case_count"] == 20


def test_execute_requires_operator_confirmation():
    with pytest.raises(PermissionError, match="operator_confirmation_required"):
        runner.run(endpoint="http://127.0.0.1:8800/api/chat",
                   execute=True, operator_confirm=False)


def test_local_file_web_or_browser_call_fails_case(monkeypatch, tmp_path):
    field = runner._field_runner()
    session = field.new_session()
    monkeypatch.setattr(field, "load", lambda: session)
    monkeypatch.setattr(field, "save", lambda payload: None)
    monkeypatch.setattr(runner, "_field_runner", lambda: field)
    monkeypatch.setattr(runner, "CASES", [
        ("find_desktop_file", "fixture", True),
    ])
    monkeypatch.setattr(runner, "_post", lambda *args, **kwargs: {
        "ok": True, "status": "done",
        "steps": [{"tool": "web_search", "success": True}],
    })

    result = runner.run(endpoint="http://127.0.0.1:8800/api/chat",
                        execute=True, operator_confirm=True)

    assert result["results"][0]["passed"] is False
    assert result["results"][0]["reason"] == "local_route_leak"
