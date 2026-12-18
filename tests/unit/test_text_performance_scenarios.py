import json

from scripts import run_text_performance_scenarios as runner


def test_scenario_matrix_meets_diagnostic_coverage():
    assert len(runner.SCENARIOS) >= 30
    assert len({row[1] for row in runner.SCENARIOS}) >= 5
    assert len({row[2] for row in runner.SCENARIOS}) >= 3
    assert len({row[0] for row in runner.SCENARIOS}) == len(runner.SCENARIOS)
    rendered = json.dumps(runner.SCENARIOS, ensure_ascii=False)
    assert "\ufffd" not in rendered
    assert "楊梅" in rendered
    assert "YouTube" in rendered


def test_stage_latency_uses_real_milestone_deltas():
    result = runner._stage_latencies({
        "milestones_ms": {
            "input_received": 2,
            "route_selected": 12,
            "provider_started": 20,
            "provider_first_token": 65,
            "tool_started": 70,
            "tool_completed": 170,
            "verification_completed": 190,
            "task_completed": 220,
        }
    })

    assert result == {
        "route_classification_ms": 10.0,
        "provider_ms": 45.0,
        "tool_ms": 100.0,
        "verification_ms": 20.0,
        "task_total_ms": 218.0,
    }


def test_task_elapsed_prefers_full_task_milestone_over_inner_loop_subtotal():
    row = {
        "metrics": {"total_elapsed_ms": 1359},
        "stage_latencies": {"task_total_ms": 2750},
        "wall_elapsed_ms": 2865,
    }

    assert runner._task_elapsed(row) == 2750.0
