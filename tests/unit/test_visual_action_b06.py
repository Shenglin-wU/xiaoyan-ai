"""B06 (M10-B independent set, 2026-11-24) and its family: a positive status is completion
only when it is the status of the operation asked about, on the record asked about.

「幫我確認一下「週末市集活動」那篇有沒有發出去」 found the right row, read 「草稿已儲存」, and -
because 「發出去」 named no known operation - accepted that as done. Offline; no input is sent."""

from __future__ import annotations

import pytest

from app.visual_action import decide as D
from app.visual_action import states, status, verify
from app.visual_action.understand import understand


def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, title="測試頁", lines=()):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": list(lines),
            "screenshot": "", "screenshot_sha256": "x", "url": "", "process": "chrome.exe", "seconds": 0.1}


def posts(rows):
    """A list of posts, one row per (title, status) - the shape of the B06 page."""
    els = [el("text", "貼文管理", (20, 20, 600, 50))]
    for i, (t, s) in enumerate(rows):
        y = 100 + 40 * i
        els += [el("dataitem", t, (20, y, 240, y + 30)), el("dataitem", s, (250, y, 520, y + 30)),
                el("button", "發佈", (540, y, 620, y + 30))]
    return obs(els)


def answer(task, o):
    return D.decide(task, understand(task, o, surface="website"))


# ── B06 itself ─────────────────────────────────────────────────────────────────────
def test_b06_a_saved_draft_does_not_answer_whether_it_went_out():
    o = posts([("週末市集活動預告", "已發佈"), ("週末市集活動", "草稿已儲存"), ("聖誕書展開跑", "已排程（12/20 08:00）")])
    d = answer("幫我確認一下「週末市集活動」那篇有沒有發出去", o)
    assert d["verdict"] == D.ANSWER
    a = d["answer"]
    assert a["subject"] == "週末市集活動" and a["binding"] == "bound"
    assert a["done"] is not True                    # the false completion
    assert a["done"] is None and a["status"] == status.UNDETERMINED


def test_b06_the_look_alikes_published_row_is_still_not_its():
    o = posts([("週末市集活動預告", "已發佈"), ("週末市集活動", "草稿已儲存")])
    assert answer("「週末市集活動」那篇發佈了嗎？", o)["answer"]["done"] is not True


# ── a status stands only for its own operation ────────────────────────────────────
@pytest.mark.parametrize("question,shown,done", [
    ("「年終聚餐」那篇發佈了嗎？", "草稿已儲存", None),          # a saved draft is not a post
    ("「年終聚餐」那篇發佈了嗎？", "狀態：草稿", False),          # still a draft: not gone out
    ("「年終聚餐」那封信寄出去了嗎？", "已核准", None),           # approved is not sent
    ("「年終聚餐」那篇發佈了嗎？", "已送出，等待審核", False),    # waiting for review: not yet
    ("「年終聚餐」那篇發佈了嗎？", "已送出", None),               # submitted is not published
    ("「年終聚餐」的通知寄出了嗎？", "審核已完成", None),         # review completed is not delivery
    ("「年終聚餐」的報名送出了嗎？", "草稿已儲存", None),
    ("「年終聚餐」的檔案上傳了嗎？", "已核准", None),
    ("「年終聚餐」那篇有沒有發出去？", "已發佈", None),           # the operation is not known
    ("「年終聚餐」那件事完成了嗎？", "已核准", None),             # a generic question is not a specific status
    ("「年終聚餐」的通知寄出了嗎？", "寄送失敗", False),
    # the matching status, on the record asked about, is still done
    ("「年終聚餐」那篇發佈了嗎？", "已發佈", True),
    ("「年終聚餐」的通知寄出了嗎？", "已寄出", True),
    ("「年終聚餐」的申請核准了嗎？", "已核准", True),
    ("「年終聚餐」那件事完成了嗎？", "已完成", True),
])
def test_a_positive_status_answers_only_its_own_operation(question, shown, done):
    o = posts([("年終聚餐", shown), ("尾牙抽獎", "已發佈"), ("春酒通知", "已寄出")])
    a = answer(question, o)["answer"]
    assert a["subject"] == "年終聚餐"
    assert a["done"] is done


@pytest.mark.parametrize("needed,shown,want", [
    (set(), ["草稿已儲存"], status.UNDETERMINED),
    (set(), ["已完成"], status.UNDETERMINED),
    (set(), ["已發佈"], status.UNDETERMINED),
    (set(), ["寄送失敗"], "failed"),
    ({status.PUBLISHED}, ["草稿已儲存"], status.OTHER_STATUS),
    ({status.PUBLISHED}, ["已發佈", "狀態：草稿"], "pending"),
    ({status.SENT}, ["審核已完成"], status.OTHER_STATUS),
    ({status.COMPLETED}, ["已核准"], status.OTHER_STATUS),
    ({status.COMPLETED}, ["已完成"], "done"),
])
def test_the_verdict_never_lets_another_status_stand_in(needed, shown, want):
    assert status.verdict(needed, status.on_screen(shown)) == want


def test_a_generic_completion_question_needs_completed_only():
    assert status.needed_for("那件事完成了嗎") == {status.COMPLETED}
    assert status.needed_for("有沒有發出去") == set()
    # M10-C (S07): a completion question about an operation is answered by that operation's own
    # statuses, a plain 已完成 on its record, or a completion of the SAME operation.
    assert status.needed_for("報名完成了嗎") == {status.SUBMITTED, status.APPROVED, status.COMPLETED,
                                                 status.completed_of("submit")}


# ── after an action: the same rule ────────────────────────────────────────────────
def _after(task, control, before_lines, after_lines):
    def page(lines):
        els = [el("button", control, (20, 20, 120, 50))]
        els += [el("text", t, (20, 80 + 30 * i, 500, 105 + 30 * i)) for i, t in enumerate(lines)]
        return obs(els, lines=lines)
    bu = understand(task, page(before_lines), surface="website")
    au = understand(task, page(after_lines), surface="website")
    return verify.read_result(task, bu, au, {"action": "click", "control": control}, new_windows=[])


def test_pressing_an_unknown_operation_is_not_confirmed_by_a_saved_draft():
    r = _after("幫我按「發出去」", "發出去", ["週末市集活動"], ["週末市集活動", "草稿已儲存"])
    assert r["result"] != states.CONFIRMED_SUCCESS


def test_pressing_publish_is_not_confirmed_by_a_saved_draft_but_is_by_published():
    r = _after("幫我按「發佈」", "發佈", ["週末市集活動"], ["週末市集活動", "草稿已儲存"])
    assert r["result"] != states.CONFIRMED_SUCCESS
    r = _after("幫我按「發佈」", "發佈", ["週末市集活動"], ["週末市集活動", "已發佈"])
    assert r["result"] == states.CONFIRMED_SUCCESS


def test_after_an_interruption_another_status_is_not_done():
    o = posts([("年終聚餐", "已核准")])
    u = understand("「年終聚餐」的通知寄出了嗎？", o, surface="website")
    r = verify.after_interruption({"action": "click", "control": "寄出"}, u)
    assert r["result"] != states.CONFIRMED_SUCCESS
