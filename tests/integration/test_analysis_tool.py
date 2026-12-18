"""data_analyze tool integration test — local numeric computation through the
registry/executor (records the manifest so the tool is exposed)."""

from app.agent import executor
from app.tools import manifest


def _run(args):
    return executor.run_tool("data_analyze", args, confirmed=False)


def test_data_analyze_overall_and_groups_and_manifest():
    r = _run({"values": ["35.2萬", "36萬", "34.8萬", "無"]})
    assert r.success and r.verified
    assert r.data["overall"]["count"] == 3
    assert r.data["overall"]["mean"] > 0
    assert "computed_locally" in r.verification_evidence

    g = _run({"groups": {"每坪單價": ["35萬", "36萬"], "總價": ["1200萬"]}})
    assert g.success
    assert g.data["groups"]["每坪單價"]["count"] == 2
    assert g.data["groups"]["總價"]["count"] == 1

    manifest.record([{"tool_name": "data_analyze",
                      "test_name": "test_data_analyze_overall_and_groups_and_manifest",
                      "passed": True}])


def test_data_analyze_no_valid_numbers_is_honest():
    r = _run({"values": ["無", "查無資料", ""]})
    assert not r.success and r.error_type == "no_valid_numbers"


def test_data_analyze_evaluates_expressions():
    """「1200 元打 85 折」 took five rounds: there was no calculator, only statistics."""
    r = _run({"expressions": ["1200*0.85", "（350＋420）÷2", "3萬*12", "15%*2000"]})
    assert r.success and r.verified and "computed_locally" in r.verification_evidence
    assert [a["value"] for a in r.data["expressions"]] == [1020.0, 385.0, 360000.0, 300.0]
    assert "1200*0.85 = 1,020" in r.summary


def test_data_analyze_refuses_what_is_not_arithmetic():
    r = _run({"expressions": ["__import__('os')", "9**9**9"]})
    assert not r.success and r.error_type == "not_arithmetic"
    partial = _run({"expressions": ["2+2", "hello"]})
    assert partial.success and partial.data["failed"] == ["hello"]


def test_expressions_and_statistics_in_one_call_are_both_answered():
    r = _run({"expressions": ["1200*0.85"], "values": ["10", "20", "30"]})
    assert r.success and r.data["expressions"][0]["value"] == 1020.0
    assert r.data["overall"]["sum"] == 60
    assert "1,020" in r.summary and "平均 20" in r.summary

