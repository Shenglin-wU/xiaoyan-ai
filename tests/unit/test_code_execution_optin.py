"""Running code is available when it is asked for, not as an escape hatch.

A research turn whose web_fetch failed tried to write Python to download the page
itself — even though the browser had already read it — and stopped on the
confirmation gate with the content in hand. A tool that needs the user's permission
is not a retry mechanism, so it is withheld unless the request actually asks for it.
"""

from __future__ import annotations

import pathlib

from app.agent import tool_access_policy as policy

_SCHEMAS = [{"name": n} for n in
            ("web_search", "web_fetch", "create_document", "data_analyze", "run_python")]


def _exposed(text: str) -> set:
    """Go through the REAL understanding, not a hand-written intent.

    The first version of these tests passed intent="save_result" themselves, which
    hid the actual defect: understanding returns chat_or_unknown for a code request,
    the policy read that fall-through as 「just chatting」, and the turn got ZERO
    tools — so 「幫我跑一段程式看看結果」 could only be talked about. Constructing
    favourable input is how a test agrees with you instead of checking you.
    """
    from app.agent import understanding

    decision = policy.decide(understanding.understand(text, {}))
    return {s["name"] for s in policy.filter_schemas(_SCHEMAS, decision)}


def test_a_research_task_does_not_get_code_execution():
    assert "run_python" not in _exposed("幫我查今天的房地產新聞，整理成一份 Word 檔")
    assert "run_python" not in _exposed("幫我算 120、340、55 的平均")


def test_asking_for_code_still_gets_it():
    """The capability is real and stays available to the request that wants it."""
    for text in ("幫我寫一段 python 程式算複利",
                 "幫我跑一段程式看看結果",
                 "用 python 幫我處理這個 csv"):
        assert "run_python" in _exposed(text), text


def test_withholding_one_tool_does_not_disturb_the_rest():
    kept = _exposed("幫我查今天的房地產新聞，整理成一份 Word 檔")
    assert {"web_search", "web_fetch", "create_document", "data_analyze"} <= kept


def test_the_read_only_mode_is_unchanged():
    """That path allows an explicit list, and code was never on it."""
    decision = policy.decide({"original_text": "比較一下這兩個方案", "intent": "research"})
    if decision["mode"] == "read_only_research":
        assert "run_python" not in (decision.get("allowed_tools") or [])


def test_a_code_request_is_recognised_as_work_at_all():
    """Found by review. Without a rule for it, running code fell through to the L2
    default and chat_or_unknown, and the turn was answered with no tools of any kind
    — the failure mode CLAUDE.md records for exactly this reason."""
    from app.agent import task_complexity

    for text in ("幫我跑一段程式看看結果", "執行以下程式碼", "請執行這個 script",
                 "幫我執行下面這段 Python"):
        assert task_complexity.classify(text).reason == "code_execution_requested", text
        assert _exposed(text), f"{text} was left with no tools at all"


def test_talking_about_programming_is_not_a_code_request():
    from app.agent import task_complexity

    for text in ("這個程式設計課程好嗎", "幫我寫一份停水通知", "幫我算 120、340 的平均"):
        assert not task_complexity.asks_for_code(text), text


def test_the_rule_has_one_definition():
    """A second copy would disagree the first time either was widened."""
    source = pathlib.Path("app/agent/tool_access_policy.py").read_text(encoding="utf-8")
    assert "task_complexity.asks_for_code(" in source
    assert "re.compile(" not in source


def test_a_denied_tool_is_removed_from_an_allow_list_too():
    """Both filters have to compose, or a future allow-list would reinstate it."""
    decision = {"allowed_tools": ["web_search", "run_python"], "denied_tools": ["run_python"]}
    assert {s["name"] for s in policy.filter_schemas(_SCHEMAS, decision)} == {"web_search"}
