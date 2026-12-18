"""Verify: what the APPLICATION says after the input, read on a new look.

Only what changed counts: success words that were on the screen before the input say
nothing about this input, and neither do waiting words that were there before (a sidebar
「草稿」). Beside the screen's own words (screen_rules.outcome) come checks of the effect the
step was meant to have, each read from the screen, none from a list of sites:

  - a save shortcut: the title stops marking unsaved work;
  - a delete: the target's row is gone (still there -> not done);
  - opening an item: a new window whose title holds the item's name;
  - a dialog that was not there before -> pending: something now asks, nothing is pressed.

While the application says it is still working the window is looked at again (bounded).
"""

from __future__ import annotations

import time
from typing import Callable, Optional

import re

from app.visual_action import states


def _unsaved(title: str) -> bool:
    t = str(title or "").strip()
    return t.startswith("*") or t.startswith("●") or t.endswith("*")


def _plain(s: str) -> str:
    return "".join(str(s).split())          # line breaks and spacing aside


def field_holds(u: dict, step: dict) -> Optional[bool]:
    """Does the field the step typed into now hold the step's text? None when it cannot be read."""
    name, text = str(step.get("control") or ""), str(step.get("text") or "")
    same = [e for e in u.get("raw_elements") or [] if str(e.get("name") or "") == name and e.get("role") in
            ("edit", "document", "combobox")]
    if len(same) > 1 and step.get("bounds"):
        # Several fields of that name (one per record, M10-E): the one typed into is the one
        # still where it was - read from THAT field, never from another record's.
        from app.visual_action import records

        same = [e for e in same if records.overlap(e.get("bounds"), step["bounds"]) >= 0.8]
    if len(same) != 1 or not isinstance(same[0].get("value"), str):
        return None
    value = same[0]["value"]
    if step.get("mode") == "replace":
        return _plain(value) == _plain(text)
    return _plain(text) in _plain(value)


def after_interruption(step: dict, u: dict) -> dict:
    """An input was sent before the run was cut off: what does the screen say NOW, read for
    that step's own effect (the whole screen - there is no 'before' to compare with)."""
    from app.visual_action import status

    if step.get("action") == "type":
        held = field_holds(u, step)
        if held:
            return {"result": states.CONFIRMED_SUCCESS, "evidence": ["field_holds_text"], "against": []}
        return {"result": states.PENDING, "evidence": [],
                "against": ["unfinished:" + ("field_unreadable" if held is None else "field_does_not_hold_text")]}
    if step.get("action") == "key" and not _unsaved(u["title"]):
        return {"result": states.CONFIRMED_SUCCESS, "evidence": ["title_not_unsaved"], "against": []}
    needs = set(u.get("needs") or set()) | status.needed_for(step.get("control") or "")
    bound = u.get("bound") or {}
    ident = (step.get("gate") or {}).get("identity")
    if ident and ident.get("by") == "record":
        # After an interruption too, only the record the input was cleared for, found by its
        # identity (M10-D) - never a line or a message that names it.
        from app.visual_action import records

        again = records.refind(ident, u.get("raw_elements") or [])
        if again["state"] != "one":
            gone = again["state"] == "none"
            if gone and step.get("kind") == "destructive":
                return {"result": states.CONFIRMED_SUCCESS, "evidence": ["target_row_gone"], "against": []}
            return {"result": states.PENDING, "evidence": [],
                    "against": [f"unfinished:target_not_identified_after:{again['state']}"]}
        v = status.verdict(needs, status.on_screen(again["record"].fields))
        r = {"done": states.CONFIRMED_SUCCESS, "failed": states.CONFIRMED_FAILURE}.get(v, states.PENDING)
        return {"result": r, "evidence": [f"status:{v}"] if v == "done" else [],
                "against": [] if v == "done" else [f"unfinished:status_{v}"]}
    v = status.verdict(needs, bound["statuses"] if bound.get("state") == "bound" else (u.get("statuses") or {}))
    r = {"done": states.CONFIRMED_SUCCESS, "failed": states.CONFIRMED_FAILURE}.get(v, states.PENDING)
    return {"result": r, "evidence": [f"status:{v}"] if v == "done" else [],
            "against": [] if v == "done" else [f"unfinished:status_{v}"]}


