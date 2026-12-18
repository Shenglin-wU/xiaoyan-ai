from app.agent import task_graph


def test_task_graph_requires_verified_result_before_step_completion():
    graph = task_graph.build(
        "task-1", "建立報告", "L2_bounded_multi_step",
        {"requested_actions": ["read", "create_pdf"],
         "success_conditions": ["source read", "pdf exists"]},
    )
    first = task_graph.current(graph)
    graph = task_graph.note_tool_result(
        graph, signature="read:a", success=True, verified=False,
        error="", evidence=[],
    )
    assert graph["status"] == "blocked"
    assert first["step_id"] not in graph["completed_steps"]


def test_task_graph_advances_only_after_post_execution_verification():
    graph = task_graph.build(
        "task-2", "建立報告", "L2_bounded_multi_step",
        {"requested_actions": ["read", "create_pdf"],
         "success_conditions": ["source read", "pdf exists"]},
    )
    first_id = graph["current_step"]
    graph = task_graph.note_tool_result(
        graph, signature="read:a", success=True, verified=True,
        evidence=[{"source": "file_read"}], executed=True,
        tool="file_read", input_hash="abc123", duration_ms=42,
    )
    assert first_id in graph["completed_steps"]
    assert graph["current_step"] != first_id
    assert graph["status"] != "completed"
    completed = next(step for step in graph["subtasks"] if step["step_id"] == first_id)
    assert completed["tool"] == "file_read"
    assert completed["input_hash"] == "abc123"
    assert completed["executed"] is True
    assert completed["verified"] is True
    assert completed["evidence"] == [{"source": "file_read"}]
    assert completed["error"] == ""
    assert completed["duration_ms"] == 42


def test_success_without_execution_is_blocked_and_uses_recovery_ladder():
    graph = task_graph.build(
        "task-3", "建立報告", "L2_bounded_multi_step",
        {"requested_actions": ["create_pdf"], "success_conditions": ["pdf exists"]},
    )
    graph = task_graph.note_tool_result(
        graph, signature="create:a", success=True, executed=False, verified=True,
        tool="document_create_pdf", input_hash="hash", duration_ms=3,
    )
    step = task_graph.current(graph)
    assert graph["status"] == "blocked"
    assert step["status"] == "blocked"
    assert step["recovery"]["action"] == "refresh_state"


def test_response_only_graph_does_not_require_a_fake_tool_execution():
    graph = task_graph.build(
        "task-chat", "解釋這個概念", "L2_bounded_multi_step", {}
    )
    assert graph["execution_required"] is False
    assert task_graph.completion_decision(graph) == {
        "completed": True,
        "status": "response_completed",
        "next_action": "",
    }
