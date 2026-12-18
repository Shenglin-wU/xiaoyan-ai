"""Real run_python integration test.

Drives run_python through the registry/executor: asserts it is confirmation-gated
(high risk), that a confirmed run really executes and captures stdout, that a failing
program is reported honestly (never faked), and that empty code fails. Records the
manifest on pass so the tool is exposed.
"""

from __future__ import annotations

from app.agent import executor
from app.tools import manifest


def _run(args, confirmed=False):
    return executor.run_tool("run_python", args, confirmed=confirmed)


def test_run_python_confirm_gate_execute_and_manifest():
    # 高風險 → 未確認不執行
    pending = _run({"code": "print('hi')"}, confirmed=False)
    assert not pending.success and pending.needs_confirmation

    # 確認後真的執行,取得 stdout
    r = _run({"code": "print('hi'); print(2+2)"}, confirmed=True)
    assert r.success and r.executed and r.verified
    assert "hi" in r.data["stdout"] and "4" in r.data["stdout"]
    assert r.data["returncode"] == 0 and r.data["code_succeeded"] is True

    # 程式出錯 → 誠實回報(不假裝成功)
    bad = _run({"code": "raise ValueError('boom')"}, confirmed=True)
    assert bad.data["returncode"] != 0 and bad.data["code_succeeded"] is False
    assert "ValueError" in bad.data["stderr"]

    # 空程式 → 失敗
    empty = _run({"code": "   "}, confirmed=True)
    assert not empty.success

    manifest.record([{"tool_name": "run_python",
                      "test_name": "test_run_python_confirm_gate_execute_and_manifest",
                      "passed": True}])
