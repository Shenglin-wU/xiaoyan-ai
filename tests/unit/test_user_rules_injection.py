"""User-editable judging rules (local, per-machine) are injected into the vision prompt
for style reading, actually influence the judgment, and safe-degrade when absent."""

from __future__ import annotations

import pytest

from app.agent import user_rules
from app.browser import vision_text_reader as vtr


@pytest.fixture(autouse=True)
def _clean():
    user_rules.set_rules("")
    yield
    user_rules.set_rules("")


def _png(tmp_path):
    p = tmp_path / "s.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    return str(p)


# ── (d) rules are readable / editable / persist across a restart ────────────
def test_d_rules_persist(tmp_path):
    assert user_rules.get_style_rules() == ""
    user_rules.set_rules("我的貼文上方會顯示我的名字王小明")
    assert user_rules.get_style_rules() == "我的貼文上方會顯示我的名字王小明"
    # "restart": a fresh read from disk (module holds no cache) still has it
    assert user_rules.get_rules(user_rules.STYLE_LEARNING) == "我的貼文上方會顯示我的名字王小明"


# ── (a) the user's rule appears in the prompt handed to vision ───────────────
def test_a_rule_injected_into_vision_prompt(tmp_path):
    seen = {}

    def fake_vision(b64, mime, prompt):
        seen["prompt"] = prompt
        return '{"posts":[{"text":"我的貼文","authored_by_user":true,"truncated":false}]}'

    rule = "我的貼文上方有我的名字王小明；下方沒有別人的頭貼；要點查看更多才完整"
    vtr.read_posts(_png(tmp_path), vision_call=fake_vision, guidance=rule)
    assert rule in seen["prompt"]                          # the rule reached the model
    assert "使用者自訂判斷規則" in seen["prompt"]


def test_a_rule_loaded_from_file_when_not_passed(tmp_path):
    user_rules.set_rules("王小明才是我本人")
    seen = {}

    def fake_vision(b64, mime, prompt):
        seen["prompt"] = prompt
        return '{"posts":[]}'

    vtr.read_posts(_png(tmp_path), vision_call=fake_vision)  # guidance=None -> load file
    assert "王小明才是我本人" in seen["prompt"]


# ── (b) the rule actually steers the judgment (model honours it) ─────────────
def test_b_rule_steers_own_vs_other(tmp_path):
    def fake_vision(b64, mime, prompt):
        # a model that OBEYS the injected rule: only 王小明's post is the user's own
        if "王小明" in prompt:
            return ('{"posts":[{"text":"王小明的貼文","authored_by_user":true,"truncated":false},'
                    '{"text":"別人的貼文","authored_by_user":false,"truncated":false}]}')
        return ('{"posts":[{"text":"王小明的貼文","authored_by_user":true,"truncated":false},'
                '{"text":"別人的貼文","authored_by_user":true,"truncated":false}]}')

    res = vtr.read_posts(_png(tmp_path), vision_call=fake_vision,
                         guidance="我的名字是王小明，只有我名字下的才是我的")
    own = [p for p in res["posts"] if p.get("authored_by_user")]
    assert [p["text"] for p in own] == ["王小明的貼文"]     # rule honoured -> only mine


# ── (c) blank/missing rules -> safe-degrade to the base prompt, no error ─────
def test_c_blank_rules_safe_degrade(tmp_path):
    base_seen = {}

    def fake_vision(b64, mime, prompt):
        base_seen["prompt"] = prompt
        return '{"posts":[]}'

    res = vtr.read_posts(_png(tmp_path), vision_call=fake_vision, guidance="")
    assert res["available"] is True                         # no error
    assert "使用者自訂判斷規則" not in base_seen["prompt"]   # base prompt unchanged
    assert base_seen["prompt"] == vtr._POST_PROMPT


def test_c_unreadable_rules_never_raise(monkeypatch):
    # the real guard is inside user_rules: a disk read error -> "" (never raises),
    # so _prompt_with_guidance(None) safely falls back to the base prompt.
    monkeypatch.setattr("pathlib.Path.exists", lambda *a, **k: True)
    monkeypatch.setattr("pathlib.Path.read_text",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    assert user_rules.get_style_rules() == ""               # swallowed, no raise
    assert vtr._prompt_with_guidance(None) == vtr._POST_PROMPT


# ── settings API round-trips the rules ──────────────────────────────────────
def test_settings_api_round_trip():
    from app.api import settings as s

    s.set_style_rules(s.StyleRulesRequest(rules="我的判斷規則A"))
    assert s.get_style_rules()["rules"] == "我的判斷規則A"
