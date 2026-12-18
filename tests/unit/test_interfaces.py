"""Unit tests for the input/output interface layer (§14) and metrics (§17)."""

import pytest

from app.agent.metrics import Stopwatch, TaskMetrics
from app.agent.response_composer import compose
from app.agent import progress
from app.interfaces.input import TextInput, VoiceInput


def test_text_input_normalizes_to_inbound():
    msg = TextInput().to_inbound("打開記事本")
    assert msg.content == "打開記事本"
    assert msg.modality == "text" and msg.confidence == 1.0


def test_voice_input_is_staged_and_honest():
    vi = VoiceInput()
    caps = vi.capabilities()
    assert caps["enabled"] is False and caps["modality"] == "voice"
    assert "小言" in caps["wake_words"]
    with pytest.raises(NotImplementedError):
        vi.to_inbound(b"audio")


def test_voice_input_capabilities_use_configured_wake_name(monkeypatch):
    from app.db import database

    monkeypatch.setattr(database, "get_setting",
                        lambda k, d=None: "小美" if k == "assistant_nickname" else (d or ""))
    caps = VoiceInput().capabilities()
    assert caps["wake_words"] == ["小美"]
def test_metrics_accumulate_usage():
    m = TaskMetrics()
    m.add_usage({"input_tokens": 100, "output_tokens": 20})
    m.add_usage({"input_tokens": 50, "output_tokens": 10})
    assert m.prompt_input_tokens == 150 and m.output_tokens == 30
    d = m.to_dict()
    assert d["prompt_input_tokens"] == 150


def test_metrics_milestones_are_monotonic_and_set_once():
    m = TaskMetrics()
    accepted = m.mark("request_accepted_ms")
    assert m.mark("request_accepted_ms") == accepted
    completed = m.mark("task_completed_ms")
    assert completed >= accepted
    assert "_origin" not in m.to_dict()


def test_stopwatch_monotonic():
    sw = Stopwatch()
    assert sw.lap() >= 0
    assert sw.total_ms() >= 0
