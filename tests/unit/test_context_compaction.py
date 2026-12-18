"""A long page job does not carry every page it ever read.

Installed log, 2026-11-10: one turn of 48 rounds, 18,700 → 44,300 input tokens, every page
read kept to the end although only the newest can be acted on.
"""

from __future__ import annotations

import json

from app.agent import context_compaction as cc

BIG = {"success": True, "summary": "已看過目前頁面", "data": {"groups": {"forms": [{"ref": f"page:0:{i}",
       "role": "edit", "name": f"欄位{i}"} for i in range(40)]}, "revision": 3}}


def _gemini(n_reads: int) -> list[dict]:
    msgs = [{"role": "user", "parts": [{"text": "系統提示"}]}, {"role": "user", "parts": [{"text": "幫我填表"}]}]
    for i in range(n_reads):
        msgs.append({"role": "model", "parts": [{"functionCall": {"name": "browser_snapshot", "args": {}}}]})
        msgs.append({"role": "user", "parts": [{"functionResponse": {
            "name": "browser_snapshot", "response": {**BIG, "n": i}}}]})
        msgs.append({"role": "model", "parts": [{"functionCall": {"name": "browser_type", "args": {"text": f"第{i}欄"}}}]})
        msgs.append({"role": "user", "parts": [{"functionResponse": {
            "name": "browser_type", "response": {"success": True, "summary": f"已輸入文字 {i}"}}}]})
    return msgs


def test_only_the_newest_reads_stay_and_what_was_done_is_untouched():
    msgs = _gemini(6)
    before = len(json.dumps(msgs, ensure_ascii=False))
    assert cc.stub_old_page_reads(msgs) == 4
    reads = [p["functionResponse"]["response"] for m in msgs for p in m.get("parts", [])
             if p.get("functionResponse", {}).get("name") == "browser_snapshot"]
    assert [bool(r.get("stale")) for r in reads] == [True, True, True, True, False, False]
    assert reads[-1]["n"] == 5 and reads[-1]["data"]["groups"]["forms"]          # the newest: whole
    typed = [p["functionResponse"]["response"]["summary"] for m in msgs for p in m.get("parts", [])
             if p.get("functionResponse", {}).get("name") == "browser_type"]
    assert typed == [f"已輸入文字 {i}" for i in range(6)]                         # every action: word for word
    assert msgs[0] == {"role": "user", "parts": [{"text": "系統提示"}]}           # the cached prefix: untouched
    assert len(json.dumps(msgs, ensure_ascii=False)) < before * 0.5
    assert cc.stub_old_page_reads(msgs) == 0                                     # done once, not again


def test_few_reads_are_left_alone():
    msgs = _gemini(2)
    assert cc.stub_old_page_reads(msgs) == 0
    assert all(not p["functionResponse"]["response"].get("stale") for m in msgs for p in m.get("parts", [])
               if "functionResponse" in p)


def test_a_pages_text_is_kept_however_old():
    """What a page SAID is what answers are written from; only lists of controls go."""
    msgs = _gemini(4)
    msgs.insert(2, {"role": "user", "parts": [{"functionResponse": {
        "name": "browser_read_page", "response": {"success": True, "data": {"text": "開價一千三百八十萬"}}}}]})
    cc.stub_old_page_reads(msgs)
    assert msgs[2]["parts"][0]["functionResponse"]["response"]["data"]["text"] == "開價一千三百八十萬"


def test_a_ref_survives_a_re_read_of_an_unchanged_page(monkeypatch):
    """Live, 2026-11-10: right after 「find the button to press」 re-read the page, the
    snapshot's ref for 「建立」 was refused as stale and two rounds went on reading it again.

    The elements have the shape the perception hub really gives (name under `label` too, and
    the node's RuntimeId - UIA identity fix, 2026-11-28): the RuntimeId says it is the same
    control; without one, only two complete reads of the same page do."""
    from app.browser import runtime_router as rr

    button = {"source": "uia", "ref": "page:0:9", "role": "button", "name": "建立", "label": "建立",
              "runtime_id": "42,1,9", "bounds": [10, 500, 90, 540]}
    blank = {"source": "uia", "ref": "page:0:3", "role": "edit", "name": "", "label": "",
             "runtime_id": "42,1,3", "bounds": [10, 100, 300, 130]}
    monkeypatch.setitem(rr._SEEN, "controls", {})
    monkeypatch.setitem(rr._SEEN, "complete", {})
    monkeypatch.setitem(rr._OBS, "fused_elements", [button, blank])
    monkeypatch.setitem(rr._OBS, "revision", 5)
    monkeypatch.setitem(rr._OBS, "read_complete", True)
    rr._remember_read(5)
    assert rr._ref_still_means(5, "page:0:9")
    # Read again, nothing moved: the same node at the same ref is the same control.
    monkeypatch.setitem(rr._OBS, "revision", 6)
    assert rr._ref_still_means(5, "page:0:9")
    assert rr._ref_still_means(5, "page:0:3")                     # unnamed, but the same node
    assert not rr._ref_still_means(4, "page:0:9")                 # a read nobody remembers
    # Another control now sits at that ref (a new node, or the same node renamed).
    monkeypatch.setitem(rr._OBS, "fused_elements", [{**button, "runtime_id": "42,1,30"}])
    assert not rr._ref_still_means(5, "page:0:9")
    monkeypatch.setitem(rr._OBS, "fused_elements", [{**button, "name": "刪除", "label": "刪除"}])
    assert not rr._ref_still_means(5, "page:0:9")
    # Without RuntimeIds an unnamed control is never kept, and nothing is kept from an
    # incomplete read.
    plain = [{**e, "runtime_id": ""} for e in (button, blank)]
    monkeypatch.setitem(rr._OBS, "fused_elements", plain)
    monkeypatch.setitem(rr._OBS, "revision", 7)
    rr._remember_read(7)
    monkeypatch.setitem(rr._OBS, "revision", 8)
    assert rr._ref_still_means(7, "page:0:9")
    assert not rr._ref_still_means(7, "page:0:3")
    monkeypatch.setitem(rr._OBS, "read_complete", False)
    assert not rr._ref_still_means(7, "page:0:9")


