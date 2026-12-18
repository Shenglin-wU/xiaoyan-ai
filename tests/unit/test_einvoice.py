"""The e-invoice QR parser (2026-10-21)."""

from __future__ import annotations

import base64

from app.agent import einvoice

HEAD = "AB12345678" + "1151021" + "1234" + "00000064" + "0000006E" + "00000000" + "12345678" + "X" * 24


def test_the_left_code_gives_number_date_seller_and_total():
    inv = einvoice.parse_left(HEAD + ":**********:1:1:1:咖啡:2:55")
    assert inv["number"] == "AB12345678" and inv["date"] == "2026-10-21"
    assert inv["sales_amount"] == 100 and inv["total"] == 110 and inv["seller"] == "12345678"
    assert inv["items"] == [{"name": "咖啡", "quantity": 2, "unit_price": 55}]
    assert einvoice.period_label(inv["roc_date"]) == "115年09-10月"


def test_names_in_big5_and_base64_are_read():
    big5 = (HEAD + ":**********:1:1:0:").encode("ascii") + "便當".encode("big5") + b":1:90"
    assert einvoice.parse_left(big5.decode("latin-1"))["items"][0]["name"] == "便當"
    b64 = base64.b64encode("沙拉:1:120".encode("utf-8")).decode("ascii")
    inv = einvoice.parse_left(HEAD + ":**********:1:1:2:" + b64)
    assert inv["items"] == [{"name": "沙拉", "quantity": 1, "unit_price": 120}]


def test_what_is_not_an_invoice_is_refused():
    assert einvoice.parse_left("https://example.com/qr") is None
    assert einvoice.parse_left(HEAD.replace("1151021", "1151399")) is None     # no 13th month
    assert einvoice.parse_left(HEAD)["items"] == []                            # no item list printed


def test_items_that_did_not_fit_continue_in_the_right_code():
    found = einvoice.read([HEAD + ":**********:1:2:1:咖啡:1:55", "**蛋糕:1:55"])
    assert [i["name"] for i in found[0]["items"]] == ["咖啡", "蛋糕"]
    assert einvoice.items_text(found[0]["items"]) == "咖啡、蛋糕"


def test_two_receipts_in_one_photo_keep_their_own_items():
    a = HEAD + ":**********:1:2:1:咖啡:1:55"
    b = HEAD.replace("AB12345678", "CD87654321") + ":**********:1:2:1:便當:1:90"
    codes = [("**滷蛋:1:15", (1400, 300)), (b, (1000, 300)), ("**蛋糕:1:55", (400, 900)), (a, (100, 900))]
    found = {inv["number"]: [i["name"] for i in inv["items"]] for inv in einvoice.read(codes)}
    assert found == {"AB12345678": ["咖啡", "蛋糕"], "CD87654321": ["便當", "滷蛋"]}


def test_an_item_cut_between_the_two_codes_is_joined():
    big5 = (HEAD + ":**********:1:2:0:").encode("ascii") + "牛奶:1:65:吐".encode("big5")
    right = b"**" + "司:2:40".encode("big5")
    inv = einvoice.read([big5.decode("latin-1"), right.decode("latin-1")])[0]
    assert [(i["name"], i["quantity"]) for i in inv["items"]] == [("牛奶", 1), ("吐司", 2)]
    b64 = base64.b64encode("沙拉:1:120:湯:1:40".encode("utf-8")).decode("ascii")
    inv = einvoice.read([HEAD + ":**********:1:2:2:" + b64[:10], "**" + b64[10:]])[0]
    assert [i["name"] for i in inv["items"]] == ["沙拉", "湯"]
