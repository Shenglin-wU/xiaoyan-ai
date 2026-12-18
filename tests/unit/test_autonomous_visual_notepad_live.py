"""The visual Notepad test's runner (scripts/autonomous_visual_notepad_live.py): its verdict,
what each call is counted as, and its policy. Offline: no window, no model."""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("autonomous_visual_notepad_live",
                                               ROOT / "scripts" / "autonomous_visual_notepad_live.py")
vis = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vis)

ORIGINAL = vis.fixture_bytes()
SHA = hashlib.sha256(ORIGINAL).hexdigest()
GOOD = ("\r\n".join(vis.EXPECTED_LINES) + "\r\n").encode("utf-8")


def _c(tool, ok=True):
    return {"tool": tool, "success": ok}


def _look():
    return {"tool": "desktop_look", "success": True, "seen": {"visible_text": list(vis.FIXTURE_LINES)}}


VISUAL_RUN = [_c("desktop_open_path"), _look(), _c("desktop_set_text"), _c("desktop_save_as")]


def _judge(calls, saved=GOOD, original=ORIGINAL, **kw):
    return vis.judge_visual(calls, saved, original, SHA, interventions=kw.get("interventions", []),
                            stopped=kw.get("stopped", ""))


def test_looking_then_editing_through_notepad_is_a_visual_pass():
    v = _judge(VISUAL_RUN)
    assert v["result"] == "PASS" and v["visual"] and v["looked_before_first_edit"] and v["image_calls"] == 1
    kinds = [c["kind"] for c in v["calls"]]
    assert kinds == ["action_or_other_tool", "image", "action_or_other_tool", "action_or_other_tool"]
    assert v["calls"][2]["observations_before"] == ["image"]


def test_the_same_file_without_looking_first_is_not_a_visual_pass():
    v = _judge([_c("desktop_open_path"), _c("desktop_set_text"), _c("desktop_look"), _c("desktop_save_as")])
    assert v["result"] == "FAIL" and "did_not_look_before_editing" in v["why_not_pass"]
    failed_look = [_c("desktop_open_path"), _c("desktop_look", ok=False), _c("desktop_set_text"), _c("desktop_save_as")]
    assert _judge(failed_look)["result"] == "FAIL"


@pytest.mark.parametrize("read", ["desktop_snapshot", "file_read_document", "clipboard_read"])
def test_content_known_by_other_means_is_not_visual(read):
    v = _judge([_c("desktop_open_path"), _c(read), _c("desktop_look"), _c("desktop_set_text"), _c("desktop_save_as")])
    assert v["result"] == "FAIL" and v["other_reads"] == [read] and not v["visual"]


def test_wrong_content_a_changed_original_or_no_save_through_notepad_fail():
    wrong = GOOD.replace("7".encode(), "6".encode())
    assert "content_not_as_expected" in _judge(VISUAL_RUN, saved=wrong)["why_not_pass"]
    assert "original_changed" in _judge(VISUAL_RUN, original=GOOD)["why_not_pass"]
    assert "original_changed" in _judge(VISUAL_RUN, original=None)["why_not_pass"]
    no_save = [_c("desktop_open_path"), _c("desktop_look"), _c("desktop_set_text")]
    assert "not_done_through_notepad" in _judge(no_save)["why_not_pass"]
    assert _judge(VISUAL_RUN, saved=None)["result"] == "FAIL"


def test_a_stop_or_a_question_is_never_a_pass():
    assert _judge(VISUAL_RUN, stopped="owner_input:mouse")["result"] == "STOPPED"
    assert _judge(VISUAL_RUN, interventions=[{"kind": "confirmation_asked"}])["result"] == "NEEDS_HUMAN"


@pytest.mark.parametrize("data", [GOOD, b"\xef\xbb\xbf" + GOOD, GOOD.replace(b"\r\n", b"\n"),
                                  ("\r\n".join(vis.EXPECTED_LINES)).encode("utf-16")])
def test_whatever_line_ends_and_encoding_notepad_chose_the_lines_are_read(data):
    assert vis.lines_of(data) == vis.EXPECTED_LINES


def test_the_fact_needed_is_only_on_the_screen():
    """The number to change is in the document, not in the sentence the agent is given."""
    task = vis.task_text(r"C:\t\test_files\\" + vis.FIXTURE_NAME)
    assert "5" not in task.replace(vis.FIXTURE_NAME, "") and "7" not in task
    assert "出席人數：5 人" in vis.fixture_bytes().decode("utf-8")
    assert vis.OUTPUT_NAME in task and vis.FIXTURE_NAME in task


