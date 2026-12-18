"""Unit tests for the Response Composer + Persona (§12, §13, §15)."""

from app.agent import progress
from app.agent import response_composer as rc
from app.agent.persona import Persona


def test_sanitize_strips_jargon_and_tool_names():
    s = rc.sanitize("已呼叫 browser_snapshot 取得 ref 與 revision，Playwright 回傳 JSON")
    for bad in ("browser_snapshot", "ref", "revision", "Playwright", "JSON"):
        assert bad not in s


def test_done_produces_display_and_speakable():
    env = {"status": progress.DONE,
           "friendly_message": "查到了。中正路周邊近期有十二筆相關成交紀錄，"
                               "詳細價格與來源整理在 https://example.com/data 上。",
           "steps": [{"success": True, "summary": "已整理資料"}]}
    out = rc.compose(env)
    assert out["display_text"]
    assert out["speakable_text"]
    # speakable must not carry the URL
    assert "http" not in out["speakable_text"]
    # speakable is short
    assert out["speakable_text"].count("。") <= 4


def test_model_reply_is_used_verbatim_not_rewritten():
    # 人格 §九: the model's own reply IS the persona's voice — the composer must NOT
    # rewrite it into a template, and never reflexively says 換個說法.
    env = {"status": progress.PARTIAL,
           "friendly_message": "我已經找到縣市欄位，但那個下拉選單一時沒讓我選成，我換個方式再試。",
           "steps": [{"success": True, "summary": "已找到縣市欄位"},
                     {"success": False, "error_type": "wrong_interaction_type", "summary": ""}]}
    out = rc.compose(env)
    assert "縣市欄位" in out["display_text"]          # the model's words survive
    assert "換個說法" not in out["display_text"]


def test_empty_model_text_falls_back_minimally_not_to_a_template():
    # When the model produced NO text, only a short honest fallback is used.
    env = {"status": progress.FAILED, "friendly_message": "",
           "steps": [{"success": False, "error_type": "wrong_interaction_type", "summary": ""}]}
    out = rc.compose(env)
    assert out["display_text"]  # a short honest line, not a blank
    assert "換個說法" not in out["display_text"]


def test_tone_metadata_attached_and_humor_suppressed_on_risk():
    env = {"status": progress.PARTIAL, "friendly_message": "尚未確認發布成功。", "steps": []}
    out = rc.compose(env, understanding={"original_text": "把這篇發出去",
                                         "content_task_level": "publish_content"})
    tm = out["tone_metadata"]
    assert tm["risk_level"] == "high" and tm["humor_suitable"] is False


def test_waiting_confirmation_speakable_is_a_question():
    env = {"status": progress.WAITING_CONFIRMATION,
           "friendly_message": "這個操作需要你的確認後我才會執行。", "steps": []}
    out = rc.compose(env)
    assert "確認" in out["speakable_text"]


def test_persona_verbosity_controls_sentence_budget():
    assert Persona(verbosity="簡潔").max_sentences == 2
    assert Persona(verbosity="詳細").max_sentences == 8


def test_no_jargon_leaks_in_failure():
    env = {"status": progress.FAILED,
           "friendly_message": "stale_element_ref on browser_click",
           "steps": [{"success": False, "error_type": "stale_element_ref", "summary": ""}]}
    out = rc.compose(env)
    for bad in ("stale_element_ref", "browser_click", "locator", "ref"):
        assert bad not in out["display_text"]
