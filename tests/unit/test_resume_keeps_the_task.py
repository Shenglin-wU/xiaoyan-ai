"""A turn resumed after a yes keeps what it was doing (2026-10-16 review).

The resume rebuilt everything from scratch: no task profile, so a confirmed FB upload
ran with no publish gate, and the listed items were re-read from the OLDEST message of
a days-long conversation.
"""

from __future__ import annotations

from app.agent import confirmation, loop


def test_the_saved_confirmation_carries_the_task():
    token = confirmation.save("conv-keep", "gemini", "m", [{"role": "user", "content": "x"}],
                              [{"id": "c1", "name": "browser_upload_image", "arguments": {}}],
                              [], summary="上傳", risk="medium",
                              task={"task_profile": {"intent": "publish", "task_type": "social_post"},
                                    "listed_items": ["社區名稱", "戶別", "備註"]})
    assert token
    pending = confirmation.by_conversation("conv-keep")
    assert pending.task["task_profile"]["task_type"] == "social_post"
    assert pending.task["listed_items"] == ["社區名稱", "戶別", "備註"]


def test_the_resume_hands_the_saved_task_to_the_loop(monkeypatch):
    seen = {}

    def fake_drive(*a, **kw):
        seen.update(task_profile=kw.get("task_profile"), ctx=a[8] if len(a) > 8 else kw.get("ctx"))
        return {"status": "done"}

    monkeypatch.setattr(loop, "_drive", fake_drive)
    pending = confirmation.Pending(
        token_hash="h", conversation_id="conv-keep2", provider_name="scripted", model="m",
        messages=[], pending_calls=[], completed_steps=[], summary="", risk="medium",
        task={"task_profile": {"intent": "publish", "task_type": "social_post"},
              "listed_items": ["家長電話", "備註"]})
    from app.agent.providers.scripted import ScriptedProvider

    loop.resume_with_confirmation(pending, ScriptedProvider([]), approved=True)
    assert seen["task_profile"]["task_type"] == "social_post"
    assert seen["ctx"]["listed_items"] == ["家長電話", "備註"]
