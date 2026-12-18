from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

_PATH = SCRIPTS / "run_product_quality_session.py"
_SPEC = importlib.util.spec_from_file_location("run_product_quality_session", _PATH)
runner = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(runner)


def _session(tmp_path: Path) -> Path:
    path = tmp_path / "session.json"
    path.write_text(json.dumps({
        "next_task_prompts": [
            {"id": "task-01", "intent": "greeting", "route": "direct_local", "prompt": "早安"},
            {"id": "task-02", "intent": "open_site", "route": "browser", "prompt": "打開 YouTube"},
            {"id": "task-03", "intent": "time", "route": "deterministic_tool", "prompt": "現在幾點？"},
        ]
    }, ensure_ascii=False), encoding="utf-8")
    return path


def test_select_tasks_filters_routes_and_limits(tmp_path):
    session = json.loads(_session(tmp_path).read_text(encoding="utf-8"))

    selected = runner.select_tasks(
        session,
        routes={"direct_local", "deterministic_tool"},
        max_tasks=2,
    )

    assert [item["id"] for item in selected] == ["task-01", "task-03"]
    assert all("prompt" in item for item in selected)


def test_real_run_requires_operator_confirm(tmp_path):
    with pytest.raises(PermissionError):
        runner.run_session(
            session_path=_session(tmp_path),
            output=tmp_path / "out.json",
            dry_run=False,
            operator_confirm=False,
        )


def test_dry_run_never_posts_and_redacts_output(tmp_path):
    called = False

    def fake_post(endpoint, payload):  # noqa: ANN001
        nonlocal called
        called = True
        return {"ok": True, "status": "done"}

    output = tmp_path / "run.json"
    report = runner.run_session(
        session_path=_session(tmp_path),
        output=output,
        dry_run=True,
        operator_confirm=False,
        post_json=fake_post,
    )

    assert called is False
    assert report["mode"] == "dry_run"
    assert report["sent_count"] == 0
    written = output.read_text(encoding="utf-8")
    assert "早安" not in written
    assert "現在幾點" not in written
    assert "prompt_ids_intents_routes_statuses_timings_only" in written


def test_operator_confirm_posts_payload_and_keeps_summary_only(tmp_path):
    payloads = []

    def fake_post(endpoint, payload):  # noqa: ANN001
        payloads.append((endpoint, payload))
        return {
            "ok": True,
            "status": "done",
            "steps": [
                {"tool": "clock", "success": True, "verified": True},
            ],
            "meta": {"reason": "time"},
            "friendly_message": "現在時間是測試值",
        }

    output = tmp_path / "run.json"
    report = runner.run_session(
        session_path=_session(tmp_path),
        output=output,
        dry_run=False,
        operator_confirm=True,
        routes={"deterministic_tool"},
        post_json=fake_post,
    )

    assert len(payloads) == 1
    assert payloads[0][1]["client_mode"] == "web"
    assert payloads[0][1]["source"] == "local"
    assert report["sent_count"] == 1
    assert report["results"][0]["tool_steps"] == 1
    assert report["results"][0]["verified_steps"] == 1
    written = output.read_text(encoding="utf-8")
    assert "現在時間是測試值" not in written
    assert "現在幾點" not in written
