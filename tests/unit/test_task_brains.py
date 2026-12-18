"""Jobs to the AI the owner chose for them (2026-11-09): code to Claude, pictures to GPT,
everything else on the owner's brain; a failed company rests and its job goes back.
These are the API choices (the setting maps a job to "claude" / "openai"); the web
chats, now the default, are in test_task_brains_web.py."""

from __future__ import annotations

import pytest

from app.agent import task_brains

pytestmark = pytest.mark.task_brains_live


@pytest.fixture
def keys(monkeypatch):
    have = {"claude": True, "openai": True}
    monkeypatch.setattr(task_brains, "_has_key", lambda p: have.get(p, False))
    monkeypatch.setattr(task_brains, "_map", lambda: {"code": "claude", "image": "openai"})
    monkeypatch.setattr(task_brains, "_ask_why", lambda provider: "")      # never the network
    task_brains._RESTING.clear()
    yield have
    task_brains._RESTING.clear()


@pytest.mark.parametrize("said", ["幫我寫一個 Python 程式，把資料夾裡的檔案依日期改名",
                                  "寫一段 JavaScript 讓按鈕點了會變色", "這段程式碼哪裡錯了", "幫我寫一個網站"])
def test_code_goes_to_claude(keys, said):
    assert task_brains.provider_for_turn(said) == "claude"


@pytest.mark.parametrize("said", ["幫我查一下今天的新聞", "幫我寫一篇介紹台灣夜市的文章", "明天台北天氣"])
def test_search_and_writing_stay_on_the_owner_s_brain(keys, said):
    assert task_brains.provider_for_turn(said) == ""


def test_no_key_or_a_resting_company_keeps_the_job_home(keys):
    keys["claude"] = False
    assert task_brains.provider_for_turn("幫我寫一個 Python 程式") == ""
    keys["claude"] = True
    task_brains.rest("claude", "credit")
    assert task_brains.provider_for_turn("幫我寫一個 Python 程式") == ""
    assert task_brains.image_provider() == "openai"
    task_brains.rest("openai", "x")
    assert task_brains.image_provider() == ""


def test_the_owner_can_switch_a_job_off(monkeypatch, keys):
    monkeypatch.setattr(task_brains, "_map", lambda: {"code": "", "image": "openai"})
    assert task_brains.provider_for_turn("幫我寫一個 Python 程式") == ""


def test_pictures_go_to_gpt_first_then_gemini(monkeypatch, keys):
    from app.agent.providers import image_gen

    calls = []
    monkeypatch.setattr(image_gen, "_generate_openai",
                        lambda p, **k: calls.append("gpt") or {"ok": False, "error": "openai_http_400"})
    monkeypatch.setattr(image_gen, "_generate_gemini",
                        lambda p, **k: calls.append("gemini") or {"ok": True, "png": b"x"})
    got = image_gen.generate("一隻貓在月亮上")
    assert got["ok"] and calls == ["gpt", "gemini"]
    assert task_brains.image_provider() == ""                     # GPT rests after failing
    calls.clear()
    image_gen.generate("一隻狗")
    assert calls == ["gemini"]


def test_gpt_draws_when_it_can(monkeypatch, keys):
    from app.agent.providers import image_gen

    monkeypatch.setattr(image_gen, "_generate_openai", lambda p, **k: {"ok": True, "png": b"p", "drawn_by": "GPT"})
    monkeypatch.setattr(image_gen, "_generate_gemini", lambda p, **k: pytest.fail("gemini asked"))
    assert image_gen.generate("一隻貓")["drawn_by"] == "GPT"


def test_a_code_turn_claude_cannot_answer_goes_back_to_the_owner_s_brain(monkeypatch, keys):
    from app.agent import router
    from app.agent.providers import select

    class _P:
        def __init__(self, name):
            self.name, self.model = name, name + "-m"

        def build_initial_messages(self, *a, **k):
            return []

    gemini, claude = _P("gemini"), _P("claude")
    monkeypatch.setattr(router, "select_provider", lambda: (gemini, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(select, "build_provider_for", lambda name: (claude, "") if name == "claude" else (None, "x"))
    ran = []

    def _loop(provider, message, **k):
        ran.append(provider.name)
        if provider.name == "claude":
            return {"status": "失敗", "friendly_message": "", "steps": [],
                    "meta": {"reason": "provider_error"}, "context_update": {}}
        return {"status": "已完成", "friendly_message": "這是程式。", "steps": [],
                "meta": {}, "context_update": {}}

    monkeypatch.setattr(router.loop, "run_tool_loop", _loop)
    res = router.handle_chat("幫我寫一個 Python 程式，把資料夾裡的檔案依日期改名", "tb-fallback")
    assert ran[:2] == ["claude", "gemini"]
    assert "Claude" in res["friendly_message"] and "改由 Gemini" in res["friendly_message"] and "這是程式。" in res["friendly_message"]
    assert task_brains.provider_for_turn("幫我寫一個 Python 程式") == ""      # Claude rests


def test_why_a_company_refused_is_said_in_the_owner_s_words(monkeypatch, keys):
    import time

    monkeypatch.setattr(task_brains, "_ask_why", lambda p: '400 {"error":{"message":"Your credit balance is too low"}}')
    assert task_brains.rest("claude", "provider_rejected_request") == task_brains.NO_CREDIT
    assert task_brains._RESTING["claude"] - time.time() > 5 * 3600          # a long rest
    monkeypatch.setattr(task_brains, "_ask_why", lambda p: "401 invalid x-api-key")
    assert task_brains.rest("openai", "x") == task_brains.BAD_KEY
    monkeypatch.setattr(task_brains, "_ask_why", lambda p: "")
    assert task_brains.rest("openai", "openai_http_503") == ""
    assert task_brains.why_refused("openai", "openai_http_429:insufficient_quota") == task_brains.NO_CREDIT