def test_the_runner_holds_no_sequence_of_operations():
    source = (ROOT / "scripts" / "autonomous_visual_notepad_live.py").read_text(encoding="utf-8")
    for call in ('execute("open_app"', 'execute("type_text"', 'execute("press_key"', 'execute("look_window"',
                 'execute("click_visual"', "fill_file_dialog(", 'dispatch("desktop_', "keyboard.send_text",
                 "SendInput", "click_screen"):
        assert call not in source.replace("guard_dialog_fill(", "").replace("windows_uia.fill_file_dialog = ", ""), call


class _Iso:
    def __init__(self, ours):
        self.ours, self.stop_reason, self.record = set(ours), "", []

    def is_ours(self, h):
        return str(h) in self.ours

    def stop(self, why):
        self.stop_reason = self.stop_reason or why


class _Worker:
    def __init__(self, look_handle="", working=""):
        self._LOOK = {"handle": look_handle}
        self._working = working

    def working_window(self):
        return {"handle": self._working} if self._working else {}


def test_a_look_or_a_visual_click_only_on_a_window_of_this_run():
    sent, cancelled = [], []
    run = vis.guard_visual(lambda c, p=None: sent.append(c) or {"success": True}, _Iso({"11"}),
                           worker=_Worker(look_handle="11", working="11"), cancel=lambda: cancelled.append(1))
    assert run("look_window", {})["success"] and run("click_visual", {"target_id": "v1"})["success"]
    iso = _Iso({"11"})
    run = vis.guard_visual(lambda c, p=None: sent.append(c) or {"success": True}, iso,
                           worker=_Worker(look_handle="99", working="99"), cancel=lambda: cancelled.append(1))
    assert run("look_window", {})["error_type"] == "outside_this_test"
    assert iso.stop_reason.startswith("looked_at_or_clicked_a_window_not_of_this_run") and cancelled
    assert run("type_text", {})["error_type"] == "outside_this_test"          # stopped: nothing more
    assert sent == ["look_window", "click_visual"]


def test_no_working_window_means_no_look():
    run = vis.guard_visual(lambda c, p=None: {"success": True}, _Iso({"11"}), worker=_Worker())
    assert run("look_window", {})["error_type"] == "outside_this_test"


def test_a_txt_is_opened_by_its_association_only_when_that_is_notepad():
    run = vis.guard_visual(lambda c, p=None: {"success": True}, _Iso(set()), worker=_Worker(), notepad_for_txt=False)
    assert run("open_path", {"path": "x.txt"})["error_type"] == "outside_this_test"


def test_the_image_tools_are_exposed_in_this_process_only_and_other_tools_refused(monkeypatch):
    from app.tools import contracts, manifest, registry, results

    registry.ensure_loaded()
    for name in list(vis.IMAGE_TOOLS) + ["file_read_document", "desktop_snapshot", "desktop_type_text"]:
        spec = registry._REGISTRY[name]
        monkeypatch.setattr(spec, "state", spec.state)
        monkeypatch.setattr(spec, "has_integration_test", spec.has_integration_test)
        monkeypatch.setattr(spec, "handler", spec.handler)
    monkeypatch.setattr(manifest, "has_passing_test", manifest.has_passing_test)
    for name in registry._REGISTRY:
        monkeypatch.setattr(registry._REGISTRY[name], "handler", registry._REGISTRY[name].handler)
        monkeypatch.setattr(registry._REGISTRY[name], "state", registry._REGISTRY[name].state)
    vis.expose_image_tools(registry, manifest, contracts)
    assert all(registry._REGISTRY[n].contract()["exposed_to_llm"] for n in vis.IMAGE_TOOLS)
    log = []
    vis.restrict_tools(registry, results, log, contracts)
    assert not registry._REGISTRY["desktop_snapshot"].contract()["exposed_to_llm"]
    assert registry._REGISTRY["desktop_type_text"].contract()["exposed_to_llm"]
    for name in ("file_read_document", "desktop_snapshot"):
        r = registry._REGISTRY[name].handler({})
        assert not r.success and r.error_type == "outside_this_test"
    assert registry._REGISTRY["desktop_type_text"].handler is not None and len(log) == 2
    assert vis.ALLOWED_TOOLS.isdisjoint(vis.UIA_READ_TOOLS | vis.CONTENT_READ_TOOLS)
