"""Refactor safety net — characterization tests that PIN the cross-module WIRING (not
just the leaf modules). These guard behaviors a structural refactor would touch:
  - runtime_router consults + records experience memory around a visual click,
  - _with_conv forces Traditional Chinese + a short voice summary onto the envelope,
  - the style read path injects the user's saved rules into the vision prompt.
If a refactor breaks any wire, one of these goes red. Behavior must NOT change.
"""

from __future__ import annotations

import pytest

from app.agent import experience_memory as exp


@pytest.fixture(autouse=True)
def _clean_exp():
    exp.clear()
    yield
    exp.clear()


# ── WIRE 1: runtime_router <-> experience_memory (record + query helpers) ────
def test_runtime_experience_record_and_prior_wiring(monkeypatch):
    from app.browser import runtime_router as rr

    monkeypatch.setitem(rr._OBS, "page_type", "profile")
    monkeypatch.setitem(rr._OBS, "capture", {"image_size": (1000, 600)})
    target = {"role": "avatar", "bounds": [900, 10, 950, 40], "id": "a"}

    # the router records an outcome for the acted-on target...
    rr._exp_record("read_my_posts", target, "no_effect")
    sit = rr._exp_situation("read_my_posts")
    act = rr._exp_action(target)
    assert exp.stats(sit, act)["fail"] == 1                 # recorded as a failure
    # ...and exposes a prior callable that reflects it (used by select_target)
    assert rr._exp_prior("read_my_posts")(target) < 0       # this kind now deprioritized


def test_select_target_uses_runtime_experience(monkeypatch):
    from app.browser import runtime_router as rr
    from app.browser import visual_element_locator as vel

    monkeypatch.setitem(rr._OBS, "page_type", "profile")
    monkeypatch.setitem(rr._OBS, "capture", {"image_size": (1000, 600)})
    avatar = {"id": "a", "role": "avatar", "confidence": 0.9, "bounds": [900, 10, 950, 40]}
    other = {"id": "e", "role": "expand_control", "confidence": 0.9, "bounds": [400, 300, 450, 330]}
    rr._exp_record("g", avatar, "no_effect")                 # avatar failed before
    chosen = vel.select_target([avatar, other], experience=rr._exp_prior("g"))
    assert chosen["id"] == "e"                               # experience steered away from avatar


# ── WIRE 2: _with_conv forces zh-Hant + a short voice summary ────────────────
def test_force_zh_hant_wiring(monkeypatch):
    from app.agent import router

    monkeypatch.setattr(router, "_zh_translator", lambda: (lambda s: "這是你的頁面嗎？"))
    env = {"display_text": "Is this your Facebook page?",
           "content_blocks": [{"type": "paragraph", "body": "Here is the screenshot."}]}
    router._force_zh_hant(env)
    assert env["display_text"] == "這是你的頁面嗎？"          # English reply translated
    assert "Here is" not in (env["content_blocks"][0].get("body") or "")  # block translated too


def test_with_conv_voice_is_short_summary_for_card(monkeypatch):
    from app.agent import progress, router

    env = {"status": progress.DONE,
           "friendly_message": "我已經讀完你的貼文，整理出你的發文風格。" + "詳細內容很多。" * 30,
           "content_block": {"type": "style_analysis", "title": "你的發文風格分析",
                             "body": "風格細節" * 50, "editable": False}}
    out = router._with_conv(env, "conv_sn")
    spk = out.get("speakable_text") or ""
    assert spk and len(spk) < len(out.get("display_text") or "x" * 9999)  # not the whole text
    assert "畫面" in spk                                      # points to the screen


# ── WIRE 4 (S3): both geometry call sites share ONE mapping source ──────────
def test_geometry_single_source_both_sites_agree(monkeypatch):
    from app.browser import runtime_router as rr
    from app.browser.vision import geometry
    from app.tools import style

    cap = {"origin": (1000, 500), "size": (800, 600), "image_size": (800, 600)}
    expect = geometry.map_point([50, 60], cap)          # the single source of truth
    assert expect == (1050, 560)
    assert style._to_screen_point([50, 60], capture=cap) == expect   # style delegates
    monkeypatch.setitem(rr._OBS, "capture", cap)
    assert rr._screen_point([50, 60]) == expect                      # runtime delegates
    assert rr._screen_point({"bounds": [40, 40, 60, 80]}) == expect  # target center too
    assert geometry.map_point([7, 8], {}) == (7, 8)                  # identity when no geometry


# ── WIRE 5 (S4): _OBS is the explicit ObservationState type, dict-compatible ─
def test_obs_is_explicit_type_with_dict_compat():
    from app.browser import runtime_router as rr
    from app.browser.vision.observation_state import ObservationState

    assert isinstance(rr._OBS, ObservationState) and isinstance(rr._OBS, dict)
    # all the access styles the codebase + tests rely on still work
    o = ObservationState()
    assert o["revision"] == 0 and o.get("page_type") == "" and o["targets"] == []
    o["page_type"] = "profile"          # setitem (test seam)
    o.update(revision=2)                # dict.update (test seam)
    o.record(targets=[{"id": "a"}])     # explicit named write
    assert o.get("page_type") == "profile" and o["revision"] == 2 and o["targets"] == [{"id": "a"}]


# ── WIRE 3: style read path injects the user's saved rules into the prompt ───
def test_style_path_injects_user_rules(monkeypatch, tmp_path):
    from app.agent import user_rules
    from app.browser import vision_text_reader as vtr
    from app.tools import style

    user_rules.set_rules("我的名字是王小明，只有我名字下的才是我的貼文")
    seen = {}

    def fake_vision(b64, mime, prompt):
        seen["prompt"] = prompt
        return '{"posts":[{"text":"我的貼文","authored_by_user":true,"truncated":false}]}'

    shot = tmp_path / "s.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n")
    # a vision provider must look available, else read_posts honestly returns early
    monkeypatch.setattr(vtr.vision_observer, "available",
                        lambda: {"available": True, "provider": "gemini", "reason": "ok"})
    monkeypatch.setattr(vtr.vision_observer, "_vision_call", fake_vision)
    monkeypatch.setattr(style, "_capture_screen", lambda: str(shot))
    style._screen_post_reader(3)()                            # the live reader path
    assert "王小明" in seen["prompt"]                         # saved rule reached vision
    user_rules.set_rules("")
