"""「Nothing matched」 is not a finding — the rule and the guard that enforces it."""

from __future__ import annotations

from app.agent import fallthrough as ft, target_resolver, task_complexity, understanding


def test_an_unrecognised_turn_is_reported_as_unresolved_everywhere():
    """All three layers fall through on the same turn, and each says so."""
    text = "隨便講一句沒有任何規則會匹配的話"
    assert ft.reason_unresolved(task_complexity.classify(text)) is True
    assert ft.intent_unresolved(understanding.understand(text, {})) is True
    assert ft.stage_unresolved(target_resolver.resolve(text, {})) is True


def test_a_recognised_turn_is_not_unresolved():
    """The predicate must distinguish 「we know」 from 「we do not」, or it is useless."""
    assert ft.reason_unresolved(task_complexity.classify("幫我做一個 Excel")) is False
    assert ft.reason_unresolved(task_complexity.classify("早安")) is False


def test_predicates_tolerate_missing_input():
    assert ft.intent_unresolved(None) is False
    assert ft.stage_unresolved({}) is False
    assert ft.reason_unresolved(None) is False


def test_the_guard_fails_on_a_new_raw_comparison(tmp_path, monkeypatch):
    """A lint nobody has seen fire is a lint nobody can trust.

    The guard is what stops the next 「treat the default as a decision」 from being
    typed in silently; this proves it actually rejects one.
    """
    import scripts.architecture_health_check as hc

    app_dir = tmp_path / "app"
    (app_dir / "agent").mkdir(parents=True)
    (app_dir / "agent" / "offender.py").write_text(
        'def f(u):\n    return u.get("intent") == "chat_or_unknown"\n', encoding="utf-8")

    monkeypatch.setattr(hc, "APP", app_dir)
    monkeypatch.setattr(hc, "ROOT", tmp_path)
    monkeypatch.setattr(hc, "problems", [])
    hc.check_fallthrough_not_read_as_decision()

    assert hc.problems, "the guard did not reject a raw comparison"
    assert "offender.py" in hc.problems[0]


def test_the_guard_passes_when_the_predicates_are_used(tmp_path, monkeypatch):
    import scripts.architecture_health_check as hc

    app_dir = tmp_path / "app"
    (app_dir / "agent").mkdir(parents=True)
    (app_dir / "agent" / "good.py").write_text(
        "from app.agent import fallthrough\n\n"
        "def f(u):\n    return fallthrough.intent_unresolved(u)\n", encoding="utf-8")

    monkeypatch.setattr(hc, "APP", app_dir)
    monkeypatch.setattr(hc, "ROOT", tmp_path)
    monkeypatch.setattr(hc, "problems", [])
    hc.check_fallthrough_not_read_as_decision()

    assert hc.problems == []


def test_the_guard_also_fails_on_a_comparison_through_the_constant(tmp_path, monkeypatch):
    """Publishing the sentinels made `== fallthrough.UNRESOLVED_STAGE` the natural
    spelling, and a grep for string literals would never have seen it."""
    import scripts.architecture_health_check as hc

    app_dir = tmp_path / "app"
    (app_dir / "agent").mkdir(parents=True)
    (app_dir / "agent" / "sneaky.py").write_text(
        "from app.agent import fallthrough\n\n"
        "def f(stage):\n    return stage == fallthrough.UNRESOLVED_STAGE\n",
        encoding="utf-8")

    monkeypatch.setattr(hc, "APP", app_dir)
    monkeypatch.setattr(hc, "ROOT", tmp_path)
    monkeypatch.setattr(hc, "problems", [])
    hc.check_fallthrough_not_read_as_decision()

    assert hc.problems, "an imported-constant comparison slipped through"
    assert "sneaky.py" in hc.problems[0]


def test_mode_policy_names_the_unresolved_case_honestly():
    """It reported 「conversation_only」 for a turn nothing had recognised, and the
    tool policy then had to undo that conclusion downstream."""
    from app.agent import mode_policy, target_resolver, understanding

    text = "幫我做一個 Excel"
    resolution = target_resolver.resolve(text, {})
    decision = mode_policy.decide(resolution, understanding.understand(text, {}))

    assert decision["reason"] == "no_site_or_app_recognised"
    assert decision["open_target_first"] is False
