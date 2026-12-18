"""Hybrid auto brain selection (Flash vs Pro) — invisible to users, tunable by the dev.

End users never choose: simple tasks (查/找/播/開…) auto-run on Flash, writing/analysis
(寫/分析/規劃…) on Pro, ambiguous → biased Flash. The dev sees every decision (log + trace)
and edits the keyword rules. Locks: keyword rules (Pro wins ties), force phrases, locked
modes, the ambiguous→Flash bias, Flash thinking-off, and the per-turn build.
"""

from __future__ import annotations

from app.agent import brain_selector as bs
from app.agent.providers.gemini import GeminiAgentProvider
from app.db import database

FAST, PRO = bs.FAST, bs.REASONING


# ── keyword rules: clear HIGH-FREQ tasks decided instantly (放/開/看 now delegated) ──
def test_simple_tasks_go_flash():
    for msg in ["明天楊梅會下雨嗎", "放周杰倫的歌", "查台積電股價",
                "幫我找附近的拉麵店", "看一下今天新聞", "播一首音樂"]:
        d = bs.decide(msg, mode="auto")
        assert d["tier"] == FAST, (msg, d)
        assert d["source"] == "rule" and d["reason"]


def test_thinking_tasks_go_pro():
    # 比較/報告(單獨) now delegated to classify; these still hit kept Pro shortcuts.
    for msg in ["幫我寫一篇產品文案", "分析這份財報", "規劃三天兩夜行程",
                "幫我整理報告", "幫我寫程式", "設計一張海報"]:
        d = bs.decide(msg, mode="auto")
        assert d["tier"] == PRO, (msg, d)
        assert d["source"] == "rule"


def test_pro_wins_when_both_present():
    # 「寫一篇查天氣的報告」 has both 查 (flash) and 寫/報告 (pro) — writing dominates
    d = bs.decide("幫我寫一篇查天氣資料的分析報告", mode="auto")
    assert d["tier"] == PRO


# ── side-effect tasks justify Pro (reliable honest verification, weak model confabulates) ──
def test_clearly_complex_flags_side_effect_intents():
    for intent in ("delete_files", "save_result", "organize",
                   "publish_content", "schedule_content"):
        assert bs._clearly_complex({"intent": intent}) is True, intent
    # pure-query / open intents are NOT escalated here (stay Flash for speed + cost)
    for intent in ("open_app", "open_url", "research", "chat_or_unknown", ""):
        assert bs._clearly_complex({"intent": intent}) is False, intent


def test_decision_creative_and_financial_tasks_use_reasoning_tier():
    for message in ("幫我評估值不值得換工作", "幫我想三個朗朗上口的品牌名稱",
                    "你覺得現在這個時機適合進場買股票嗎"):
        decision = bs.decide(message, mode="auto")
        assert decision["tier"] == PRO, (message, decision)
        assert decision["source"] == "classifier"


# ── ambiguous → biased Flash (daily is mostly simple + cheaper) ──────────────
def test_ambiguous_biases_flash():
    d = bs.decide("嗨你好呀", mode="auto")
    assert d["tier"] == FAST
    assert d["source"] in ("bias", "classifier")


# ── per-turn force phrase (single-question takeover, even when locked) ───────
def test_force_pro_phrase():
    d = bs.decide("這題用 Pro 重講", mode="auto")
    assert d["tier"] == PRO and d["source"] == "forced"


def test_force_flash_phrase_overrides_lock():
    d = bs.decide("用 Flash 就好", mode="pro")     # locked Pro, but user forces Flash this turn
    assert d["tier"] == FAST and d["source"] == "forced"


# ── locked modes (developer knob; users stay on auto) ────────────────────────
def test_locked_flash_and_pro():
    assert bs.decide("幫我寫文案", mode="flash")["tier"] == FAST   # lock beats the rule
    assert bs.decide("查天氣", mode="pro")["tier"] == PRO
    assert bs.decide("查天氣", mode="flash")["source"] == "locked"


# ── editable rules (dev tunes; user-invisible upgrade) ───────────────────────
def test_rules_are_editable():
    database.set_setting("brain_rules",
                         {"flash": ["查"], "pro": ["寫", "翻譯長文"]})
    try:
        assert bs.decide("幫我翻譯長文這份合約", mode="auto")["tier"] == PRO   # new keyword took effect
    finally:
        database.set_setting("brain_rules", None)


