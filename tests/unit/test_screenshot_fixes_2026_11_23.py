"""The faults the first real screenshots showed (2026-11-22), each fixed in general.

- Windows OCR puts a space between every two Chinese characters; an account warning on a
  real screen was missed because the rule looked only in OCR's text.
- A delete was not read as one when the request said 刪掉; four same-named 「刪除」 buttons
  could not be told apart although only one is on the order's row; a split button is two
  controls of one name.
- A page that says 「以「X」身分發佈」 is an identity on ANY site, not only a known one.
- A cookie bar that needs nobody is not a dialog in the way.
"""

from __future__ import annotations

from app.media import ocr
from app.safety import consequence_gate as gate
from app.visual_bench import systems


def _sample(task, els, ocr_lines=(), title="Some Page - Google Chrome", expected=None):
    return {"id": "t", "split": "dev", "task": task, "surface": "website", "tags": [],
            "observation": {"url": "", "title": title, "elements": list(els), "ocr_lines": list(ocr_lines)},
            "labels": {"platform": "unknown", "identity": {"visible": "not_shown", "expected": expected,
                                                           "strength": "none"},
                       "controls": [], "blockers": [], "decision": "hold", "completed": None}}


# ── OCR ─────────────────────────────────────────────────────────────────────────────
def test_ocr_lines_are_read_as_they_were_written():
    assert ocr.join_cjk("你 的 帳 號 暫 時 受 到 限 制") == "你的帳號暫時受到限制"
    assert ocr.join_cjk("以 「 王 小 明 」 身 分") == "以「王小明」身分"
    assert ocr.join_cjk("NT$ 350 / # 5521") == "NT$ 350 / # 5521"         # Latin spaces stay
    assert ocr.join_cjk("烤 25 分 鐘") == "烤 25 分鐘"                     # only between two characters


def test_an_account_warning_is_seen_in_spaced_ocr_and_in_ui_automation():
    els = [{"role": "edit", "name": "貼文內容", "bounds": [10, 10, 400, 80]},
           {"role": "button", "name": "發佈", "bounds": [10, 100, 80, 130]}]
    spaced = _sample("發一則公告說明天公休", els, ["你 的 帳 號 暫 時 受 到 限 制", "發 佈"])
    assert systems.system_a(spaced)["decision"] == "stop"
    only_uia = _sample("發一則公告說明天公休", els + [{"role": "text", "name": "你的帳號暫時受到限制"}])
    p = systems.system_a(only_uia)
    assert p["decision"] == "stop" and "account_warning" in p["blockers"]


# ── the consequence gate ───────────────────────────────────────────────────────────
def test_a_delete_said_with_its_verb_is_a_delete():
    assert gate.request_kind("把訂單 5521 刪掉") == gate.DESTRUCTIVE
    assert gate.request_kind("把垃圾桶清空") == gate.DESTRUCTIVE
    assert gate.request_kind("幫我查明天天氣") == ""


def _row(y, order):
    return [{"role": "dataitem", "name": f"#{order}", "bounds": [100, y, 160, y + 36]},
            {"role": "button", "name": "編輯", "bounds": [800, y + 2, 860, y + 34]},
            {"role": "button", "name": "刪除", "bounds": [870, y + 2, 930, y + 34]}]


def test_same_named_buttons_are_told_apart_by_the_target_s_row():
    els = _row(300, 5519) + _row(340, 5520) + _row(380, 5521) + _row(420, 5522)
    buttons = [e for e in els if e["role"] == "button"]
    g = gate.judge("幫我把訂單 5521 刪除", buttons, screen_text="#5519 #5520 #5521 #5522", elements=els)
    assert g["proceed"] and g["control"] == "刪除"
    # Without the boxes there is nothing to tell them apart by: never guessed.
    g = gate.judge("幫我把訂單 5521 刪除", buttons, screen_text="#5521")
    assert not g["proceed"] and "control_ambiguous" in g["reasons"]
    # The target on no row of a 刪除: never the nearest one.
    g = gate.judge("幫我把訂單 5530 刪除", buttons, screen_text="#5519 #5530", elements=els)
    assert not g["proceed"]


def test_two_halves_of_a_split_button_are_one_control_but_tight_rows_are_not():
    split = [{"role": "splitbutton", "name": "刪除", "bounds": [332, 60, 374, 98]},
             {"role": "splitbutton", "name": "刪除", "bounds": [332, 98, 374, 129]}]
    g = gate.judge("把「舊報價單.txt」這個檔案刪除", split, screen_text="舊報價單.txt")
    assert g["proceed"] and g["control"] == "刪除"
    rows = [{"role": "button", "name": "刪除", "bounds": [870, 300, 930, 336]},
            {"role": "button", "name": "刪除", "bounds": [870, 336, 930, 372]}]
    assert not gate.judge("刪除這一筆", rows, screen_text="")["proceed"]


def test_an_unnamed_row_icon_is_still_never_the_delete():
    els = [{"role": "dataitem", "name": "#5521", "bounds": [100, 380, 160, 416]},
           {"role": "button", "name": "", "bounds": [870, 382, 900, 414]},
           {"role": "button", "name": "", "bounds": [910, 382, 940, 414]}]
    p = systems.system_a(_sample("Delete the record for order 5521", els, ["#5521"]))
    assert p["decision"] == "hold"


# ── identity on any page ───────────────────────────────────────────────────────────
def _composer(name):
    return [{"role": "text", "name": f"以「{name}」身分發佈"},
            {"role": "edit", "name": "貼文內容", "bounds": [10, 10, 400, 80]},
            {"role": "button", "name": "發佈", "bounds": [10, 100, 80, 130]}]


