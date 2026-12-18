"""合約日期守門：讀出來、列給你看、你點頭才排。

An estate agent's week runs on dates buried in a PDF nobody re-reads — 斡旋有效期,
簽約, 用印, 完稅, 交屋, 租約起訖, 專任委託期限 — and missing one costs money or a client.

The thing that makes this safe to have at all is that it does NOT act on what it
read. It shows every date WITH the line it came from and stops; a reminder for a date
小言 misread is worse than no reminder, because it will be trusted.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.agent import contract_dates

CONTRACT = """不動產買賣契約書
一、買賣雙方於民國115年3月5日簽約，並約定於115年3月20日用印。
二、完稅日期為115年4月10日，交屋日訂於民國115年5月15日前完成點交。
三、本要約書之斡旋有效期限至115年12月1日止。
四、買方應於2027/4/25前給付第二期價金。
租賃部分：租賃期間自115年6月1日起至117年5月31日止。
專任委託期限：115/3/1 至 116/6/30。
（打錯的日期：115年2月30日）
"""


def _labels() -> dict[str, str]:
    return {f.on.isoformat(): f.label for f in contract_dates.find_dates(CONTRACT)}


# --------------------------------------------------------------- reading the date

def test_民國_years_are_read_as_years():
    """115年3月5日 is 2026-03-05. It is the normal form on these documents."""
    assert "2026-03-05" in _labels()


def test_western_and_slash_forms_are_read_too():
    labels = _labels()
    assert "2027-04-25" in labels          # 2027/4/25
    assert "2026-03-01" in labels          # 115/3/1


def test_a_date_that_does_not_exist_is_not_a_date():
    """115年2月30日 is a typo, and inventing 3月2日 from it would be worse."""
    assert not [f for f in contract_dates.find_dates(CONTRACT) if f.on.month == 2]


# --------------------------------------------------------------- what the date IS

@pytest.mark.parametrize("day, label", [
    ("2026-03-05", "簽約"),
    ("2026-03-20", "用印"),
    ("2026-04-10", "完稅"),
    ("2026-05-15", "交屋"),
    ("2026-12-01", "斡旋有效期限"),
    ("2027-04-25", "付款"),
    ("2026-06-01", "租約起日"),
    ("2028-05-31", "租約到期"),
    ("2027-06-30", "委託期限屆滿"),
])
def test_each_date_is_named_by_the_nearest_word(day, label):
    """Taking the first cue in list order that appeared anywhere in the window put
    「完稅」 on the signing date and 「斡旋」 on the handover date."""
    assert _labels()[day] == label


def test_a_label_after_the_date_counts_but_not_across_a_comma():
    """「於<date>用印」 names the date it follows; 「完稅日期為<date>，交屋日…」 does not."""
    assert _labels()["2026-03-20"] == "用印"
    assert _labels()["2026-04-10"] == "完稅"


def test_a_range_connector_describes_the_date_it_precedes():
    """「自 A 起至 B 止」: 起至 belongs to B. It was stealing A's label."""
    assert _labels()["2026-06-01"] == "租約起日"
    assert _labels()["2028-05-31"] == "租約到期"


def test_every_date_carries_the_line_it_came_from():
    for found in contract_dates.find_dates(CONTRACT):
        assert found.quote, "the owner has to be able to check it"


def test_dates_already_past_are_separated_out():
    found = contract_dates.find_dates(CONTRACT)
    ahead = contract_dates.upcoming(found, today=date(2026, 9, 6))
    assert {f.on.isoformat() for f in ahead} == {
        "2026-12-01", "2027-04-25", "2027-06-30", "2028-05-31"}


# ------------------------------------------------------------------- the skill

def test_it_lists_and_stops_rather_than_booking(tmp_path, monkeypatch):
    from app.agent.skills import contract_watch

    booked = []
    from app.routines import store
    monkeypatch.setattr(store, "create_once", lambda **kw: booked.append(kw))
    monkeypatch.setattr(contract_watch, "_read", contract_watch._read)

    class _Result:
        success, error_type = True, ""
        data = {"content": CONTRACT}

    from app.agent import executor
    monkeypatch.setattr(executor, "run_tool", lambda *a, **k: _Result())

    said = contract_watch.run(r"看一下 C:\x\合約.txt 的重要日期", "conv-ct")["friendly_message"]
    assert "原文：" in said, "the line each date came from is the point"
    assert "說「排」" in said
    assert booked == [], "nothing is scheduled until the owner has checked the list"


