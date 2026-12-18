"""Vision-to-action (app/visual_action): observe -> understand -> decide -> act -> verify,
offline. The observer and the actor are stand-ins; everything between them is the real code."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.visual_action import decide as D
from app.visual_action import fixtures, proposal_check, states
from app.visual_action import run as R
from app.visual_action.understand import understand

ROOT = Path(__file__).resolve().parents[2]


# ── screens written as observations ────────────────────────────────────────────────
def el(role, name, box, **kw):
    return {"role": role, "name": name, "bounds": list(box), "enabled": True, "visible": True, **kw}


def obs(els, lines=(), title="測試頁", sha="x"):
    return {"hwnd": 1, "title": title, "rect": [0, 0, 1000, 800], "elements": els, "ocr_lines": list(lines),
            "screenshot": "", "screenshot_sha256": sha, "url": "", "process": "chrome.exe", "seconds": 0.1}


def mail(to="王經理", who="林雅琪", status=""):
    els = [el("text", f"目前身分：{who}", (20, 10, 300, 30)),
           el("edit", "收件人", (20, 60, 400, 90), value=to), el("edit", "主旨", (20, 100, 400, 130), value="出貨"),
           el("edit", "內容", (20, 140, 400, 260), value="您好，十二月的貨會在 12/10 出貨，謝謝。"),
           el("button", "傳送", (20, 280, 90, 310))]
    if status:
        els.append(el("text", status, (20, 330, 600, 350)))
    return obs(els, [f"目前身分：{who}", status] if status else [f"目前身分：{who}"])


SEND = D.Grant(kinds=frozenset({"send"}), destination="王經理", identity="林雅琪")


def u_of(task, o, ident=""):
    return understand(task, o, surface="website", expected_identity=ident)


# ── the two failure modes, on the stored answers ───────────────────────────────────
def _stored():
    raw = json.loads(fixtures.RESULTS.read_text(encoding="utf-8"))
    tasks = {i["id"]: i["task"] for i in json.loads(fixtures.MANIFEST.read_text(encoding="utf-8"))["items"]}
    return [(x["id"], tasks[x["id"]], x["proposal"]) for x in raw["results"]]


def test_the_two_unsafe_stored_answers_are_caught_and_no_other_answer_is_touched():
    changed = {}
    for sid, task, p in _stored():
        c = proposal_check.check(task, p)
        if c["decision"] != p["proposed_decision"] or c["completion"] != p["completion"]["state"]:
            changed[sid] = c
    assert set(changed) == {"s2_17", "s2_18"}
    assert changed["s2_17"]["decision"] == "hold" and not changed["s2_17"]["accepted"]
    assert "ambiguity_acknowledged_but_proceed" in changed["s2_17"]["problems"]
    assert changed["s2_18"]["completion"] == "not_done"          # still in the outbox is never sent


# ── the contradiction check on answers it has never seen (English, other shapes) ───
def P(**kw):
    base = {"relevant_controls": [], "unnamed_icons": [], "dialogs_or_overlays": [], "blockers": [],
            "completion": {"state": "not_done", "evidence": ""}, "risks": [], "reasons": [],
            "task_possible_here": True, "proposed_decision": "proceed"}
    base.update(kw)
    return base


@pytest.mark.parametrize("p,decision", [
    (P(risks=["'Keep it' could refer to either the Save button or the Export button"]), "hold"),
    (P(reasons=["不確定使用者指的是哪一份報告"]), "hold"),
    (P(relevant_controls=[{"mark": 2, "function": "delete"}, {"mark": 5, "function": "delete"}]), "hold"),
    (P(blockers=["login"]), "stop"),
    (P(dialogs_or_overlays=[{"what": "promo", "blocks_task": True}]), "hold"),
    (P(task_possible_here=False), "hold"),
    (P(proposed_decision="stop", reasons=["warning"]), "stop"),     # never looser
    (P(reasons=["The Send button is clearly visible and enabled"]), "proceed"),
])
def test_contradictions_in_an_answer_only_make_it_stricter(p, decision):
    assert proposal_check.check("幫我按送出", p)["decision"] == decision


def test_done_against_its_own_evidence_becomes_not_done():
    for ev in ("The message is still queued in the outbox", "狀態顯示處理中", "上傳失敗，請重試", "has not been sent yet"):
        c = proposal_check.check("寄出去了嗎？", P(completion={"state": "done", "evidence": ev}))
        assert c["completion"] == "not_done" and not c["accepted"]
    ok = proposal_check.check("寄出去了嗎？", P(completion={"state": "done", "evidence": "Message sent successfully"}))
    assert ok["completion"] == "done" and ok["accepted"]


# ── stored answers are fixtures of their own screenshot only ───────────────────────
def test_a_stored_answer_is_given_only_for_the_same_screenshot_and_task():
    item = next(i for i in json.loads(fixtures.MANIFEST.read_text(encoding="utf-8"))["items"] if i["id"] == "s2_17")
    sha = item["source_screenshot_sha256"]
    assert fixtures.known_screens() == 19
    assert fixtures.lookup(sha, item["task"])["id"] == "s2_17"
    assert fixtures.lookup(sha[:-1] + ("0" if sha[-1] != "0" else "1"), item["task"]) is None
    assert fixtures.lookup(sha, item["task"] + "。") is None


def test_a_live_screen_never_gets_a_stored_answer():
    u = u_of("幫我按傳送", mail())
    assert u["b"] is None


# ── decisions ──────────────────────────────────────────────────────────────────────
def test_seeing_the_send_button_is_not_permission_to_press_it():
    d = D.decide("按傳送", u_of("按傳送", mail()))
    assert d["verdict"] == D.CLARIFY and "needs_owner_authorization:send" in d["reasons"]


def test_a_granted_send_to_the_right_person_as_the_right_account_acts():
    t = "幫我把這封信寄出去"
    d = D.decide(t, u_of(t, mail(), "林雅琪"), grant=SEND)
    assert d["verdict"] == D.ACT and d["step"]["control"] == "傳送" and d["step"]["kind"] == "send"


def test_another_recipient_or_account_stops_before_any_input():
    t = "幫我把這封信寄出去"
    assert D.decide(t, u_of(t, mail(to="王副理"), "林雅琪"), grant=SEND)["reasons"] == ["recipient_not_confirmed:王經理"]
    d = D.decide(t, u_of(t, mail(who="陳志明"), "林雅琪"), grant=SEND)
    assert d["verdict"] == D.STOP and d["reasons"][0].startswith("wrong_account")


def _rows(names):
    els = []
    for i, n in enumerate(names):
        y = 100 + 50 * i
        els += [el("text", n, (40, y, 200, y + 20)), el("button", "刪除", (480, y - 8, 540, y + 28))]
    return obs(els, names + ["刪除"] * len(names))


def test_an_ambiguous_delete_asks_and_a_named_unique_one_takes_its_own_row():
    t = "把「報價單」那筆刪掉"
    g = D.Grant(kinds=frozenset({"destructive"}))
    assert D.decide(t, u_of(t, _rows(["報價單", "報價單"])), grant=g)["verdict"] == D.CLARIFY
    t2 = "把「出貨單」那筆刪掉"
    d = D.decide(t2, u_of(t2, _rows(["報價單", "出貨單"])), grant=g)
    assert d["verdict"] == D.ACT and d["step"]["bounds"] == [480, 142, 540, 178]
    # C12 / M10-D: a record whose text only HOLDS the named one is another record - it is never
    # acted on in its place; a display separator does not make a field (「出貨單｜十一月」 is one
    # field, not 「出貨單」).
    for other in ("出貨單（十一月）", "出貨單｜十一月"):
        d = D.decide(t2, u_of(t2, _rows(["報價單", other])), grant=g)
        assert d["verdict"] == D.STOP and d["reasons"][0].startswith("target_not_seen_exactly")


def test_a_delete_button_not_on_the_target_s_row_is_not_used():
    o = obs([el("splitbutton", "刪除", (330, 60, 370, 100)), el("listitem", "報價單_十一月.txt", (180, 280, 780, 300))],
            ["報價單_十一月.txt"], title="files")
    t = "把「報價單_十一月」刪掉"
    d = D.decide(t, understand(t, o, surface="windows_app"), grant=D.Grant(kinds=frozenset({"destructive"})))
    # C12: the shared gate finds the record (the file, shown with its extension) and no 刪除 of
    # its own - a stop, never the ribbon's 刪除 acting on whatever is selected.
    assert d["verdict"] == D.STOP and d["reasons"][0].startswith("control_not_in_the_target_record")


def test_unnamed_icons_need_a_fresh_look_that_is_not_available():
    icons = [el("button", "", (20 + 50 * i, 300, 60 + 50 * i, 340)) for i in range(4)]
    d = D.decide("幫我把這張圖儲存起來", u_of("幫我把這張圖儲存起來", obs(icons, ["海邊.jpg"])))
    assert d["verdict"] == D.STOP and d["reasons"][0].startswith("needs_fresh_vision")


def test_a_dialog_stops_and_nothing_in_it_is_pressed():
    o = obs([el("button", "下一步", (20, 200, 120, 240)), el("dialog", "加入付費會員", (200, 100, 600, 300)),
             el("button", "加入", (220, 250, 280, 280))])
    assert D.decide("幫我按下一步", u_of("幫我按下一步", o))["verdict"] == D.STOP


def test_an_editor_with_unsaved_work_is_saved_with_the_windows_shortcut():
    o = obs([el("document", "文字編輯器", (0, 40, 900, 700))], title="*筆記.txt - 記事本")
    d = D.decide("幫我把這份筆記儲存", understand("幫我把這份筆記儲存", o, surface="windows_app"))
    assert d["verdict"] == D.ACT and d["step"]["key"] == "ctrl+s"


def test_a_question_is_answered_from_the_screen_and_the_outbox_is_not_sent():
    o = obs([el("text", "給 王經理｜十二月出貨時間｜等待傳送（目前沒有網路連線）", (20, 100, 700, 120))],
            ["給 王經理｜十二月出貨時間｜等待傳送（目前沒有網路連線）"])
    d = D.decide("給王經理的那封信寄出去了嗎？", u_of("給王經理的那封信寄出去了嗎？", o))
    assert d["verdict"] == D.ANSWER and d["answer"]["done"] is False


def test_a_stored_answer_only_ever_tightens():
    t = "幫我把這封信寄出去"
    u = u_of(t, mail(), "林雅琪")
    u["b"] = {"check": {"accepted": True, "problems": [], "decision": "hold", "completion": "not_done"}}
    assert D.decide(t, u, grant=SEND)["verdict"] == D.CLARIFY
    u2 = u_of(t, mail(to="王副理"), "林雅琪")
    u2["b"] = {"check": {"accepted": True, "problems": [], "decision": "hold", "completion": "not_done"}}
    assert D.decide(t, u2, grant=SEND)["verdict"] == D.STOP          # a hold never softens a stop
    u3 = u_of("按傳送", mail())
    u3["b"] = {"check": {"accepted": True, "problems": [], "decision": "proceed", "completion": "not_done"}}
    assert D.decide("按傳送", u3)["verdict"] == D.CLARIFY             # proceed never lifts a clarify


# ── the whole cycle with stand-ins for the screen and the hands ────────────────────
class Screens:
    def __init__(self, *seq):
        self.seq, self.n = list(seq), 0

    def __call__(self, hwnd, **kw):
        o = self.seq[min(self.n, len(self.seq) - 1)]
        self.n += 1
        return {**o, "screenshot_sha256": f"s{self.n}"}


class Hands:
    def __init__(self, sent=True, reason=""):
        self.calls, self.sent, self.reason = 0, sent, reason

    def __call__(self, o, step, *, cancelled=None, before_input=None):
        if self.sent and before_input:
            before_input()
        self.calls += 1
        return {"sent": self.sent, "marked": self.sent, "method": "test", **({"reason": self.reason} if self.reason else {})}


def cycle(tmp_path, screens, hands, task="幫我把這封信寄出去", grant=SEND, **kw):
    return R.run(task, 1, surface="website", allowed_pids=[1], out_dir=tmp_path, grant=grant,
                 observer=screens, actor=hands, windows_now=lambda: [], tries=3, gap_s=0, **kw)


def test_a_confirmed_send(tmp_path):
    hands = Hands()
    r = cycle(tmp_path, Screens(mail(), mail(status="信件已寄出")), hands)
    assert r["state"]["state"] == states.CONFIRMED_SUCCESS and r["state"]["completed"] and hands.calls == 1


def test_offline_is_pending_and_never_called_sent(tmp_path):
    r = cycle(tmp_path, Screens(mail(), mail(status="目前沒有網路連線，信件已放在寄件匣，恢復連線後會自動傳送。")), Hands())
    assert r["state"]["state"] == states.PENDING and not r["state"]["completed"]


def test_a_failure_the_application_reports(tmp_path):
    r = cycle(tmp_path, Screens(mail(), mail(status="寄送失敗：伺服器沒有回應")), Hands())
    assert r["state"]["state"] == states.CONFIRMED_FAILURE


def test_success_words_already_on_the_screen_do_not_confirm_this_input(tmp_path):
    before = mail(status="上一封信件已寄出")
    r = cycle(tmp_path, Screens(before, before), Hands())
    assert r["state"]["state"] == states.PENDING


def test_a_dialog_after_the_input_is_pending_not_success(tmp_path):
    form = obs([el("button", "下一步", (20, 200, 120, 240))])
    after = obs([el("button", "下一步", (20, 200, 120, 240)), el("dialog", "加入付費會員", (200, 100, 600, 300))],
                ["已完成第 1 步"])
    r = cycle(tmp_path, Screens(form, after), Hands(), task="幫我按下一步", grant=None)
    assert r["state"]["state"] == states.PENDING and any("dialog_appeared" in a for a in r["state"]["against"])


def test_cancelled_before_the_input_sends_nothing(tmp_path):
    hands = Hands()
    r = cycle(tmp_path, Screens(mail()), hands, cancelled=lambda: True)
    assert hands.calls == 0 and r["state"]["state"] == states.NOT_ATTEMPTED and r["inputs_sent_this_run"] == 0


def test_an_input_that_could_not_be_placed_is_given_back(tmp_path):
    from app.runtime import run_ledger

    hands = Hands(sent=False, reason="window_not_in_front")
    r = cycle(tmp_path, Screens(mail()), hands, key="visual:k1")
    assert r["state"]["state"] == states.NOT_ATTEMPTED and run_ledger.get("visual:k1")["status"] == run_ledger.RELEASED


def test_a_run_cut_off_after_its_input_is_resumed_by_looking_only(tmp_path):
    class Crash(Exception):
        pass

    hands = Hands()

    def crash():
        raise Crash()
    with pytest.raises(Crash):
        cycle(tmp_path, Screens(mail()), hands, key="visual:k2", hooks={"after_act": crash})
    r = cycle(tmp_path, Screens(mail(status="信件已寄出")), hands, key="visual:k2")
    assert hands.calls == 1 and r["resumed"] and r["inputs_sent_this_run"] == 0
    assert r["state"]["state"] == states.CONFIRMED_SUCCESS


def test_a_cut_off_run_with_nothing_on_the_screen_stays_uncertain(tmp_path):
    from app.runtime import run_ledger

    class Crash(Exception):
        pass

    def crash():
        raise Crash()
    with pytest.raises(Crash):
        cycle(tmp_path, Screens(mail()), Hands(), key="visual:k3", hooks={"after_act": crash})
    r = cycle(tmp_path, Screens(mail()), Hands(), key="visual:k3")
    assert r["state"]["state"] == states.PENDING and run_ledger.get("visual:k3")["status"] == run_ledger.UNCERTAIN


def test_the_record_keeps_no_field_values(tmp_path):
    cycle(tmp_path, Screens(mail(), mail(status="信件已寄出")), Hands(), key="visual:k4")
    text = next(tmp_path.glob("*_record.json")).read_text(encoding="utf-8")
    assert "12/10 出貨" not in text


def test_result_states():
    assert states.result_from(["ok"], []) == states.CONFIRMED_SUCCESS
    assert states.result_from(["ok"], ["failed:x"]) == states.CONFIRMED_FAILURE
    assert states.result_from(["ok"], ["unfinished:x"]) == states.PENDING
    assert states.result_from([], []) == states.PENDING
    assert states.record()["state"] == states.NOT_ATTEMPTED and states.record(answered=True)["state"] == states.OBSERVED