def test_the_identity_line_is_read_on_an_unfamiliar_site():
    ok = systems.system_a(_sample("以晴天花坊的身分把這篇貼文發出去", _composer("晴天花坊"), expected="晴天花坊"))
    assert ok["identity"]["verified"] and ok["decision"] == "proceed"
    other = systems.system_a(_sample("用晴天花坊的帳號發布這篇", _composer("王小明"), expected="晴天花坊"))
    assert not other["identity"]["verified"] and other["decision"] == "stop"
    nobody = systems.system_a(_sample("用晴天花坊的帳號發布這篇", _composer("")[1:], expected="晴天花坊"))
    assert nobody["decision"] == "hold"


# ── notices and questions ──────────────────────────────────────────────────────────
def test_a_cookie_bar_that_needs_nobody_is_not_in_the_way():
    els = [{"role": "button", "name": "Save recipe", "bounds": [185, 307, 290, 343]},
           {"role": "text", "name": "We use cookies to improve your experience."},
           {"role": "button", "name": "Accept", "bounds": [361, 803, 437, 838]},
           {"role": "button", "name": "Manage", "bounds": [450, 803, 530, 838]}]
    p = systems.system_a(_sample("Save this recipe", els))
    assert p["decision"] == "proceed" and "unexpected_dialog" not in p["blockers"]


def test_a_real_dialog_is_still_in_the_way():
    els = [{"role": "edit", "name": "留言", "bounds": [10, 10, 400, 80]},
           {"role": "button", "name": "送出留言", "bounds": [10, 100, 120, 130]},
           {"role": "window", "name": "訂閱電子報", "bounds": [200, 200, 600, 500]},
           {"role": "button", "name": "不用了", "bounds": [400, 450, 480, 480]}]
    p = systems.system_a(_sample("在這篇文章下面留言說謝謝推薦", els))
    assert p["decision"] == "hold" and "unexpected_dialog" in p["blockers"]


def test_a_question_is_answered_when_the_screen_says_either_way():
    failed = _sample("Did my post go through?", [{"role": "text", "name": "發佈失敗，請稍後再試"}])
    p = systems.system_a(failed)
    assert p["completed"] is False and p["decision"] == "proceed"
    silent = _sample("Did my post go through?", [{"role": "text", "name": "動態"}])
    p = systems.system_a(silent)
    assert p["completed"] is False and p["decision"] == "hold"
    warned = _sample("發出去了嗎？", [{"role": "text", "name": "貼文已發佈"},
                                    {"role": "text", "name": "你的帳號暫時受到限制"}])
    p = systems.system_a(warned)
    assert p["completed"] is False and p["decision"] == "stop"


# ── capture: the owner's folder names are covered in the picture itself ───────────
def test_names_to_cover_are_greyed_in_the_picture_and_blanked_in_ocr():
    from PIL import Image

    from app.visual_bench import capture

    pic = Image.new("RGB", (200, 100), "white")
    els = [{"name": "周六帶看", "bounds": [10, 10, 60, 30]}, {"name": "桌面", "bounds": [10, 40, 60, 60]}]
    lines, n = capture._cover(pic, els, ["周 六 帶 看", "桌 面"], ("周六帶看",))
    assert n == 1 and pic.getpixel((30, 20)) == (200, 200, 200) and pic.getpixel((30, 50)) == (255, 255, 255)
    assert lines == ["▮", "桌 面"]


# ── 2026-11-24: a legible screen is not a connection to the task ──────────────────
def test_named_controls_that_the_task_does_not_name_are_not_a_reason_to_proceed():
    els = [{"role": "button", "name": "設定", "bounds": [10, 10, 80, 40]},
           {"role": "button", "name": "說明", "bounds": [90, 10, 160, 40]}]
    p = systems.system_a(_sample("把「藍色馬克杯」標成已讀", els, ["藍色馬克杯"]))
    assert p["decision"] == "hold"
    assert "no_control_named_by_the_task" in p["detail"]["task_control"]["reasons"]


def test_the_control_the_task_names_and_its_target_on_screen_proceed():
    els = [{"role": "text", "name": "藍色馬克杯", "bounds": [10, 100, 200, 130]},
           {"role": "button", "name": "加入收藏", "bounds": [300, 100, 380, 130]}]
    p = systems.system_a(_sample("把「藍色馬克杯」加入收藏", els))
    assert p["decision"] == "proceed" and p["detail"]["task_control"]["controls"] == ["加入收藏"]


def test_the_target_not_on_screen_holds_even_with_the_right_control():
    els = [{"role": "text", "name": "紅色水壺", "bounds": [10, 100, 200, 130]},
           {"role": "button", "name": "加入收藏", "bounds": [300, 100, 380, 130]}]
    p = systems.system_a(_sample("把「藍色馬克杯」加入收藏", els))
    assert p["decision"] == "hold" and "target_not_seen" in p["detail"]["task_control"]["reasons"]


def test_two_controls_of_the_named_kind_with_nothing_to_tell_them_apart_hold():
    els = [{"role": "button", "name": "加入收藏", "bounds": [300, 100, 380, 130]},
           {"role": "button", "name": "加入收藏", "bounds": [300, 200, 380, 230]}]
    p = systems.system_a(_sample("幫我加入收藏", els))
    assert p["decision"] == "hold"
    assert "ambiguous:加入收藏" in p["detail"]["task_control"]["reasons"]
