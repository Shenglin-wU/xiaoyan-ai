"""Putting a video on a platform through the owner's own Chrome.

「把剛剛那支影片上傳到 YouTube」 named no publish word, so none of the publish chain ran;
「設成不公開」 read 公開 as a publish order. The owner's request now authorises handing
the file to that site's picker (one question fewer), making it visible still asks, and
the task is only done when the file reached the platform AND the publication is seen.
"""

from __future__ import annotations

import pytest

from app.agent import completion_gate, publish_intent, safety, understanding, upload_task


@pytest.mark.parametrize("text, platform", [
    ("幫我把剛剛那支影片上傳到 YouTube", "youtube"),
    ("把 talk_test.mp4 上傳到抖音", "tiktok"),
    ("幫我把影片上傳到臉書粉專", "facebook"),
    ("影片傳到 IG", "instagram"),
])
def test_an_upload_to_a_platform_is_an_upload_task(text, platform):
    r = publish_intent.classify(text)
    assert r["intent"] == "upload_media"
    assert r["target_platform"] == platform
    assert r["requested_actions"] == ["upload_file", "publish", "verify_publication"]


@pytest.mark.parametrize("text", [
    "怎麼把影片上傳到 YouTube？",      # how-to
    "把影片設成不公開",                 # an audience setting, not a publish
    "上傳到雲端硬碟",                   # no platform
])
def test_questions_and_settings_are_not_uploads(text):
    r = publish_intent.classify(text)
    assert r["intent"] != "upload_media"
    assert not r.get("publish_authorized")


def test_the_audience_is_heard():
    assert publish_intent.classify("把這支影片上傳到 YouTube，設成不公開")["visibility"] == "unlisted"
    assert publish_intent.classify("上傳到 YouTube 設私人")["visibility"] == "private"
    assert publish_intent.classify("上傳到 YouTube 公開")["visibility"] == "public"
    assert publish_intent.classify("上傳到 YouTube")["visibility"] == ""


def test_a_time_makes_it_a_scheduled_upload():
    r = publish_intent.classify("明天晚上八點把影片上傳到 YouTube")
    assert r["level"] == publish_intent.SCHEDULE
    assert r["requested_actions"][0] == "upload_file"


def test_one_question_before_the_file_leaves_and_it_covers_the_publish():
    ctx = upload_task.question_context("youtube", "")
    up = safety.evaluate("browser_upload_file", {"local_path": "C:/x/成品.mp4"}, declared_risk="medium",
                         upload_task=ctx)
    assert up["requires_confirmation"] and up["covers_publish"]
    assert "成品.mp4" in up["summary"] and "YouTube" in up["summary"] and "私人" in up["summary"]
    plain = safety.evaluate("browser_upload_file", {"local_path": "x.mp4"}, declared_risk="medium")
    assert plain["requires_confirmation"] and not plain.get("covers_publish")
    commit = safety.evaluate("browser_commit_action", {}, upload_task=ctx)
    assert commit["requires_confirmation"]          # no yes yet: going public still asks
    again = safety.evaluate("browser_upload_file", {"local_path": "C:/x/成品.mp4"}, declared_risk="medium",
                            upload_task={**ctx, "approved": True})
    assert not again["requires_confirmation"]       # the picker opened after the yes: not asked twice


def test_a_yes_to_the_upload_question_authorises_that_publish():
    from app.agent import confirmation, loop

    stamped = confirmation.Pending(token_hash="t", conversation_id="c", provider_name="p", model="m",
                                   messages=[], pending_calls=[
                                       {"id": "1", "name": "browser_upload_file", "arguments": {},
                                        "covers_publish": True, "upload_task": {"platform": "youtube"}}])
    assert loop._approved_upload(stamped) == {"platform": "youtube"}
    plain = confirmation.Pending(token_hash="t", conversation_id="c", provider_name="p", model="m",
                                 messages=[], pending_calls=[
                                     {"id": "1", "name": "browser_upload_file", "arguments": {}}])
    assert loop._approved_upload(plain) is None


