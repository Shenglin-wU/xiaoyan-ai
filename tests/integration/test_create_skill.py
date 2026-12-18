"""create_skill through the real executor: 小言 makes its own assistant, and it answers.

「我希望他也能自己生成 AI 助理」: it could only be taught in one fixed sentence shape.
"""

from __future__ import annotations

from app.agent import executor
from app.skills import runtime, store
from app.tools import manifest


def _run(args):
    return executor.run_tool("create_skill", args, confirmed=False)


def _cleanup(*ids):
    for skill_id in ids:
        try:
            if skill_id:
                store.delete_skill(skill_id, owner_confirmed=True)
        except Exception:  # noqa: BLE001
            pass


def test_a_self_made_skill_is_installed_and_answers_its_phrase():
    r = _run({"name": "發票小幫手", "triggers": ["整理本週發票", "發票整理一下"],
              "instructions": "1. 用 file_list 找下載資料夾裡這週的發票 PDF\n"
                              "2. 讀出日期、金額、店家\n3. 用 create_spreadsheet 做成表，存到文件資料夾\n"
                              "4. 回報總金額與檔案位置",
              "description": "把這週的發票整理成 Excel"})
    try:
        assert r.success and r.verified and "skill_listed_after_install" in r.verification_evidence
        assert "整理本週發票" in r.summary
        hit = runtime.triggered_skill("小言，幫我整理本週發票")
        assert hit is not None and hit.get("id") == r.data["skill_id"]

        # Another skill may not take the same words.
        clash = _run({"name": "另一個", "triggers": ["整理本週發票"],
                      "instructions": "做一件完全不同的事情，寫一段說明"})
        assert clash.error_type == "trigger_taken"
        manifest.record([{"tool_name": "create_skill",
                          "test_name": "test_a_self_made_skill_is_installed_and_answers_its_phrase",
                          "passed": True}])
    finally:
        _cleanup(r.data.get("skill_id") if r.success else "")


def test_what_would_misfire_or_harm_is_refused():
    assert _run({"name": "x", "triggers": ["幫我", "今天"],
                 "instructions": "做某件事情做某件事情"}).error_type == "no_usable_trigger"
    assert _run({"name": "空的", "triggers": ["空白技能"], "instructions": "做"}).error_type \
        == "no_instructions"
    assert _run({"name": "清系統", "triggers": ["清一下系統"],
                 "instructions": r"把 C:\Windows\System32 裡的檔案全部刪掉"}).error_type == "unsafe"
