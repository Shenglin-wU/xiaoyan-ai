"""Tone Planner + persona-preference tests (人格 §一/§四/§五/§八/§九).

The persona is decision principles, not a sentence library: these check the
SITUATION → tone DIRECTIVE/metadata mapping, never a fixed reply string."""

from app.agent import persona, tone_planner


def test_low_risk_playful_allows_humor():
    t = tone_planner.plan({"intent": "chat"}, user_text="小言，你今天有沒有偷懶？")
    assert t["risk_level"] == "low"
    assert t["user_mood"] == "playful"
    assert t["humor_suitable"] is True
    # the directive guides HOW to think, it is not a reply
    assert "機智" in t["directive"] or "幽默" in t["directive"]


def test_urgent_suppresses_humor_and_is_terse():
    t = tone_planner.plan({"intent": "research"}, user_text="快一點，我現在很急")
    assert t["user_mood"] == "urgent"
    assert t["humor_suitable"] is False
    assert t["brevity"] == "terse"
    assert "趕時間" in t["directive"] or "精簡" in t["directive"]


def test_high_risk_suppresses_humor():
    t = tone_planner.plan({"content_task_level": "publish_content"},
                          user_text="把這篇發出去")
    assert t["risk_level"] == "high" and t["humor_suitable"] is False
    t2 = tone_planner.plan({"intent": "delete_files"}, user_text="幫我刪掉這些檔案")
    assert t2["risk_level"] == "high" and t2["humor_suitable"] is False


def test_no_forced_humor_when_neutral():
    t = tone_planner.plan({"intent": "research"}, user_text="幫我查一下天氣")
    # neutral + low risk: humour is allowed but NOT required; the directive says so
    assert t["user_mood"] == "neutral"
    assert "不是每次都要有" in t["directive"] or "由你" in t["directive"]


def test_preference_overrides():
    less = tone_planner.plan({"intent": "chat"}, user_text="小言你好",
                             preference={"humor": "off"})
    assert less["humor_suitable"] is False
    direct = tone_planner.plan({"intent": "research"}, user_text="查資料",
                               preference={"directness": "direct"})
    assert direct["brevity"] == "terse"


# --- persona preference learned from explicit commands ---
def test_detect_tone_commands():
    assert persona.detect_tone_command("別鬧了")["humor"] == "less"
    assert persona.detect_tone_command("幽默一點")["humor"] == "more"
    assert persona.detect_tone_command("正式一點")["formality"] == "formal"
    assert persona.detect_tone_command("直接講重點")["directness"] == "direct"
    assert persona.detect_tone_command("幫我查天氣") is None


def test_merge_preference():
    p = persona.merge_preference({"humor": "more"}, {"directness": "direct"})
    assert p["humor"] == "more" and p["directness"] == "direct"
