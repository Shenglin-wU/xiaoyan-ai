"""Offline executable evidence for the canonical L2-L4 Task Graph path.

The fixture performs real, temporary file writes and read-back verification via
the production router core, one agent loop, executor, safety and registry.  It
is regression evidence only; it is never reported as Windows field evidence.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import RELEASE_VERSION  # noqa: E402
from app.agent import loop, progress, router, task_complexity, task_graph  # noqa: E402
from app.agent.providers.base import ProviderResponse, ToolCall  # noqa: E402
from app.agent.providers.scripted import ScriptedProvider  # noqa: E402
from app.runtime import quality_session  # noqa: E402
from app.db import database  # noqa: E402
from app.tools import registry, results  # noqa: E402
from app.tools.contracts import STABLE, ToolSpec  # noqa: E402
from scripts.task_complexity_acceptance import (  # noqa: E402
    COMPLEX_CASES, write_verified_json,
)


_TOOL = "acceptance_fixture_verified_step"
_AUTH_TOOL = "acceptance_fixture_external_action"
_FIXTURE_ROOT: Path | None = None


def _payload(arguments: dict) -> dict:
    return {
        "case_id": str(arguments.get("case_id") or ""),
        "step_id": str(arguments.get("step_id") or ""),
        "action": str(arguments.get("action") or ""),
    }


def _handler(payload: dict):
    if _FIXTURE_ROOT is None:
        return results.fail("fixture_not_initialized", "fixture root is unavailable")
    if not all(payload.values()):
        return results.fail("bad_arguments", "fixture identifiers are required")
    receipt = _FIXTURE_ROOT / f"{payload['case_id']}-{payload['step_id']}.json"
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    receipt.write_text(encoded, encoding="utf-8", errors="strict")
    observed = receipt.read_text(encoding="utf-8", errors="strict")
    verified = observed == encoded
    if not verified:
        return results.fail("fixture_readback_mismatch", "temporary receipt mismatch")
    return results.ok(
        "fixture step executed and read back",
        data={"artifact_name": receipt.name},
        verified=True,
        verification_evidence=[{
            "source": "temporary_file_readback",
            "artifact_name": receipt.name,
            "content_sha256": hashlib.sha256(observed.encode("utf-8")).hexdigest(),
        }],
    )


def _ensure_fixture_tool() -> None:
    schema = {
        "type": "object",
        "properties": {
            "case_id": {"type": "string"},
            "step_id": {"type": "string"},
            "action": {"type": "string"},
        },
        "required": ["case_id", "step_id", "action"],
    }
    if registry.get(_TOOL) is None:
        registry.register(ToolSpec(
            name=_TOOL,
            description="Offline acceptance fixture with real temporary read-back verification.",
            parameters_schema=schema,
            payload_mapper=_payload,
            handler=_handler,
            risk_level="low",
            state=STABLE,
            has_integration_test=False,
            domain="acceptance_fixture",
        ))
    if registry.get(_AUTH_TOOL) is None:
        registry.register(ToolSpec(
            name=_AUTH_TOOL,
            description="Offline fixture representing an external authorization boundary.",
            parameters_schema=schema,
            payload_mapper=_payload,
            handler=_handler,
            risk_level="high",
            state=STABLE,
            has_integration_test=False,
            domain="acceptance_fixture",
        ))


def _run_case(case_id: str, text: str, expected: str, actions: list[str], run_id: str) -> dict:
    decision = task_complexity.classify(text)
    understanding = {
        "goal": text,
        "requested_actions": actions,
        "success_conditions": [f"verified:{action}" for action in actions],
    }
    task_id = f"{case_id.lower()}-{run_id}"
    graph = task_graph.build(task_id, text, decision.level.value, understanding)
    responses = []
    authorization_boundary = "publish" if "publish" in actions else (
        "confirm" if case_id == "C10" else ""
    )
    for index, (action, step) in enumerate(zip(actions, graph["subtasks"])):
        tool_name = _AUTH_TOOL if action == authorization_boundary else _TOOL
        responses.append(ProviderResponse(tool_calls=[ToolCall(
            tool_name,
            {"case_id": case_id, "step_id": step["step_id"], "action": action},
            f"{case_id}-call-{index}",
        )]))
    responses.append(ProviderResponse(text="離線驗收步驟均已完成並驗證。"))
    provider = ScriptedProvider(responses)
    profile = {
        "task_id": task_id,
        "task_type": "general",
        "task_graph": graph,
        "complexity": decision.level.value,
    }

    original = router._execute_turn_decision

    def bridge(message, conversation_id="", **kwargs):
        return loop.run_tool_loop(
            provider,
            message,
            conversation_id=conversation_id,
            emitter=kwargs.get("_emitter"),
            metrics=kwargs.get("_metrics"),
            task_profile=profile,
        )

    started = time.monotonic()
    conversation_id = f"fixture-{case_id.lower()}-{run_id}"
    database.save_task_state(
        conversation_id,
        {"task_id": task_id, "task_graph": graph, "task_type": "general"},
    )
    router._execute_turn_decision = bridge
    try:
        result = router._execute_turn_core(
            text, conversation_id, source="offline_fixture"
        )
    finally:
        router._execute_turn_decision = original
    elapsed_ms = int((time.monotonic() - started) * 1000)

    final_graph = profile["task_graph"]
    durable_graph = (database.get_task_state(conversation_id) or {}).get("task_graph") or {}
    steps = final_graph["subtasks"]
    if authorization_boundary:
        boundary_index = actions.index(authorization_boundary)
        prior = steps[:boundary_index]
        boundary = steps[boundary_index]
        passed = (
            decision.level.value == expected
            and result.get("status") == progress.WAITING_CONFIRMATION
            and all(step.get("executed") and step.get("verified") for step in prior)
            and not boundary.get("executed")
            and not boundary.get("verified")
        )
        final_result = "blocked_by_real_authorization"
    else:
        passed = (
            decision.level.value == expected
            and result.get("status") == progress.DONE
            and final_graph.get("status") == "completed"
            and all(step.get("executed") and step.get("verified") for step in steps)
        )
        final_result = "verified_fixture_completion"
    return {
        "id": case_id,
        "input": text,
        "expected_complexity": expected,
        "actual_complexity": decision.level.value,
        "route_owner": decision.owner,
        "result_status": result.get("status"),
        "task_graph_status": final_graph.get("status"),
        "durable_task_graph_status": durable_graph.get("status"),
        "final_result": final_result,
        "task_latency_ms": elapsed_ms,
        "steps": [{
            key: step.get(key)
            for key in (
                "step_id", "action", "tool", "input_hash", "status",
                "executed", "verified", "evidence", "error", "duration_ms",
            )
        } for step in steps],
        "passed": passed,
        "evidence_scope": "offline_fixture",
        "windows_field_evidence": False,
    }


def run() -> dict:
    global _FIXTURE_ROOT
    database.init_db()
    _ensure_fixture_tool()
    run_id = uuid.uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix="xiaoyan-task-graph-") as temp_dir:
        _FIXTURE_ROOT = Path(temp_dir)
        try:
            cases = [_run_case(case_id, text, expected, actions, run_id)
                     for case_id, text, expected, actions in COMPLEX_CASES]
        finally:
            _FIXTURE_ROOT = None
    identity = quality_session.event_identity(create=False)
    latencies = sorted(row["task_latency_ms"] for row in cases)
    p50 = latencies[(len(latencies) - 1) // 2]
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
    return {
        "metadata": {
            "release_version": RELEASE_VERSION,
            "git_commit": identity.get("git_commit", ""),
            "quality_session_id": identity.get("quality_session_id", ""),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "evidence_type": "offline_fixture_execution",
            "windows_field_tasks_completed": 0,
        },
        "cases": cases,
        "summary": {
            "passed": sum(row["passed"] for row in cases),
            "total": len(cases),
            "task_latency_p50_ms": p50,
            "task_latency_p95_ms": p95,
            "task_latency_max_ms": max(latencies),
            "failure_rate": round(sum(not row["passed"] for row in cases) / len(cases), 4),
        },
        "slowest_10": sorted(cases, key=lambda row: row["task_latency_ms"], reverse=True),
    }


def main() -> int:
    output = ROOT / "runtime" / "reports" / "complex_task_fixture_acceptance.json"
    report = run()
    write_verified_json(output, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["summary"]["passed"] == report["summary"]["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
