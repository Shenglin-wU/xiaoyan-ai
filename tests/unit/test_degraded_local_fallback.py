"""賈維斯化 §五: degraded-mode risk classification + 3-tier fallback decision."""

from __future__ import annotations

from app.agent import degraded_mode as dm


def test_risk_classification():
    assert dm.classify_risk("幫我打開 YouTube 播放一首搖滾樂") == dm.LOW_RISK_LOCAL
    assert dm.classify_risk("幫我在 FB 發布這篇") == dm.EXTERNAL_COMMIT
    assert dm.classify_risk("把這個檔案刪除") == dm.DESTRUCTIVE
    assert dm.classify_risk("幫我分析這份合約的風險") == dm.SEMANTIC


def test_ai_up_uses_planner():
    d = dm.decide(ai_available=True, text="幫我刪除檔案")
    assert d["mode"] == "ai_planner" and d["allow"] is True


def test_ai_down_low_risk_local_fallback():
    d = dm.decide(ai_available=False, text="幫我打開 YouTube 播放一首搖滾樂")
    assert d["mode"] == "local_fallback" and d["allow"] is True and d["template"] == "play_media"


def test_ai_down_external_stops():
    d = dm.decide(ai_available=False, text="幫我在 FB 發布這篇")
    assert d["mode"] == "stop_confirm" and d["allow"] is False and d["risk"] == dm.EXTERNAL_COMMIT


def test_ai_down_destructive_stops():
    d = dm.decide(ai_available=False, text="幫我刪除這個資料夾")
    assert d["mode"] == "stop_confirm" and d["allow"] is False and d["risk"] == dm.DESTRUCTIVE


def test_ai_down_semantic_stops():
    d = dm.decide(ai_available=False, text="幫我分析這份合約")
    assert d["mode"] == "stop_confirm" and d["allow"] is False