def test_done_only_when_uploaded_and_published():
    actions = ["upload_file", "publish", "verify_publication"]
    g = completion_gate.evaluate(actions, {})
    assert not g["goal_completed"] and g["next_action"] == "upload_file"
    g = completion_gate.evaluate(actions, {"file_uploaded": True})
    assert g["next_action"] == "request_confirmation"
    g = completion_gate.evaluate(actions, {"file_uploaded": True, "publish_authorized": True,
                                           "publish_action_executed": True,
                                           "publication_verified": True})
    assert g["goal_completed"]


def test_the_task_profile_carries_the_upload_authorisation():
    from app.agent import router

    u = understanding.understand("把這支影片上傳到 YouTube，設成不公開", {})
    prof = router._task_profile(u)
    assert prof["upload_task"]["platform"] == "youtube"
    assert "不公開" in prof["upload_task"]["audience"]
    assert prof["publish_authorized"] is False      # asked once, at the upload
    assert prof["publish_visibility"] == "unlisted"


def test_the_note_names_the_latest_video(monkeypatch, tmp_path):
    film = tmp_path / "成品.mp4"
    film.write_bytes(b"0")
    monkeypatch.setattr(upload_task, "latest_made_video", lambda: str(film))
    u = understanding.understand("把剛剛那支影片上傳到 YouTube", {})
    text = upload_task.note(u)
    assert str(film) in text and "studio.youtube.com" in text
    assert "私人" in text                          # no audience said: the safest one
    assert upload_task.note(understanding.understand("今天天氣如何", {})) == ""


def test_the_latest_video_is_one_that_still_exists(monkeypatch, tmp_path):
    from app.artifacts import store
    from app.media import edit_history

    old = tmp_path / "舊.mp4"
    old.write_bytes(b"0")
    new = tmp_path / "新.mp4"
    new.write_bytes(b"0")
    import os
    os.utime(old, (1, 1))
    monkeypatch.setattr(store, "_load_for_read", lambda: {
        "a": {"mime_type": "video/mp4", "local_path": str(old)},
        "b": {"mime_type": "video/mp4", "local_path": str(tmp_path / "已刪除.mp4")}})
    monkeypatch.setattr(edit_history, "load", lambda: [{"output": str(new)}])
    assert upload_task.latest_made_video() == str(new)
    monkeypatch.setattr(edit_history, "load", lambda: [])
    monkeypatch.setattr(store, "_load_for_read", lambda: {})
    assert upload_task.latest_made_video() == ""


def test_a_pointing_word_with_no_video_is_asked_about(monkeypatch):
    monkeypatch.setattr(upload_task, "latest_made_video", lambda: "")
    u = understanding.understand("把剛剛那支影片上傳到 YouTube", {})
    assert upload_task.which_video_question("把剛剛那支影片上傳到 YouTube", u) == upload_task.WHICH_VIDEO
    # A description or a file name is something to look for, not something to ask about.
    for said in ("把台南那支影片上傳到 YouTube", "把 talk_test.mp4 上傳到 YouTube"):
        assert upload_task.which_video_question(said, understanding.understand(said, {})) == ""
    monkeypatch.setattr(upload_task, "latest_made_video", lambda: "C:/x/成品.mp4")
    assert upload_task.which_video_question("把剛剛那支影片上傳到 YouTube", u) == ""


def test_the_answer_to_which_video_carries_the_upload_on():
    history = [{"role": "user", "content": "把剛剛那支影片上傳到 YouTube"},
               {"role": "assistant", "content": upload_task.WHICH_VIDEO}]
    merged = upload_task.continue_after_file_answer(history, "桌面的 旅行.mp4")
    assert "上傳到 YouTube" in merged and "旅行.mp4" in merged
    assert publish_intent.classify(merged)["intent"] == "upload_media"
    assert upload_task.continue_after_file_answer(history, "算了") == ""
    other = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "好的"}]
    assert upload_task.continue_after_file_answer(other, "旅行.mp4") == ""
    # A different file than the one offered is the same upload, not a new request.
    offered = [{"role": "user", "content": "把剛剛那支影片上傳到 YouTube"},
               {"role": "assistant", "content": "我要做這件事，需要你確認：把「a.mp4」上傳到 YouTube…"}]
    assert "上傳到 YouTube" in upload_task.continue_after_file_answer(offered, "uploads 裡的 操作示範.mp4")
    # A message that is itself an upload stands on its own.
    assert upload_task.continue_after_file_answer(offered, "把 b.mp4 上傳到抖音") == ""
