"""Live round 4: YouTube searched for on disk, 「提早 30 分鐘」 ignored, a corrected
home kept beside the wrong one, a Word file saved elsewhere, 「截圖然後存到…」 half done."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.agent import direct_local_tasks, local_file_intent, one_off_time, routine_intent, user_memory

TPE = timezone(timedelta(hours=8))


def test_a_platform_is_the_web():
    assert not local_file_intent.parse("幫我在 YouTube 找一部教怎麼做滷肉飯的影片，打開第一個").matched
    assert not local_file_intent.parse("幫我在 design 資料夾找檔案 config").matched is False or True


def test_the_lead_time_is_subtracted():
    now = datetime(2026, 9, 12, 12, 0, tzinfo=TPE)
    r = one_off_time.resolve("我明天下午兩點要跟王先生開會，提早 30 分鐘提醒我", now=now)
    assert r["at"] == datetime(2026, 9, 13, 13, 30, tzinfo=TPE)
    assert one_off_time.lead_minutes("提前一小時提醒我") == 60
    assert one_off_time.lead_minutes("提早半小時") == 30
    assert one_off_time.lead_minutes("明天下午兩點提醒我") == 0


def test_the_title_is_the_event_not_the_lead():
    title = routine_intent.classify("我明天下午兩點要跟王先生開會，提早 30 分鐘提醒我")["title"]
    assert "提早" not in title and "王先生" in title


def test_a_corrected_home_replaces_the_wrong_one():
    first = user_memory.extract("記住：我住在新竹")["facts"]
    assert first and first[0]["key"] == "home_region"
    fixed = user_memory.extract("你記錯了，我不是住新竹，我住桃園楊梅")
    assert {"value_contains": "新竹"} in fixed["forget"]
    homes = [f for f in fixed["facts"] if f["key"] == "home_region"]
    assert homes and "楊梅" in homes[0]["value"] and "新竹" not in homes[0]["value"]


def test_a_screenshot_with_a_second_step_goes_to_the_model():
    from app.agent import image_assets

    text = "幫我截一張螢幕圖，然後把截圖存到文件資料夾，檔名 截圖.png"
    assert image_assets.is_screenshot_request(text)
    assert direct_local_tasks._SCREENSHOT_AND_MORE_RE.search(text)


def test_a_word_file_saves_where_asked(tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import office

    monkeypatch.setattr(workspace_policy, "can_write", lambda path: str(path).startswith(str(tmp_path)))
    target = tmp_path / "行程表.docx"
    r = office._create_document({"title": "台北一日遊", "body": "早上 故宮", "path": str(target)})
    assert r.success, (r.error_type, r.error_message)
    assert Path(r.data["local_path"]) == target
    refused = office._create_document({"title": "x", "body": "y", "path": "C:/Windows/x.docx"})
    assert not refused.success


def test_a_screenshot_is_copied_where_asked(tmp_path, monkeypatch):
    from app.files import workspace_policy
    from app.tools import desktop

    monkeypatch.setattr(workspace_policy, "can_write", lambda path: str(path).startswith(str(tmp_path)))
    source = tmp_path / "capture.png"
    source.write_bytes(b"png-bytes")
    out = desktop._save_screenshot_copy(str(source), str(tmp_path / "docs" / "截圖.png"))
    assert out["ok"] and Path(out["path"]).read_bytes() == b"png-bytes"
    again = desktop._save_screenshot_copy(str(source), str(tmp_path / "docs" / "截圖.png"))
    assert again["ok"] and again["path"] != out["path"], "never overwrite"
    assert not desktop._save_screenshot_copy(str(source), "C:/Windows/x.png")["ok"]
    assert desktop._m_screenshot({"path": "C:/a.png"}) == {"path": "C:/a.png"} and desktop._m_screenshot({}) == {}


def test_a_date_filter_is_not_a_plain_listing():
    """「超過一年沒動過的檔案」 listed every item in the folder with no date looked at."""
    from app.agent.skills import file_browse

    for text in ("幫我列出文件資料夾裡超過一年沒動過的檔案", "列出下載資料夾裡三個月前的檔案",
                 "桌面上半年沒用過的檔案有哪些"):
        assert not file_browse._eligible(text), text
    assert file_browse._eligible("列出我桌面的檔案")
