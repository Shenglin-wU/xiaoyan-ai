"""A multi-step task has to reach its deliverable, not stop at a plausible half.

Every chained case in the benchmark failed the same way: an answer in under two
seconds, zero tools, no file. Three distinct causes, each of which let a task look
finished while the thing the user asked for was never produced.
"""

from __future__ import annotations

import inspect

from app.agent import deliverable_gate, loop


def test_a_fast_route_declines_a_turn_that_asked_for_a_file():
    """「查新聞…整理成 Word 檔」 has two halves. The news route recognised the first,
    answered it, and dropped the second — success reported for half a job."""
    assert deliverable_gate.allows_fast_route("幫我查今天的房地產新聞，挑三則重點，整理成一份 Word 檔") is False
    assert deliverable_gate.allows_fast_route("把剛剛那三個開場白做成一份 Word 檔") is False


def test_a_plain_question_still_takes_the_fast_route():
    """The gate must not push ordinary questions into the slow path."""
    assert deliverable_gate.allows_fast_route("幫我查一下今天的房地產新聞重點") is True
    assert deliverable_gate.allows_fast_route("今天台北天氣如何？") is True


def test_the_news_route_itself_declines_wherever_it_is_called():
    """Gating one call site was not enough — there are two, and the ungated one kept
    answering with a bare news list and no file."""
    from app.agent import router_news

    assert router_news._resolve_news_list(
        "unit-test", "幫我查今天的房地產新聞，挑三則重點，整理成一份 Word 檔", None) is None


def test_gathering_stops_so_the_deliverable_can_start():
    """One request ran nine searches and three fetches before writing the file — 39s,
    and often the step budget was gone first. The identical-signature guard cannot see
    this: every query differs, so the cap is on the tool, not its arguments."""
    enough = [{"tool": "web_search", "success": True}] * loop.MAX_GATHERING_CALLS
    assert loop._overused_gathering_tool(enough) == "web_search"
    assert loop._overused_gathering_tool(enough[:-1]) == ""


def test_failed_lookups_are_not_mistaken_for_enough_material():
    """Counting failures pre-empted the honest source-failure stop and told a model
    with no data to go and write the deliverable."""
    dead = [{"tool": "browser_navigate", "success": False}] * (loop.MAX_GATHERING_CALLS + 2)
    assert loop._overused_gathering_tool(dead) == ""


def test_a_derived_column_needs_no_confirmation():
    """每坪單價 is 總價 ÷ 坪數, and there was no unprivileged way to compute one: the
    model reached for run_python, which is gated, so the task stopped mid-chain asking
    permission to do arithmetic."""
    from app.tools import registry

    registry.ensure_loaded()
    result = registry.dispatch("data_analyze", {"ratio": {
        "label": "每坪單價",
        "numerator": ["980萬", "1250萬", "870萬"],
        "denominator": ["32", "41", "29"]}})
    assert result.success and result.verified
    assert result.data["ratio"]["pairs"] == 3
    assert result.data["ratio"]["mean"] > 0


def test_a_ratio_drops_unusable_pairs_and_says_so():
    from app.agent import data_analysis

    out = data_analysis.ratio_series(["100", "200", "bad"], ["0", "4", "5"])
    assert out["pairs"] == 1          # zero denominator and unparseable value dropped
    assert out["dropped"] >= 1


def test_a_nudge_is_advice_so_there_is_also_a_ceiling():
    """The soft cap only asks. One run ignored it and went to twelve searches, sixteen
    rounds and 83 seconds with no document, so past a firm limit the call is refused."""
    assert loop.MAX_GATHERING_CALLS_HARD > loop.MAX_GATHERING_CALLS
    source = inspect.getsource(loop._drive)
    assert "gathering_limit_reached" in source
    assert "executed=False" in source[source.index("gathering_limit_reached") - 600:
                                      source.index("gathering_limit_reached") + 200]


def test_the_ceiling_counts_failures_too():
    """It counted only successes, so twelve searches of which seven failed never
    reached a limit of five while the turn ran away. A search that finds nothing costs
    a model round exactly like one that works."""
    source = inspect.getsource(loop._drive)
    index = source.index("MAX_GATHERING_CALLS_HARD")
    window = source[index - 400:index]
    assert 'st.get("tool") == tc.name)' in window
    assert 'st.get("success")' not in window


def test_browser_reads_count_only_when_a_deliverable_was_asked_for():
    """Driving a page needs many snapshots, so capping them during an operation would
    cut short the work. When the goal is a document, an eleventh page read is research
    that has stopped knowing when to finish."""
    assert "browser_snapshot" not in loop._GATHERING_TOOLS
    assert "browser_snapshot" in loop._GATHERING_TOOLS_FOR_DELIVERABLE
    assert set(loop._GATHERING_TOOLS) < set(loop._GATHERING_TOOLS_FOR_DELIVERABLE)
