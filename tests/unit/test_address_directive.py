"""A2: the user's 稱呼 must be used EXACTLY as set — never translated/rewritten.

Bug: with 稱呼 set to 「老闆」, the model (e.g. Gemini) translated it to 「BOSS」.
Root cause: the title was injected with a SOFT hint ("自然地適度帶入") that let the
model reinterpret it. Fix: `persona.address_directive` is a HARD instruction that
pins the exact characters and forbids translation/rewriting. These tests lock that
the injected directive carries the title verbatim + the no-translate rule. (The live
model behaviour is verified on the real machine by the user.)
"""

from __future__ import annotations

from app.agent import persona


def test_directive_contains_title_verbatim_and_no_translate_rule():
    d = persona.address_directive("老闆")
    assert "老闆" in d                      # the exact characters are present
    assert "一字不差" in d                  # exactness is demanded
    assert ("翻譯" in d) and ("改寫" in d)  # translation/rewriting forbidden
    assert "BOSS" in d                       # the concrete anti-example is spelled out


def test_directive_uses_whatever_title_is_set():
    # 設什麼講什麼 — the rule is generic, not hard-coded to 老闆.
    for t in ("主人", "小明", "頭家", "陳總"):
        d = persona.address_directive(t)
        assert t in d
        assert "一字不差" in d


def test_no_title_yields_empty_directive():
    assert persona.address_directive("") == ""
    assert persona.address_directive(None) == ""
    assert persona.address_directive("   ") == ""


def test_address_prefix_uses_raw_characters_not_translated():
    # The deterministic-skill opener path already uses the raw characters verbatim.
    assert persona.address_prefix("老闆") == "老闆，"
    assert persona.address_prefix("") == ""


def test_router_injects_hard_directive_into_context_note():
    # End-to-end at the note-building seam: a set 稱呼 reaches the loop context as the
    # hard directive (verbatim title + no-translate), not a soft "適度帶入" hint.
    from app.agent import router
    from app.db import database

    database.init_db()
    database.set_setting("user_title", "老闆")
    try:
        _u, _ts, note = router._prepare_turn("你好", "c_addr", [])
        assert "老闆" in note and "一字不差" in note
    finally:
        database.set_setting("user_title", "")
