"""A model writing a long answer is not a model that is stuck.

「我是房仲，想在網路上免費推廣物件…」 came back as 「我這次想太久、超過時間了…你可以把
問題講短一點」 after 20 seconds — for an ordinary question the same build answered in
730 characters when it was left alone. The provider deadline was absolute, so a
steady stream of tokens was killed mid-sentence once the clock ran out.

Tokens arriving is proof the provider is alive. Silence is what a timeout is for.
"""

from __future__ import annotations

import inspect

from app.agent import loop


def test_the_deadline_follows_activity_not_the_clock():
    source = inspect.getsource(loop._generate_with_heartbeat)
    assert "stall_s - idle" in source, "the wait must be measured from the last token"
    assert "deadline = time.monotonic() + max(0.1, float(timeout_s))" not in source


def test_a_hard_ceiling_still_applies():
    """A slow trickle must not be able to hold a turn open for ever."""
    source = inspect.getsource(loop._generate_with_heartbeat)
    assert "hard_deadline" in source
    assert loop.PROVIDER_HARD_LIMIT_S >= 60


def test_the_stall_and_the_ceiling_are_reported_differently():
    """「stuck」 and 「this took too long overall」 need different diagnoses, so the
    error says which one happened."""
    source = inspect.getsource(loop._generate_with_heartbeat)
    assert "stalled" in source and "exceeded hard limit" in source


def test_a_provider_that_never_streams_is_unchanged():
    """Without deltas last_activity never moves, so idle grows from the start and the
    behaviour is the old absolute timeout — no silent change for non-streaming
    providers."""
    source = inspect.getsource(loop._generate_with_heartbeat)
    assert 'state["last_activity"] = time.monotonic()' in source


def _timeout_reply(message: str) -> str:
    """Drive the real loop against a provider that trips the given timeout, and read
    the envelope the USER would see. The first version of these tests only checked
    that strings existed in the source, which review rightly called out: the message
    the person reads is the thing that was wrong."""
    from app.agent import loop as loop_module
    from app.agent.providers.scripted import ScriptedProvider

    class _Timeouts(ScriptedProvider):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            raise TimeoutError(message)

    envelope = loop_module.run_tool_loop(_Timeouts([]), "幫我想幾個推廣管道")
    return str(envelope.get("friendly_message") or "")


def test_a_stalled_provider_says_it_was_slow():
    reply = _timeout_reply("provider stalled (30.0s idle / 180s total)")
    assert "想太久" in reply


def test_a_long_answer_is_not_blamed_on_the_question():
    """Hitting the overall ceiling while text was still arriving means the REPLY ran
    long. Telling the user to shorten their question is the wrong diagnosis, and it
    was still what they got after the timeout itself was fixed."""
    reply = _timeout_reply("provider exceeded hard limit (30.0s idle / 180s total)")
    assert "回答比較長" in reply
    assert "把問題講短一點" not in reply


def test_tool_arguments_count_as_the_provider_being_alive():
    """Tool arguments stream with no text at all, so a provider busy writing a long
    document body looked idle. on_delta cannot carry them — that JSON would land on
    screen and in the spoken preview — so the signal is separate."""
    import inspect

    from app.agent.providers import claude

    source = inspect.getsource(claude.ClaudeAgentProvider.generate)
    index = source.index("input_json_delta")
    assert "on_activity()" in source[index:index + 500]


def test_the_ceiling_belongs_to_the_turn_not_the_round():
    """Recomputing it per provider call made it rounds x 180s, which limits nothing a
    user experiences."""
    source = inspect.getsource(loop._drive)
    assert "turn_hard_deadline = turn_started + PROVIDER_HARD_LIMIT_S" in source
    # it may move only while the work keeps moving, and never past one fixed cap
    assert "turn_started + PROVIDER_HARD_LIMIT_S + TURN_TIME_EXTENSION_MAX_S" in source
    assert "hard_deadline_at=turn_hard_deadline" in source
