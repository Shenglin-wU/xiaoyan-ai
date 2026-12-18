import re

from scripts import complex_task_fixture_acceptance as acceptance


def test_ten_complex_fixtures_execute_through_canonical_loop():
    report = acceptance.run()
    assert report["summary"]["total"] == 10
    assert report["summary"]["passed"] == 10
    assert report["metadata"]["windows_field_tasks_completed"] == 0
    for case in report["cases"]:
        assert case["evidence_scope"] == "offline_fixture"
        assert case["windows_field_evidence"] is False
        assert case["durable_task_graph_status"] == case["task_graph_status"]
        if case["final_result"] == "blocked_by_real_authorization":
            assert case["result_status"] == "等待確認"
            assert any(not step["executed"] for step in case["steps"])
        else:
            assert all(step["tool"] == "acceptance_fixture_verified_step"
                       for step in case["steps"])
            assert all(step["executed"] and step["verified"] for step in case["steps"])
            assert all(step["evidence"] for step in case["steps"])
        for step in case["steps"]:
            if step["executed"]:
                assert re.fullmatch(r"[0-9a-f]{64}", step["input_hash"])
