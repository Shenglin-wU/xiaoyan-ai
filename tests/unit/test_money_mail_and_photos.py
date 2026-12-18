"""Three pain points ordinary people meet (owner chose them, 2026-11-15): money that keeps
going out after a free trial, a Gmail too full to receive mail, and iPhone photos nothing
opens. Nothing here opens the owner's Gmail: the browser is the test's own stand-in."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from app.agent import safety, tool_selection, turn_context
from app.mail import gmail, money_mail
from app.tools import file_work
from app.tools import mail as mail_tools

ROWS = [
    "未讀取， Netflix, 你的會員資格已續訂, 11/3, 我們已向你收取 NT$390 的月費",
    "Netflix, 收據：Netflix 月費, 10/3, NT$390 已扣款",
    "Netflix, 收據：Netflix 月費, 9/3, NT$390 已扣款",
    "Canva, 你的 Canva Pro 免費試用即將結束, 11/12, 試用將在 3 天後結束，之後每月 NT$350",
    "蝦皮購物, 訂單已成立, 11/1, 感謝你的購買 NT$1,299",
    "Google Play, 訂閱收據, 10/28, YouTube Premium 訂閱 NT$199",
    "王小明, 明天看屋時間, 11/14, 下午兩點可以嗎",
]


def test_money_that_keeps_going_out_is_found_and_trials_ending_come_first():
    found = money_mail.subscriptions(ROWS)
    names = [s["service"] for s in found]
    assert names[0] == "Canva" and found[0]["kind"] == "試用快到期"
    netflix = next(s for s in found if s["service"] == "Netflix")
    assert netflix["kind"] == "定期扣款" and netflix["months_seen"] == 3 and "NT$390" in netflix["amounts"]
    assert "Google Play" in names                       # 訂閱 said in the words
    assert "蝦皮購物" not in names and "王小明" not in names   # one purchase, and a person


def test_parcels_and_a_free_plan_are_not_money_going_out():
    """Measured on the owner's real Gmail (2026-11-15): pickup receipts from a parcel shop
    in two months were called 「定期扣款」, a FREE plan's welcome mail 「可能是訂閱」."""
    rows = ["蝦皮店到店 , 蝦皮店到店代收款繳款證明 , 含有附件， 10月25日 , 您的收據資訊如下: 取件完成時間: "
            "2026-10-25 取件店名: 楊梅環南 蝦皮訂單編號: 2610217F 包裹配送碼: TW268",
            "未讀取， 蝦皮店到店 , 蝦皮店到店代收款繳款證明 , 含有附件， 11月5日 , 您的收據資訊如下: 取件完成時間: "
            "2026-11-05 蝦皮訂單編號: 2611039 包裹配送碼: TW264",
            "SignService , Welcome to SignService , 10月29日 , Your plan: SignService FREE. Log in and use the platform",
            "Adobe , Your plan renews soon , 11/2, Creative Cloud plan US$22.99"]
    names = [s["service"] for s in money_mail.subscriptions(rows)]
    assert names == ["Adobe"]


def test_google_ones_storage_page_is_read_with_its_parts():
    page = ("你有 15 GB 的儲存空間\n已使用 5.4 GB (共 15 GB)\n儲存空間詳情\n"
            "Google 雲端硬碟4.41 GB\nGmail0.55 GB\nGoogle 相簿0.42 GB\n升級至 100 GB，每月只要 每月$65。")
    got = money_mail.storage(page)
    assert got["used"] == "5.4 GB" and got["total"] == "15 GB" and got["percent"] == 36
    assert [p["name"] for p in got["parts"]] == ["雲端硬碟", "Gmail", "相簿"]


@pytest.mark.parametrize("text,expected", [
    ("…已使用 14.2 GB (94%)…", {"used": "14.2 GB", "percent": 94}),
    ("14.2 GB of 15 GB used", {"used": "14.2 GB", "total": "15 GB", "percent": 95}),
    ("沒有說", {})])
def test_how_full_the_account_is_read_from_the_page(text, expected):
    got = money_mail.storage(text)
    for k, v in expected.items():
        assert got[k] == v
    if not expected:
        assert got == {}


class FakeGmail:
    def __init__(self, rows_by_query, text="已使用 14.2 GB (94%)"):
        self.rows_by_query, self.text = rows_by_query, text

    def __call__(self, br, query, account="", *, more=False):
        rows = self.rows_by_query.get(query, [])
        return {"ok": True, "empty": not rows, "lines": rows, "shown": len(rows), "total": None,
                "storage": money_mail.storage(self.text)}


@pytest.fixture
def asked(monkeypatch):
    monkeypatch.setattr(gmail, "Browser", lambda: object())
    turn_context.set_owner_text("我有哪些訂閱每個月在扣錢？")
    yield
    turn_context.set_owner_text("")


def test_the_subscription_tool_names_them_and_never_says_cancelled(asked, monkeypatch):
    monkeypatch.setattr(gmail, "read_list", FakeGmail({money_mail.SUBSCRIPTION_QUERY: ROWS}))
    out = mail_tools._subscriptions({})
    assert out.success and "Canva" in out.summary and "Netflix" in out.summary
    assert "不會幫他取消付款" in out.summary and "蝦皮" not in out.summary