def test_one_of_several_buttons_with_the_same_name_keeps_the_strict_rule(monkeypatch):
    """A list where every row has a 「刪除」: after the first row goes, the next row's
    button sits where the first was - same kind, same name, same place. The old ref must
    not press it (review, 2026-11-11)."""
    from app.browser import runtime_router as rr

    first = {"source": "uia", "ref": "page:0:9", "role": "button", "name": "刪除", "bounds": [400, 200, 460, 230]}
    second = {"source": "uia", "ref": "page:0:14", "role": "button", "name": "刪除", "bounds": [400, 260, 460, 290]}
    monkeypatch.setitem(rr._SEEN, "controls", {})
    monkeypatch.setitem(rr._OBS, "fused_elements", [first, second])
    monkeypatch.setitem(rr._OBS, "revision", 8)
    rr._remember_read(8)
    # The first row was deleted; the second row's button moved up into its ref and place.
    monkeypatch.setitem(rr._OBS, "fused_elements", [{**second, "ref": "page:0:9", "bounds": first["bounds"]}])
    monkeypatch.setitem(rr._OBS, "revision", 9)
    assert not rr._ref_still_means(8, "page:0:9")
    # Nothing moved but there are still two of them: not told apart either.
    monkeypatch.setitem(rr._OBS, "fused_elements", [first, second])
    assert not rr._ref_still_means(8, "page:0:9")
    assert rr._ref_still_means(9, "page:0:9")                     # the current read is always good


def test_openai_and_claude_shapes():
    content = json.dumps(BIG, ensure_ascii=False)
    openai = [{"role": "system", "content": "s"}]
    claude = [{"role": "user", "content": "幫我填表"}]
    for i in range(4):
        openai.append({"role": "assistant", "content": None, "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "browser_snapshot", "arguments": "{}"}}]})
        openai.append({"role": "tool", "tool_call_id": f"c{i}", "content": content})
        claude.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}",
                                                           "name": "desktop_snapshot", "input": {}}]})
        claude.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}",
                                                      "content": content, "is_error": False}]})
    assert cc.stub_old_page_reads(openai) == 2 and cc.stub_old_page_reads(claude) == 2
    tool_msgs = [m for m in openai if m["role"] == "tool"]
    assert cc.STUB_NOTE in tool_msgs[0]["content"] and tool_msgs[-1]["content"] == content
    assert json.loads(tool_msgs[0]["content"])["stale"] is True                  # still valid JSON for the API
    results = [b for m in claude if isinstance(m["content"], list) for b in m["content"] if b["type"] == "tool_result"]
    assert cc.STUB_NOTE in results[1]["content"] and results[2]["content"] == content
    assert results[0]["tool_use_id"] == "t0" and results[0]["is_error"] is False  # the pairing is kept


def _read(name, **more):
    return {"role": "user", "parts": [{"functionResponse": {"name": name, "response": {**BIG, **more}}}]}


def _stale(msg):
    return [bool(p["functionResponse"]["response"].get("stale")) for p in msg["parts"]]


def test_reads_the_model_has_not_seen_yet_are_never_replaced():
    """Three reads asked for in one round: 「the newest two」 dropped the first before the
    model had read it (review, 2026-11-11)."""
    msgs = _gemini(3)
    msgs.append({"role": "user", "parts": [
        {"functionResponse": {"name": "browser_snapshot", "response": {**BIG, "n": "a"}}},
        {"functionResponse": {"name": "browser_inspect_form", "response": {**BIG, "n": "b"}}},
        {"functionResponse": {"name": "browser_find_candidates", "response": {**BIG, "n": "c"}}}]})
    cc.stub_old_page_reads(msgs)
    assert _stale(msgs[-1]) == [False, False, False]


def test_a_failed_read_keeps_its_reason_and_is_not_one_of_the_newest():
    msgs = _gemini(3)
    failed = {"role": "user", "parts": [{"functionResponse": {"name": "browser_snapshot", "response": {
        "success": False, "error_type": "page_understanding_unavailable", "summary": "這一頁讀不到"}}}]}
    msgs.insert(len(msgs) - 2, failed)                        # between the newest reads
    msgs.append(_read("browser_type"))                        # the round the model has not seen
    cc.stub_old_page_reads(msgs)
    assert failed["parts"][0]["functionResponse"]["response"]["error_type"] == "page_understanding_unavailable"
    reads = [p["functionResponse"]["response"] for m in msgs for p in m.get("parts", [])
             if p.get("functionResponse", {}).get("name") == "browser_snapshot" and m is not failed]
    assert [bool(r.get("stale")) for r in reads] == [True, False, False]     # two that WORKED stay


def test_a_look_at_another_window_does_not_push_the_pages_reads_out():
    msgs = [{"role": "user", "parts": [{"text": "系統提示"}]}]
    msgs += [_read("browser_snapshot", n=1), _read("browser_snapshot", n=2),
             _read("desktop_snapshot", n=3), _read("desktop_snapshot", n=4), _read("phone_screen", n=5),
             {"role": "user", "parts": [{"functionResponse": {"name": "browser_type",
                                                              "response": {"success": True}}}]}]
    assert cc.stub_old_page_reads(msgs) == 0