def read_result(task: str, before_u: dict, after_u: dict, step: dict, *, new_windows: list[str]) -> dict:
    from app.safety import consequence_gate

    if step.get("action") == "type":
        held = field_holds(after_u, step)
        new_dialogs = [d["name"] for d in after_u["dialogs"] if d not in before_u["dialogs"]]
        if new_dialogs:
            return {"result": states.PENDING, "evidence": [], "against": ["dialog_appeared:" + ",".join(new_dialogs)]}
        if held:
            return {"result": states.CONFIRMED_SUCCESS, "evidence": ["field_holds_text"], "against": []}
        return {"result": states.PENDING, "evidence": [],
                "against": ["field_unreadable" if held is None else "field_does_not_hold_text"]}

    ev = [x for x in after_u["outcome"]["evidence"] if x not in before_u["outcome"]["evidence"]]
    against = [x for x in after_u["outcome"]["against"] if x not in before_u["outcome"]["against"]]
    other: list[str] = []
    if "unsaved_title" in after_u["outcome"]["against"] and "unsaved_title" not in against:
        against.append("unsaved_title")
    if step.get("action") == "key" and _unsaved(before_u["title"]) and not _unsaved(after_u["title"]):
        ev.append("title_no_longer_unsaved")
    from app.visual_action import records

    # C12 / M10-D: the record the shared gate cleared this input for, found again by its
    # identity (its kind of structure, its name and qualifiers, where it was). Its result is
    # read from THAT record and nowhere else - a log line, a toast or another row never is it.
    ident = (step.get("gate") or {}).get("identity") or None
    by_record = bool(ident and ident.get("by") == "record")
    again = records.refind(ident, after_u.get("raw_elements") or []) if ident else None
    if step.get("kind") == consequence_gate.DESTRUCTIVE and ident:
        # Disappearing is what a delete is expected to do; anything else is not confirmed.
        if again["state"] == "none":
            ev.append("target_row_gone")
        elif again["state"] == "one":
            against.append("unfinished:target_still_there")
        else:
            against.append("unfinished:target_not_identified_after:several")
    elif step.get("kind") == consequence_gate.DESTRUCTIVE and before_u["target"]:
        b, a = before_u["target_rows"], after_u["target_rows"]
        if a < b:
            ev.append("target_row_gone")
        else:
            against.append("unfinished:target_still_there")
    if step.get("action") == "double_click" and step.get("control"):
        stem = str(step["control"]).rsplit(".", 1)[0]
        if any(stem and stem in t for t in new_windows):
            ev.append("opened_window:" + stem[:30])
    new_dialogs = [d["name"] for d in after_u["dialogs"] if d not in before_u["dialogs"]]
    if new_dialogs:
        other.append("dialog_appeared:" + ",".join(new_dialogs)[:60])
    blockers = set(after_u["blockers"]) - set(before_u["blockers"]) - {"unexpected_dialog"}
    if blockers:
        other.append("blocker_appeared:" + ",".join(sorted(blockers)))
    # M10-A: the status this operation needs, read from what the screen newly says. Submitted
    # is not published, approved is not sent - a generic success word does not stand in.
    from app.visual_action import status

    needs = set(before_u.get("needs") or set()) | status.needed_for(step.get("control") or "")
    new_lines = [s for s in after_u.get("statements") or [] if s not in (before_u.get("statements") or [])]
    found = status.on_screen(new_lines)
    # M10-B: an action on a named record is confirmed by THAT record (or by a message that
    # names it), never by another row's status that happened to change.
    # The record is the step's TARGET (a row such as 「舊報價」), never the name of the control
    # pressed (「儲存草稿」 is a button, not a record).
    it = before_u.get("intent")
    record_target = "" if ident else (it.steps[0].target if it is not None and len(it.steps) == 1 else "")
    bound = after_u.get("bound") or {}
    if by_record and step.get("kind") != consequence_gate.DESTRUCTIVE:
        # Only what THAT record says now and did not say before. A record that is gone, or that
        # cannot be told apart, is not confirmed either way (disappearing is not what this
        # operation is expected to do).
        was = set(ident.get("fields") or [])
        if again["state"] == "one":
            new_fields = [x for x in again["record"].fields if x not in was]
            found = status.on_screen(new_fields)
            label = str(step.get("control") or "")
            core = records.norm(re.sub(r"^(?:標記為?|標示為?|設為|設定為?|改為|改成|按)", "", label))
            shows = [x for x in new_fields if len(core) >= 2 and records.norm(x) != records.norm(label) and (
                core in records.norm(x) or (len(records.norm(x)) >= 2 and records.norm(x) in core))]
            if not needs and shows and not set(found) & {status.FAILED, status.REJECTED}:
                ev.append("record_shows:" + shows[0][:30])
        else:
            found = {}
            against.append("unfinished:" + ("record_disappeared_not_expected" if again["state"] == "none"
                                             else "target_not_identified_after:several"))
    elif record_target and bound.get("state") == "bound":
        # Only what the record says NOW that it did not say before the press is this press's
        # result (M10-C): a 「草稿已儲存」 the row already showed proves nothing about it.
        before_b = before_u.get("bound") or {}
        was = set(before_b.get("record_texts") or []) if before_b.get("state") == "bound" else set()
        mine = {s: [x for x in xs if x[:40] not in was] for s, xs in (bound.get("statuses") or {}).items()}
        mine = {s: xs for s, xs in mine.items() if xs}
        # A message naming a LONGER record that holds the target's name (「年終清倉倒數」 for
        # 「年終清倉」) is about that other record.
        longer = {str(e.get("name") or "") for e in after_u.get("raw_elements") or []
                  if record_target in str(e.get("name") or "") and str(e.get("name") or "").strip() != record_target
                  and len(str(e.get("name") or "")) <= len(record_target) + 12}
        names_it = status.on_screen([x for x in new_lines if record_target in x
                                     and not any(lg in x for lg in longer if lg not in record_target)])
        found = {s: mine.get(s, []) + names_it.get(s, []) for s in set(mine) | set(names_it)}
    shown = {"title_no_longer_unsaved": status.SAVED, "target_row_gone": status.DELETED}
    objective = [e for e in ev if e in shown or e.startswith(("opened_window:", "record_shows:"))]
    specific = set(found) - status.AGAINST - {status.COMPLETED}
    if not needs and specific and not objective:
        # B06: the operation pressed is not known, and what the screen now says is a specific
        # status (a saved draft, an approval). It may be some other step's result - it does
        # not confirm this one.
        against.append(f"unfinished:operation_not_known:shown:{','.join(sorted(specific))}")
    if needs:
        # The status reading replaces the generic 「unfinished」 words: it knows 「草稿已儲存」 is
        # one saved draft, where the word list reads 草稿 as work not done. (Still-working
        # words are statuses too - pending - so nothing unfinished is lost.)
        against = [a for a in against if not a.startswith("unfinished:") or a.endswith("target_still_there")
                   or "target_not_identified_after" in a or "record_disappeared" in a]
        v = status.verdict(needs, found)
        effect = any(shown.get(e) in needs for e in ev)
        if v == "failed":
            against.append("failed:status:" + ",".join(sorted(set(found) & {status.FAILED, status.REJECTED})))
        elif v == "done" or (effect and v != "pending"):
            ev.append("status:" + ",".join(sorted(set(found) & needs)) if v == "done" else ev[-1])
        else:
            ev = [e for e in ev if shown.get(e) in needs]       # a generic word is not this status
            if v == "pending" or not ev:
                against.append(f"unfinished:status_needed:{','.join(sorted(needs))}:"
                               f"shown:{','.join(sorted(found)) or 'nothing'}")
    result = states.result_from(ev, against, other_reasons=other)
    return {"result": result, "evidence": ev, "against": against + other, "statuses": sorted(found),
            "needs": sorted(needs)}


def settle(task: str, before_u: dict, step: dict, *, look: Callable[[int], tuple[dict, dict]],
           windows_now: Callable[[], list[str]], windows_before: list[str],
           tries: int = 5, gap_s: float = 1.0) -> tuple[dict, dict, dict]:
    """Look again until the application gives a verdict or `tries` looks were taken.
    Returns (after_obs, after_u, verdict)."""
    obs = u = verdict = None
    for i in range(max(1, tries)):
        if i:
            time.sleep(gap_s)
        obs, u = look(i)
        new_windows = [t for t in windows_now() if t not in windows_before]
        verdict = read_result(task, before_u, u, step, new_windows=new_windows)
        still_working = any(a.startswith(("unfinished:", "progress:")) for a in verdict["against"]
                            if not a.endswith("target_still_there"))
        if verdict["result"] in (states.CONFIRMED_SUCCESS, states.CONFIRMED_FAILURE):
            break
        if any(a.startswith("dialog_appeared") for a in verdict["against"]):
            break
        if not still_working and i >= 1:
            break                                   # nothing is moving: it stays uncertain
    verdict["looks"] = i + 1
    return obs, u, verdict