def test_mail_is_not_opened_unless_the_owner_asked_about_money_or_mail(monkeypatch):
    turn_context.set_owner_text("幫我做一份簡報")
    assert not mail_tools._subscriptions({}).success
    for said in ("我有哪些訂閱在扣錢", "免費試用會不會被扣款", "我的 Gmail 滿了收不到信"):
        turn_context.set_owner_text(said)
        assert turn_context.owner_asked_about_mail(), said
    turn_context.set_owner_text("")


class FakeOne:
    """Google One's storage page, as read on the owner's account."""

    def __init__(self, page):
        self.page, self.opened = page, []

    def open(self, url):
        self.opened.append(url)
        return True

    def sleep(self, _s):
        pass

    def text(self):
        return self.page, "https://one.google.com/storage"


def test_the_space_tool_says_how_full_and_what_is_biggest(monkeypatch):
    turn_context.set_owner_text("我的 Gmail 空間滿了收不到信")
    one = FakeOne("已使用 14.2 GB (共 15 GB)\nGmail9.1 GB\nGoogle 雲端硬碟4.0 GB\nGoogle 相簿1.1 GB")
    monkeypatch.setattr(gmail, "Browser", lambda: one)
    big = ["公司, 2025 活動照片全集, 3/2, 附件 48 MB", "我, 合約掃描檔, 1/5, 附件"]
    monkeypatch.setattr(gmail, "read_list", FakeGmail({"larger:20M": big}))
    out = mail_tools._space({})
    assert out.success and "14.2 GB / 15 GB（95%）" in out.summary and "20 MB 以上的信 2 封" in out.summary
    assert "Gmail 9.1 GB" in out.summary and "最佔空間的是" not in out.summary
    assert "gmail_organize" in out.summary and out.data["buckets"][0]["examples"]
    assert one.opened[0].startswith("https://one.google.com/storage")
    turn_context.set_owner_text("")


def test_when_the_drive_takes_the_room_clearing_mail_is_not_the_advice(monkeypatch):
    turn_context.set_owner_text("我的 Gmail 空間是不是快滿了")
    one = FakeOne("已使用 5.4 GB (共 15 GB)\nGoogle 雲端硬碟4.41 GB\nGmail0.55 GB\nGoogle 相簿0.42 GB")
    monkeypatch.setattr(gmail, "Browser", lambda: one)
    monkeypatch.setattr(gmail, "read_list", FakeGmail({}))
    out = mail_tools._space({})
    assert "最佔空間的是雲端硬碟，不是信" in out.summary and "空間還沒滿" in out.summary
    turn_context.set_owner_text("")


def test_reading_is_read_only_in_safety():
    for tool in ("gmail_subscriptions", "gmail_space", "photos_to_jpg"):
        assert not safety.evaluate(tool, {}).get("requires_confirmation"), tool


@pytest.mark.parametrize("said,family", [("我有哪些訂閱每個月在扣錢", "mail"), ("Gmail 空間快滿了", "mail"),
                                         ("iPhone 的 HEIC 照片在電腦打不開", "media")])
def test_the_words_bring_the_tools(said, family):
    assert family in tool_selection.select_families(said, {}, "t")


# ── iPhone photos ────────────────────────────────────────────────────────────

@pytest.fixture
def phone_photos(tmp_path, monkeypatch):
    from pillow_heif import register_heif_opener

    register_heif_opener()
    folder = tmp_path / "iPhone照片"
    (folder / "舊的").mkdir(parents=True)
    for name, colour in (("IMG_0001.HEIC", (200, 20, 20)), ("IMG_0002.heic", (20, 200, 20))):
        Image.new("RGB", (120, 80), colour).save(folder / name)
    Image.new("RGB", (60, 40), (20, 20, 200)).save(folder / "舊的" / "IMG_0003.heic")
    Image.new("RGB", (10, 10)).save(folder / "already.jpg")
    for name in ("can_read", "can_write", "can_create_new"):
        monkeypatch.setattr(file_work.workspace_policy, name, lambda p: True)
    return folder


def test_a_folder_of_iphone_photos_becomes_jpg_and_the_originals_stay(phone_photos):
    out = file_work._photos_to_jpg({"folder": str(phone_photos)})
    assert out.success and out.verified and "2 張" in out.summary and "沒動" in out.summary
    for stem in ("IMG_0001", "IMG_0002"):
        with Image.open(phone_photos / f"{stem}.jpg") as im:
            assert im.format == "JPEG" and im.size == (120, 80)
        assert any(p.stem == stem and p.suffix.lower() == ".heic" for p in phone_photos.iterdir())
    assert not (phone_photos / "舊的" / "IMG_0003.jpg").exists()          # not asked for subfolders
    again = file_work._photos_to_jpg({"folder": str(phone_photos), "subfolders": True})
    assert again.success and (phone_photos / "舊的" / "IMG_0003.jpg").exists()
    assert (phone_photos / "IMG_0001_1.jpg").exists()                       # never over an existing file


def test_into_another_folder_and_nothing_to_convert(phone_photos, tmp_path):
    out_dir = tmp_path / "轉好的"
    out = file_work._photos_to_jpg({"paths": [str(phone_photos / "IMG_0001.HEIC")], "output_folder": str(out_dir)})
    assert out.success and (out_dir / "IMG_0001.jpg").exists() and out.data["local_path"]
    empty = tmp_path / "空的"
    empty.mkdir()
    assert file_work._photos_to_jpg({"folder": str(empty)}).error_type == "no_heic_photos"
