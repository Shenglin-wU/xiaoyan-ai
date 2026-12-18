from scripts import understanding_baseline


def test_percentile_is_deterministic():
    assert understanding_baseline.percentile([1, 2, 3, 4, 5], 0.95) == 4


def test_evaluate_reports_failures_without_executing_tools():
    report = understanding_baseline.evaluate([
        {"text": "播放爵士樂", "intent": "play_media", "clarify": False},
        {"text": "播放爵士樂", "intent": "wrong", "clarify": False},
    ])
    assert report["cases"] == 2
    assert report["passed_cases"] == 1
    assert report["case_accuracy"] == 0.5
    assert len(report["failures"]) == 1
