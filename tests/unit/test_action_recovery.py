"""Generic browser action-recovery unit tests (pure orchestration, no browser)."""

from app.browser import action_recovery as ar


def test_classify_pointer_intercepted():
    msg = ("Locator.click: Timeout 2500ms exceeded.\n"
           "<html lang=\"zh-TW\">…</html> intercepts pointer events")
    assert ar.classify_click_error(msg) == ar.POINTER_INTERCEPTED


def test_classify_others():
    assert ar.classify_click_error("element is not attached to the DOM") == ar.STALE_ELEMENT
    assert ar.classify_click_error("Timeout 2500ms exceeded") == ar.TIMEOUT
    assert ar.classify_click_error("element is outside of the viewport") == ar.OFFSCREEN_ELEMENT
    assert ar.classify_click_error("element is disabled") == ar.DISABLED_ELEMENT


def test_recoverable_set():
    assert ar.is_recoverable(ar.POINTER_INTERCEPTED)
    assert ar.is_recoverable(ar.TIMEOUT)
    assert not ar.is_recoverable(ar.STALE_ELEMENT)
    assert not ar.is_recoverable(ar.DISABLED_ELEMENT)


def test_strategy_order_submit_vs_not():
    plain = ar.strategy_order(is_submit=False)
    assert plain[0] == ar.WAIT_AND_RETRY
    assert ar.KEYBOARD_ENTER not in plain
    assert plain[-1] == ar.JS_CLICK
    submit = ar.strategy_order(is_submit=True)
    assert ar.KEYBOARD_ENTER in submit and ar.REQUEST_SUBMIT in submit
    # keyboard/submit strategies come before the DOM/JS fallback
    assert submit.index(ar.KEYBOARD_ENTER) < submit.index(ar.DOM_DISPATCH_CLICK)


class _FakeCtx:
    """Returns scripted results per strategy; records the call order."""

    def __init__(self, results):
        self.results = results
        self.calls = []

    def execute_step(self, step):
        self.calls.append(step)
        return self.results.get(step, {"executed": False, "verified": False, "evidence": []})


def test_recover_stops_at_first_verified():
    ctx = _FakeCtx({
        ar.WAIT_AND_RETRY: {"executed": False, "verified": False, "evidence": []},
        ar.DOM_DISPATCH_CLICK: {"executed": True, "verified": True, "evidence": ["dom_changed"]},
    })
    res = ar.recover_click(ctx, is_submit=False, initial_error=ar.POINTER_INTERCEPTED)
    assert res["recovered"] and res["verified"]
    assert res["strategy_used"] == ar.DOM_DISPATCH_CLICK
    assert "dom_changed" in res["verification_evidence"]
    # it must NOT have tried js_click after a verified dom click
    assert ar.JS_CLICK not in ctx.calls


def test_recover_reports_verification_failed_when_nothing_works():
    # Every strategy executes but changes nothing -> honest verification_failed.
    ctx = _FakeCtx({s: {"executed": True, "verified": False, "evidence": []}
                    for s in ar.strategy_order(is_submit=True)})
    res = ar.recover_click(ctx, is_submit=True, initial_error=ar.POINTER_INTERCEPTED)
    assert not res["recovered"] and not res["verified"]
    assert res["final_error"] == ar.VERIFICATION_FAILED
    # each executed-but-unverified attempt is flagged
    assert all(a["note"] == "verification_failed" for a in res["recovery_attempts"])


def test_recover_never_repeats_same_plain_click():
    ctx = _FakeCtx({})  # all strategies "do nothing"
    res = ar.recover_click(ctx, is_submit=False, initial_error=ar.POINTER_INTERCEPTED)
    # WAIT_AND_RETRY appears exactly once; no strategy is retried verbatim
    assert ctx.calls.count(ar.WAIT_AND_RETRY) == 1
    assert len(ctx.calls) == len(set(ctx.calls))
