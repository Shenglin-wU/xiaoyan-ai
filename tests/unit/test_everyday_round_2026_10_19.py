"""Helpers of the 2026-10-19 everyday tools, offline."""

from __future__ import annotations


def test_page_numbers_are_read_the_way_people_say_them():
    from app.tools.pdf_print import _page_list

    assert _page_list("1,3,5-7", 10) == [0, 2, 4, 5, 6]
    assert _page_list("第2到4頁", 10) == [1, 2, 3]
    assert _page_list("最後一頁", 5) == [4]
    assert _page_list("12", 5) == []


def test_currency_names_become_codes():
    from app.tools.money_tw import _code

    assert _code("美金") == "USD" and _code("日幣") == "JPY" and _code("eur") == "EUR" and _code("火星幣") == ""


def test_invoice_prizes_follow_the_printed_rules():
    from app.agent import invoice_lottery as il

    period = {"special": "89996565", "grand": "91098182", "first": ["54348835", "44991397"]}
    assert il.check("89996565", period)["prize"] == "特別獎"
    assert il.check("91098182", period)["prize"] == "特獎"
    assert il.check("54348835", period)["prize"] == "頭獎"
    assert il.check("12348835", period)["prize"] == "三獎"
    assert il.check("00000835", period)["prize"] == "六獎"
    assert il.check("835", period)["maybe"] is True
    assert il.check("11111111", period)["won"] is False


def test_the_numbers_page_is_parsed_with_split_spans():
    from app.agent import invoice_lottery as il

    html = ('<a class="etw-on" href="index.html" title="115年07-08月中獎號碼單">x</a>'
            "<td>特別獎</td><td><span>89996565</span></td><td>特獎</td><td>91098182</td>"
            "<td>頭獎</td><td><span>54348</span><span>835</span> <span>44991</span><span>397</span></td>"
            "領獎期間自115年10月06日起至116年01月05日止")
    got = il.parse(html)
    assert got["period"] == "115年07-08月" and got["first"] == ["54348835", "44991397"]


def test_locking_and_cancelling_do_not_ask_but_shutting_down_does():
    from app.agent import safety

    assert not safety.evaluate("system_power", {"action": "lock"}).get("requires_confirmation")
    assert not safety.evaluate("system_power", {"action": "cancel"}).get("requires_confirmation")
    assert safety.evaluate("system_power", {"action": "shutdown"}).get("requires_confirmation")
    assert safety.evaluate("print_file", {"path": "x.pdf"}).get("requires_confirmation")