# ── Flash gets the speed win (thinking off); Pro keeps thinking ──────────────
def test_flash_disables_thinking():
    cfg = GeminiAgentProvider("k", "gemini-2.5-flash")._generation_config(with_thinking=True)
    assert cfg["thinkingConfig"]["thinkingBudget"] == 0


def test_pro_keeps_thinking():
    cfg = GeminiAgentProvider("k", "gemini-2.5-pro")._generation_config(with_thinking=True)
    assert cfg["thinkingConfig"]["thinkingBudget"] == GeminiAgentProvider.THINKING_BUDGET


# ── default mode is auto (hands-off product) ─────────────────────────────────
def test_default_mode_is_auto():
    from app.providers import provider_config
    database.set_setting("brain_mode", None)
    assert provider_config.brain_mode() == "auto"


# ── tier → concrete model, and the per-turn apply (sets model + dev trace) ───
def test_resolve_model_maps_tier_to_gemini():
    database.set_setting("ai_model", None)
    assert bs.resolve_model("gemini", {"tier": FAST}) == "gemini-3.5-flash"
    assert bs.resolve_model("gemini", {"tier": PRO}) == "gemini-3.8-flash"


def test_explicit_ai_model_pin_overrides(monkeypatch):
    database.set_setting("ai_model", "gemini-custom-x")
    try:
        assert bs.resolve_model("gemini", {"tier": FAST}) == "gemini-custom-x"
    finally:
        database.set_setting("ai_model", None)


def test_apply_brain_sets_model_and_logs():
    from app.agent import router
    database.set_setting("ai_provider", "gemini")
    database.set_setting("ai_model", None)
    database.set_setting("brain_mode", "auto")

    class _Gem:
        name = "gemini"
        model = "gemini-2.5-pro"

    p = _Gem()
    brain = router._apply_brain(p, "明天楊梅會下雨嗎")    # simple → Flash
    assert brain["tier"] == FAST and brain["model"] == "gemini-3.5-flash"
    assert p.model == "gemini-3.5-flash"                  # provider switched for this turn
    assert brain["source"] == "rule" and brain["reason"]

    p2 = _Gem()
    brain2 = router._apply_brain(p2, "幫我寫一篇行銷文案")  # writing → Pro
    assert brain2["tier"] == PRO and p2.model == "gemini-3.8-flash"


def test_client_fast_mode_prefers_flash_unless_user_forces_pro():
    from app.agent import router
    database.set_setting("ai_model", None)
    database.set_setting("brain_mode", "auto")

    class _Gem:
        name = "gemini"
        model = "gemini-3.1-pro-preview"

    p = _Gem()
    brain = router._apply_brain(p, "撟急?撖思?蝭??瑟?獢?", client_mode="fast")
    assert brain["tier"] == FAST and p.model == "gemini-3.5-flash"

    p2 = _Gem()
    brain2 = router._apply_brain(p2, "用 Pro 撟急?撖思?蝭??瑟?獢?", client_mode="fast")
    assert brain2["tier"] == PRO and p2.model == "gemini-3.1-pro-preview"


def test_apply_brain_safe_for_fake_provider():
    # an unknown-provider fake (used by router tests) must not break or change its model
    from app.agent import router

    class _Fake:
        model = "fake-1"
    p = _Fake()
    brain = router._apply_brain(p, "查天氣")
    assert p.model == "fake-1"          # no real model resolved → left untouched
    assert brain["tier"] == FAST        # decision still computed for the log


def test_asking_for_pro_by_name_gets_pro():
    """The reasoning tier is now a Flash model; 「用 Pro」 or a Pro lock still means Pro."""
    from app.agent import model_router as mr

    forced = bs.decide("用 Pro 幫我寫一篇行銷文案")
    locked = bs.decide("幫我寫一篇行銷文案", mode="pro")
    ruled = bs.decide("幫我寫一篇行銷文案")
    quality = mr.select_model("gemini", mr.REASONING, mode=mr.MODE_QUALITY)
    assert bs.resolve_model("gemini", forced) == quality == bs.resolve_model("gemini", locked)
    assert bs.resolve_model("gemini", ruled) == mr.select_model("gemini", mr.REASONING)
