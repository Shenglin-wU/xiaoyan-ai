"""Unit tests for the Model Router (§9, §10). Model ids live ONLY here."""

import os

import pytest

from app.agent import model_router as mr


def test_select_model_by_tier_gemini():
    assert mr.select_model("gemini", mr.FAST) == "gemini-3.5-flash"
    assert mr.select_model("gemini", mr.REASONING) == "gemini-3.8-flash"
    assert mr.select_model("gemini", mr.VISION) == "gemini-3.5-flash"


def test_mode_fast_downgrades_reasoning_but_not_vision():
    assert mr.select_model("gemini", mr.REASONING, mode=mr.MODE_FAST) == mr.select_model("gemini", mr.FAST)
    # vision is a capability requirement; never downgraded by a speed mode
    assert mr.select_model("gemini", mr.VISION, mode=mr.MODE_FAST) == "gemini-3.5-flash"


def test_mode_quality_uses_strongest_tier():
    assert mr.select_model("gemini", mr.REASONING, mode=mr.MODE_QUALITY) == "gemini-3.1-pro-preview"


def test_unknown_provider_returns_none():
    assert mr.select_model("nope", mr.REASONING) is None


def test_supported_provider_models_are_routed_by_tier():
    assert mr.select_model("claude", mr.FAST) == "claude-haiku-4-5-20251001"
    assert mr.select_model("claude", mr.REASONING) == "claude-sonnet-5"
    assert mr.select_model("openai", mr.FAST) == "gpt-5.6-luna"
    assert mr.select_model("openai", mr.REASONING) == "gpt-5.6-terra"


def test_env_override(monkeypatch):
    monkeypatch.setenv("XIAOYAN_MODEL_GEMINI_FAST", "gemini-test-override")
    assert mr.select_model("gemini", mr.FAST) == "gemini-test-override"


def test_settings_override():
    got = mr.select_model("gemini", mr.FAST, overrides={"fast": "gemini-custom"})
    assert got == "gemini-custom"


def test_default_model_is_reasoning_tier():
    assert mr.default_model("gemini") == "gemini-3.8-flash"


def test_classify_task_fast_vs_reasoning():
    fast = {"intent": "open_app", "confidence": 0.9, "risk_level": "low",
            "clarification_required": False}
    assert mr.classify_task(fast) == mr.FAST
    research = {"intent": "research", "confidence": 0.8, "risk_level": "low",
                "clarification_required": False}
    assert mr.classify_task(research) == mr.REASONING
    risky = {"intent": "delete_files", "confidence": 0.9, "risk_level": "high",
             "clarification_required": True}
    assert mr.classify_task(risky) == mr.REASONING


def test_no_hardcoded_model_ids_outside_router():
    """Guard against rule "模型名稱不得寫死在程式各處": the only place a concrete
    Claude/GPT model id string may appear under app/ is model_router.py."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2] / "app"
    pat = re.compile(r"(claude-(haiku|sonnet|opus|fable)|gpt-4o)")
    offenders = []
    for p in root.rglob("*.py"):
        if p.name == "model_router.py":
            continue
        txt = p.read_text(encoding="utf-8")
        for i, line in enumerate(txt.splitlines(), 1):
            if pat.search(line) and "DEFAULT_MODEL" not in line and not line.strip().startswith("#"):
                offenders.append(f"{p.name}:{i}: {line.strip()}")
    assert not offenders, "hardcoded model ids found outside model_router:\n" + "\n".join(offenders)
