from app.runtime import process_metrics


def test_process_metrics_are_available_and_privacy_safe():
    result = process_metrics.snapshot()

    assert result["available"] is True
    assert result["pid"] > 0
    assert result["python_thread_count"] > 0
    assert result["process_cpu_time_s"] >= 0
    assert result["privacy"] == "resource_counts_only"
    assert not ({"path", "command_line", "account", "token"} & set(result))
    if "working_set_mb" in result:
        assert result["working_set_mb"] > 0
        assert result["private_mb"] > 0
        assert result["handle_count"] > 0
