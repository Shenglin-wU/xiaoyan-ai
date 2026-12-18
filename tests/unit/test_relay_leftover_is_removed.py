"""「那你幫我把它刪除」 (installed log, 2026-11-19).

The security check flagged C:\\Users\\…\\AppData\\Local\\BrightData - a network-relay
program's leftover folder - and the owner asked for it to be removed. AppData is never a
folder 小言 may work in, so nothing could remove it, the model did not even try, and the
reply sent the owner to Win+R / %localappdata% / Shift+Delete. Such a folder - lying
directly in the owner's own AppData and named like a program the check flags - may now be
moved to the Recycle Bin, asked first; everything else there stays out."""
from __future__ import annotations

import os

import pytest

from app.agent import completion_claim, safety
from app.system import security_audit
from app.tools import files as file_tools
from app.files import service


@pytest.fixture()
def appdata(tmp_path, monkeypatch):
    local, roaming = tmp_path / "Local", tmp_path / "Roaming"
    local.mkdir()
    roaming.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setenv("APPDATA", str(roaming))
    return local, roaming


def test_only_a_relay_folder_lying_directly_in_appdata_is_a_leftover(appdata, tmp_path):
    local, roaming = appdata
    (local / "BrightData").mkdir()
    (roaming / "Honeygain").mkdir()
    (local / "Google" / "Chrome").mkdir(parents=True)
    (local / "Tools" / "BrightData").mkdir(parents=True)
    (tmp_path / "ProgramData" / "BrightData").mkdir(parents=True)
    (local / "brightdata.txt").write_text("x")

    assert security_audit.relay_leftover(str(local / "BrightData")) == "BrightData"
    assert security_audit.relay_leftover(str(roaming / "Honeygain")) == "Honeygain"
    assert security_audit.relay_leftover(str(local / "Google")) == ""              # not a relay
    assert security_audit.relay_leftover(str(local / "Tools" / "BrightData")) == ""  # deeper
    assert security_audit.relay_leftover(str(tmp_path / "ProgramData" / "BrightData")) == ""
    assert security_audit.relay_leftover(str(local / "brightdata.txt")) == ""     # not a folder
    assert security_audit.relay_leftover(str(local / "Missing")) == ""


def test_removing_it_is_asked_and_everything_else_in_appdata_still_refused(appdata, tmp_path):
    local, _ = appdata
    (local / "BrightData").mkdir()
    (local / "Google").mkdir()
    roots = [str(tmp_path / "Desktop")]

    v = safety.evaluate("file_move_to_recycle_bin", {"path": str(local / "BrightData")}, allowed_roots=roots)
    assert v["allow"] is True and v["requires_confirmation"] is True and v["risk"] == "high"
    assert v["reason"] == "remove_relay_leftover" and "BrightData" in v["summary"]

    other = safety.evaluate("file_move_to_recycle_bin", {"path": str(local / "Google")}, allowed_roots=roots)
    assert other["allow"] is False
    moved = safety.evaluate("file_move", {"src": str(local / "BrightData"), "dst": str(tmp_path / "x")},
                            allowed_roots=roots)
    assert moved["allow"] is False or moved.get("reason") != "remove_relay_leftover"


def test_the_tool_takes_the_leftover_and_nothing_else_outside(appdata, monkeypatch):
    local, _ = appdata
    (local / "BrightData").mkdir()
    (local / "Google").mkdir()
    taken = []

    def recycle(path):
        taken.append(path)
        return type("Op", (), {"ok": True})()

    monkeypatch.setattr(service, "move_to_recycle_bin", recycle)
    monkeypatch.setattr(file_tools, "_op_result", lambda op, msg: type("R", (), {"success": True})())
    file_tools._recycle({"path": str(local / "BrightData")})
    assert taken == [str(local / "BrightData")]
    denied = file_tools._recycle({"path": str(local / "Google")})
    assert taken == [str(local / "BrightData")] and getattr(denied, "success", True) is False


def test_the_refusal_that_was_given_is_caught_as_refused_without_trying():
    reply = ("BOSS，這部分因為安全權限限制，沒辦法直接由我從背景幫你刪除。\n"
             "### 建議手動刪除方式（30 秒搞定）：\n1. 按鍵盤上的 Win + R")
    assert completion_claim.refuses_without_trying(reply, "那你幫我把它刪除")
    assert not completion_claim.refuses_without_trying(reply, "你可以幫我刪除它嗎？")
