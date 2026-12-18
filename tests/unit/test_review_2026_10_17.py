"""Second review pass, 2026-10-17: files / safety / relay / concurrency."""

from __future__ import annotations

import threading

from app import paths
from app.agent import cancellation, safety


def test_an_outward_pending_call_cannot_be_approved_from_the_phone():
    from app.agent import router

    class P:
        pending_calls = [{"id": "c1", "name": "browser_click", "arguments": {}, "outward": True}]

    assert router._pending_is_outward(P())
    assert "send_message_in_chat_app" in safety.OUTWARD_REASONS
    assert "upload_and_publish" in safety.OUTWARD_REASONS


def test_device_and_loopback_spellings_reach_the_protected_check():
    project = str(paths.PROJECT_ROOT)                       # where this checkout lives, e.g. C:\...\xiaoyan-ai
    tail = "\\" + project[0] + "$" + project[2:] + r"\app\x.py"
    for p in [r"\\[::1]" + tail,
              r"\\127.1" + tail,
              r"\\0--1.ipv6-literal.net" + tail,
              r"\\?\GLOBALROOT\Device\HarddiskVolume99\x",
              r"\\?\Volume{00000000-0000-0000-0000-000000000000}\x",
              r"\\localhost\Users\example\x.txt",
              str(paths.PROJECT_ROOT / "app" / "x.py")]:
        assert safety.is_forbidden_path(p), p


def test_a_trailing_dot_does_not_slip_past_the_file_type_rule():
    assert safety.is_forbidden_path(r"C:\Users\example\Desktop\y.key.")
    assert not safety.is_forbidden_path(r"C:\Users\example\Desktop\ok.txt")


def test_one_turn_finishing_does_not_clear_another_turns_stop():
    cancellation.start("owner-turn")
    cancellation.set_active("owner-turn")
    done = threading.Event()

    def routine():
        cancellation.start("routine-turn")
        cancellation.set_active("routine-turn")
        cancellation.set_active(None)          # the routine finishes
        done.set()

    threading.Thread(target=routine).start()
    done.wait(5)
    cancellation.request_cancel("owner-turn")
    assert cancellation.active() == "owner-turn"
    assert cancellation.active_cancelled(), "the owner's 停 must still be seen"
    cancellation.set_active(None)


def test_a_damaged_undo_journal_falls_back_to_the_last_good_copy(tmp_path, monkeypatch):
    from app.files import undo_journal as uj

    monkeypatch.setattr(uj, "_root", lambda: tmp_path)
    uj._save([{"kind": "move", "n": 1}])
    uj._save([{"kind": "move", "n": 1}, {"kind": "move", "n": 2}])
    (tmp_path / "journal.json").write_text('[{"kind": ', encoding="utf-8")   # cut off mid-write
    assert uj._load() == [{"kind": "move", "n": 1}]
