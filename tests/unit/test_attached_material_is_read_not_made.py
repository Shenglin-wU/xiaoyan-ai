"""「你看到什麼」 + a circled screen area came back as a NEW picture named after the upload."""
from __future__ import annotations

from app.agent import attachments, task_complexity

UPLOAD = r"C:\Users\me\uploads\97fbcceebedf_圈選畫面_20260917_183656.png"
ORB_NOTE = ("你看到什麼\n\n（我圈選了以下畫面，請你用工具讀取這張圖片來回答：\n"
            f"- 97fbcceebedf_圈選畫面_20260917_183656.png（圖片，路徑：{UPLOAD}））")
WEB_NOTE = ("幫我摘要\n\n（我上傳了以下檔案，請你用工具讀取／處理它們：\n"
            + r"- 合約.pdf（檔案，路徑：C:\u\合約.pdf）" + "\n"
            + r"- 圖.png（圖片，路徑：C:\u\圖.png））")


def test_the_note_is_separated_from_what_was_said():
    said, files = attachments.split(ORB_NOTE)
    assert said == "你看到什麼"
    assert files == [{"name": "97fbcceebedf_圈選畫面_20260917_183656.png", "kind": "image",
                      "path": UPLOAD}]
    said, files = attachments.split(WEB_NOTE)
    assert said == "幫我摘要" and [f["kind"] for f in files] == ["file", "image"]
    assert attachments.split("幫我畫一張貓的圖片") == ("幫我畫一張貓的圖片", [])


def test_an_attached_turn_goes_to_the_loop():
    decision = task_complexity.classify(ORB_NOTE)
    assert decision.owner == "agent_loop" and decision.reason == "attached_material"


def test_no_skill_and_no_image_generation_claims_it():
    from app.agent import router

    assert router._task_skill_eligible("social_image_asset", ORB_NOTE, None, None) is False


def test_the_loop_is_told_to_read_it():
    note = attachments.loop_note(ORB_NOTE)
    assert "read_image" in note and "不要另外生成圖片" in note
    assert UPLOAD in note


def test_the_router_never_generates_or_short_cuts_it(monkeypatch):
    from app.agent import router

    def boom(*a, **k):
        raise AssertionError("an attached turn was claimed by a shortcut")

    monkeypatch.setattr(router.image_assets, "create_social_image", boom)
    monkeypatch.setattr(router.direct_local_tasks, "maybe_handle", boom)
    monkeypatch.setattr(router, "_dispatch_skill", boom)
    env = router.handle_chat(ORB_NOTE, conversation_id="attach-test")
    assert env.get("meta", {}).get("reason") != "local_image_generation"
