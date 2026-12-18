import json

from scripts import task_complexity_acceptance as acceptance


def test_acceptance_matrix_has_required_sizes_and_threshold():
    report = acceptance.run()
    assert len(report["simple"]) == 50
    assert len(report["complex"]) == 10
    assert report["summary"]["simple_success_rate"] >= 0.98
    assert all(row["provider_forbidden"] for row in report["simple"])
    assert all(row["field_test_required"] for row in report["complex"])


def test_complex_graph_cases_have_success_conditions():
    report = acceptance.run()
    assert all(row["verification"] == "contract_valid" for row in report["complex"])


def test_report_is_strict_utf8_json_with_identity_and_no_fake_task_latency(tmp_path):
    report = acceptance.run()
    output = tmp_path / "中文 路徑" / "驗收報告.json"
    loaded = acceptance.write_verified_json(output, report)
    with output.open("r", encoding="utf-8") as handle:
        assert json.load(handle) == loaded
    metadata = loaded["metadata"]
    assert metadata["release_version"]
    assert metadata["git_commit"]
    assert "quality_session_id" in metadata
    assert metadata["generated_at"]
    assert metadata["task_latency_measured"] is False
    assert all(row["task_latency_ms"] is None for row in loaded["simple"])
    assert all(row["task_latency_ms"] is None for row in loaded["complex"])


def test_utf8_roundtrip_supports_traditional_chinese_english_punctuation_and_paths(tmp_path):
    payload = {
        "繁中": "請找下載資料夾裡的成交報表！",
        "english": "Threads / LINE / YouTube",
        "filename": "成交報表（最終版）.xlsx",
        "path": r"C:\\使用者\\王小明\\桌面\\物件資料.pdf",
    }
    output = tmp_path / "mixed.json"
    assert acceptance.write_verified_json(output, payload) == payload


def test_mojibake_is_rejected(tmp_path):
    try:
        acceptance.write_verified_json(tmp_path / "bad.json", {"text": "abc\ufffd"})
    except ValueError as exc:
        assert "mojibake" in str(exc)
    else:
        raise AssertionError("U+FFFD must be rejected")
