"""Anti-scam: a local second opinion, and never a guarantee.

Taiwan runs on LINE and SMS and the same handful of scripts do most of the damage.
The person asking is mid-decision and short of time, so the check is local, offline,
and reports signals with reasons.

The one sentence it must never produce is 「這是安全的」. A wrong reassurance from
someone's own assistant is worse than no answer.
"""

from __future__ import annotations

from app.agent import safety, scam_check


def test_the_common_scripts_are_recognised():
    scripts = [
        "您的包裹地址不完整無法配送，請立即點擊 http://bit.ly/xxq 補填資料",
        "【中信銀行】您的分期付款設定異常，請立即致電客服解除，否則帳戶將被凍結",
        "老師帶單保證獲利，加LINE進投資群組，USDT出金快速",
        "媽我手機掉了，這是我的新號碼，先幫我匯一筆錢",
        "我是刑事局檢察官，你的帳戶涉及洗錢，請配合監管帳戶",
        "請下載 AnyDesk 讓我遠端幫你處理，並提供簡訊驗證碼",
    ]
    for text in scripts:
        assert scam_check.analyse(text)["risk"] in ("high", "elevated"), text


def test_ordinary_messages_are_not_flagged():
    """The half that decides whether anyone keeps using this."""
    ordinary = [
        "明天下午三點開會，記得帶筆電",
        "您好，您在本行的定存將於下月到期，詳情請洽分行或官網",
        "媽，我今天晚點回家，不用等我吃飯",
        "您訂購的商品已出貨，預計明天送達，查詢請至官網訂單頁面",
        "記得幫我匯房租，謝謝",
        "我下週要去銀行辦定存，你要一起嗎",
    ]
    for text in ordinary:
        assert scam_check.analyse(text)["risk"] not in ("high", "elevated"), text


def test_every_signal_explains_itself():
    result = scam_check.analyse("請提供簡訊驗證碼並下載 AnyDesk 讓我遠端操作")
    assert result["signals"]
    for signal in result["signals"]:
        assert signal["reason"] and signal["evidence"], signal


def test_no_signals_is_never_reported_as_safe():
    summary = scam_check.summarise(scam_check.analyse("明天下午三點開會"))
    assert "不代表" in summary
    assert "一定安全" not in summary.replace("這不代表它一定安全", "")


def test_a_safety_claim_is_replaced_whole():
    """Substituting the phrase inside the sentence produced text that said the
    replacement twice and no longer parsed. A claim is made by a sentence."""
    softened = scam_check.soften_safety_claim("這封簡訊看起來是安全的。它請您去官網查詢。")
    assert "安全的" not in softened
    assert "官網查詢" in softened
    assert "不等於" in softened


def test_a_warning_is_left_alone():
    warning = "這則訊息有幾個很典型的詐騙特徵，我建議不要理它。"
    assert scam_check.soften_safety_claim(warning) == warning


def test_examining_content_is_a_read_not_an_action():
    """The keyword scan read the material itself: a scam SMS contains 分期付款, so
    「這是詐騙嗎」 stopped to ask permission before it could look — the one moment a
    person cannot afford a detour. Data is not a command."""
    verdict = safety.evaluate(
        "check_scam_signals",
        {"text": "【中信銀行】您的分期付款設定異常，請立即致電客服解除"},
        declared_risk="low", allowed_roots=None)
    assert verdict["requires_confirmation"] is False
    # Something that really acts is unaffected.
    assert safety.evaluate("file_delete", {"path": "C:/tmp/x"},
                           declared_risk="low", allowed_roots=None)["requires_confirmation"]


def test_asking_about_a_scam_is_recognised_as_work():
    """A new capability with no route is a capability with no tools."""
    from app.agent import task_complexity

    for text in ("這是詐騙嗎？", "這封簡訊安全嗎", "幫我看看這個連結有沒有問題",
                 "我收到這個訊息，是真的嗎"):
        assert task_complexity.classify(text).reason == "scam_check_requested", text
    for text in ("幫我查今天的新聞", "幫我寫一份防詐宣導文"):
        assert task_complexity.classify(text).reason != "scam_check_requested", text