def test_saying_no_clears_the_list_without_booking(monkeypatch):
    from app.agent.skills import contract_watch
    from app.routines import store

    monkeypatch.setattr(store, "create_once", lambda **kw: pytest.fail("must not book"))
    contract_watch._remember("conv-no", [{"date": "2030-01-01", "label": "交屋"}], "x")
    said = contract_watch.run("不用", "conv-no")["friendly_message"]
    assert "先不排" in said
    assert contract_watch._pending({"conversation_id": "conv-no"}) == []


def test_confirming_books_only_the_dates_still_ahead(monkeypatch):
    from app.agent.skills import contract_watch
    from app.routines import store

    booked = []
    monkeypatch.setattr(store, "create_once",
                        lambda **kw: booked.append(kw["title"]) or {"id": 1})
    contract_watch._remember("conv-yes", [
        {"date": "2030-01-01", "label": "交屋"},
        {"date": "2000-01-01", "label": "早就過了"},
    ], "x")
    said = contract_watch.run("排", "conv-yes")["friendly_message"]
    assert booked == ["交屋"]
    assert "1 個已經過了" in said, "say what was skipped rather than quietly dropping it"


def test_a_short_yes_is_only_a_confirmation_when_a_list_is_waiting():
    from app.agent.skills import contract_watch

    assert contract_watch._eligible("排", {"conversation_id": "conv-empty"}) is False


def test_it_is_registered_and_reachable():
    from app.agent.skills import registry as skill_registry

    skill_registry.ensure_loaded()
    assert skill_registry.get("contract_watch") is not None
    assert skill_registry.get_executor("run_contract_watch") is not None


# --------------------------------------------------- the offer has to be real

THREE = [
    {"date": "2030-01-01", "label": "交屋", "kind": "handover", "quote": "原文A"},
    {"date": "2030-02-01", "label": "完稅", "kind": "tax_clear", "quote": "原文B"},
    {"date": "2030-03-01", "label": "租約到期", "kind": "lease_end", "quote": "原文C"},
]


def _waiting(conversation_id):
    from app.agent.skills import contract_watch

    contract_watch._remember(conversation_id, [dict(x) for x in THREE], "p")
    return contract_watch


def test_saying_one_is_wrong_takes_it_off_the_list():
    """The reply invites 「有哪個我讀錯了，直接跟我說是哪一個」 and nothing
    answered it — an offer with nothing behind it."""
    cw = _waiting("drop1")
    said = cw.run("第三個讀錯了", "drop1")["friendly_message"]
    assert "租約到期" in said
    left = {i["label"] for i in cw._pending({"conversation_id": "drop1"})}
    assert left == {"交屋", "完稅"}


def test_a_date_can_be_named_instead_of_numbered():
    cw = _waiting("drop2")
    cw.run("完稅那個不對", "drop2")
    left = {i["label"] for i in cw._pending({"conversation_id": "drop2"})}
    assert left == {"交屋", "租約到期"}


def test_only_what_was_named_gets_booked(monkeypatch):
    """「只排交屋」 booked all three. Asking for one and getting three is worse
    than being asked again."""
    from app.routines import store

    booked = []
    monkeypatch.setattr(store, "create_once", lambda **kw: booked.append(kw["title"]))
    cw = _waiting("only1")
    cw.run("只排交屋", "only1")
    assert booked == ["交屋"]


def test_all_of_them_still_books_all_of_them(monkeypatch):
    from app.routines import store

    booked = []
    monkeypatch.setattr(store, "create_once", lambda **kw: booked.append(kw["title"]))
    cw = _waiting("all1")
    cw.run("排", "all1")
    assert len(booked) == 3


def test_an_unclear_correction_asks_which_one():
    cw = _waiting("huh")
    said = cw.run("有一個不對", "huh")["friendly_message"]
    assert "哪一個" in said
    assert len(cw._pending({"conversation_id": "huh"})) == 3, "nothing is dropped on a guess"
