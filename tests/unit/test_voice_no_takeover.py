"""任務進行中的語音插話不再自動接管重跑(使用者實測:同一句被聽成多種、每種都取消重跑→迴圈)。
語音只認明確的停/取消;打字才允許接管。"""
from __future__ import annotations

from app.agent import cancellation
from app.agent import interrupt_controller as IC


def test_voice_midtask_non_stop_does_not_takeover(monkeypatch):
    monkeypatch.setattr(cancellation, "status", lambda c: {"state": cancellation.RUNNING})
    r = IC.handle("c1", "幫我開啟來", modality="voice", allow_new_task=False)
    assert r["is_interrupt"] is False        # 不是中斷
    assert r["needs_followup_turn"] is False  # 不接管、不重跑
    assert r["task_running"] is True          # 球端會顯示「我先做完這件,想停說停」


def test_voice_stop_still_cancels(monkeypatch):
    monkeypatch.setattr(cancellation, "status", lambda c: {"state": cancellation.RUNNING})
    monkeypatch.setattr(cancellation, "request_cancel", lambda c: None)
    monkeypatch.setattr(cancellation, "note_interrupt", lambda c, t: None)
    r = IC.handle("c1", "停", modality="voice", allow_new_task=False)
    assert r["is_interrupt"] is True and r["handled"] is True   # 明確喊停 → 照樣停


def test_typed_new_command_can_still_takeover(monkeypatch):
    monkeypatch.setattr(cancellation, "status", lambda c: {"state": cancellation.RUNNING})
    monkeypatch.setattr(cancellation, "request_cancel", lambda c: None)
    monkeypatch.setattr(cancellation, "note_interrupt", lambda c, t: None)
    r = IC.handle("c1", "幫我開啟記事本並打字", modality="text", allow_new_task=True)
    assert r["needs_followup_turn"] is True    # 打字的新指令仍可接管
