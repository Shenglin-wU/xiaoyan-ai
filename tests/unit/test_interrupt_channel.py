"""Interrupt channel tests (開發指令 §1–§7): controller, cancel token threading,
publish abort, correction, visibility controller, voice interrupt."""

from app.agent import (cancel_token, cancellation, executor, interrupt_controller,
                       interrupt_intent, operation_visibility_controller as ovc)
from app.interfaces.input import voice_input


# --- interrupt controller ---
def test_plain_stop_cancels_task():
    cid = "ic-stop-1"
    cancellation.start(cid)
    r = interrupt_controller.handle(cid, "停")
    assert r["handled"] and r["type"] == interrupt_controller.CANCEL
    assert r["needs_followup_turn"] is False
    assert cancellation.is_cancelled(cid) is True
    assert "我會繼續處理" not in r["reply"]


# A 停 / 取消 buried inside a PASTED article must NOT be read as a cancel command:
# an interrupt is a short explicit instruction, never a large pasted body (§2/§3).
_STYLE_PASTE_WITH_STOP_WORD = (
    "請學習我的文章風格：\n\n"
    "做房仲每天最花時間的是帶看，累了會停下來喝咖啡再繼續\n\n"
    "專案卡住時我會先整理思緒，提醒自己慢慢來反而快\n\n"
    "週末我喜歡用影片分享每一筆成交背後的故事")


def test_pasted_article_with_stop_word_is_not_an_interrupt():
    # 停下來 / 卡住 / 每天 appear inside the pasted posts; none may hijack as cancel.
    intent = interrupt_intent.classify(_STYLE_PASTE_WITH_STOP_WORD)
    assert intent["is_interrupt"] is False
    assert intent["reason"] == "bulk_content_not_interrupt"


def test_controller_does_not_grab_style_paste_with_stop_word():
    r = interrupt_controller.handle("ic-paste-1", _STYLE_PASTE_WITH_STOP_WORD)
    assert r["is_interrupt"] is False and r["handled"] is False


def test_short_explicit_interrupts_still_fire_after_bulk_guard():
    # The bulk guard must not weaken real, short interrupt commands.
    assert interrupt_intent.classify("停")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("取消")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("先不要發")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("是楊梅，不是台北")["kind"] == interrupt_intent.CORRECT
    assert interrupt_intent.classify("等一下")["kind"] == interrupt_intent.PAUSE
    assert interrupt_intent.classify("去取消")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("請取消")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("幫我取消")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("取 消")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("停 止。")["kind"] == interrupt_intent.CANCEL
    assert interrupt_intent.classify("等 一 下")["kind"] == interrupt_intent.PAUSE


def test_abort_publish_revokes_authorization():
    cid = "ic-abort-1"
    cancellation.start(cid)
    r = interrupt_controller.handle(cid, "先不要發")
    assert r["type"] == interrupt_controller.ABORT_PUBLISH
    assert cancellation.publish_revoked(cid) is True
    assert cancellation.is_cancelled(cid) is True
    assert "不會送出" in r["reply"]


def test_correction_needs_followup_turn_and_pauses():
    cid = "ic-correct-1"
    cancellation.start(cid)
    r = interrupt_controller.handle(cid, "是楊梅，不是台北")
    assert r["type"] == interrupt_controller.CORRECT
    assert r["needs_followup_turn"] is True          # router runs a corrected turn
    assert cancellation.is_cancelled(cid) is True     # current strategy paused


def test_non_interrupt_passes_through():
    r = interrupt_controller.handle("ic-none", "幫我查民生街大樓均價")
    assert r["is_interrupt"] is False and r["handled"] is False


def test_current_generation_does_not_cancel_itself_as_new_task():
    cid = "ic-current-generation"
    cancellation.start(cid)
    generation = cancellation.generation(cid)

    r = interrupt_controller.handle(
        cid,
        "打開 Google",
        current_generation=generation,
    )

    assert r["is_interrupt"] is False
    assert r["task_running"] is False
    assert cancellation.is_cancelled(cid, generation=generation) is False


def test_resume_detection():
    assert interrupt_intent.is_resume("繼續剛才的任務") is True
    assert interrupt_intent.is_resume("幫我發文") is False


# --- cancel token threads into the executor (no new op after cancel) ---
def test_executor_short_circuits_when_cancelled():
    cid = "ic-exec-1"
    cancellation.start(cid)
    cancellation.request_cancel(cid)
    tok = cancel_token.CancelToken(cid)
    res = executor.run_tool("browser_get_url", {}, cancel_token=tok)
    assert res.success is False and res.error_type == "cancelled"
    assert res.executed is False


def test_cancel_token_throw():
    cid = "ic-throw-1"
    cancellation.start(cid)
    tok = cancel_token.CancelToken(cid)
    tok.throw_if_cancelled()  # not cancelled yet → no raise
    cancellation.request_cancel(cid)
    try:
        tok.throw_if_cancelled()
        assert False, "should have raised"
    except cancel_token.CancelledError as e:
        assert e.task_id == cid


def test_active_task_cancellation_visible_to_workers():
    cid = "ic-active-1"
    cancellation.start(cid)
    cancellation.set_active(cid)
    assert cancellation.active_cancelled() is False
    cancellation.request_cancel(cid)
    assert cancellation.active_cancelled() is True
    cancellation.set_active(None)
    assert cancellation.active_cancelled() is False


# --- operation visibility controller (§7) ---
def test_visibility_brings_once_per_app():
    ovc.reset("vis-1")
    d1 = ovc.should_bring("vis-1", "chrome")
    assert d1["bring"] is True
    d2 = ovc.should_bring("vis-1", "chrome")          # same app again → no flicker
    assert d2["bring"] is False and d2["reason"] == "already_fronted_this_app"
    d3 = ovc.should_bring("vis-1", "notepad")         # switched app → front again
    assert d3["bring"] is True


def test_visibility_never_steals_focus_during_interrupt():
    assert ovc.decide("chrome", cancelling=True)["bring"] is False
    assert ovc.decide("chrome", user_focus_on_assistant=True)["bring"] is False
    assert ovc.decide("chrome", setting_enabled=False)["bring"] is False


# --- voice interrupt (§6) honest ---
def test_voice_stop_routes_to_interrupt():
    r = voice_input.classify_voice_interrupt("停", confidence=0.9)
    assert r["is_interrupt"] and r["kind"] == interrupt_intent.CANCEL
    assert r["modality"] == "voice" and r["confidence"] == 0.9


def test_voice_empty_transcript_is_not_faked():
    r = voice_input.classify_voice_interrupt("", confidence=0.0)
    assert r["is_interrupt"] is False and r["reason"] == "empty_transcript"


def test_server_stt_reported_disabled_honestly():
    st = voice_input.stt_status()
    assert st["server_stt_enabled"] is False
    assert st["server_stt_available"] is False
    assert "停" in st["interrupt_keywords"]


def test_stop_inside_an_ordinary_word_is_not_an_interrupt():
    """「停」 is also a normal word: 停水 / 停電 / 停車 / 停損.

    Matching it as a substring or prefix cancelled 「幫我寫一份停水通知」 — the very
    task the user had just asked for — so it now counts only as the whole command.
    """
    for text in ("幫我寫一份 200 字的社區公告草稿，主題是停水通知，做成 Word 檔",
                 "停水通知怎麼寫", "幫我查停車場", "幫我算停損點"):
        assert interrupt_intent.classify(text)["is_interrupt"] is False


def test_real_stop_commands_still_interrupt():
    for text in ("停", "停止", "停 止", "取消", "算了", "先不要發"):
        assert interrupt_intent.classify(text)["is_interrupt"] is True


def test_cancel_with_an_object_is_a_task_not_an_interrupt():
    """取消 also takes an object: 取消訂單 / 取消訂閱 / 取消預約.

    Same shape as the 停水 case — 「幫我寫一份取消訂單的通知信」 was answered with
    「好的，我正在停止目前的操作」, cancelling the task the user just asked for.
    """
    for text in ("幫我寫一份取消訂單的通知信", "幫我取消訂單", "取消訂閱怎麼做",
                 "幫我寫一封取消預約的信"):
        assert interrupt_intent.classify(text)["is_interrupt"] is False, text


def test_bare_cancel_commands_still_interrupt():
    for text in ("取消", "取消吧", "先取消", "請取消", "取消任務", "取 消"):
        assert interrupt_intent.classify(text)["is_interrupt"] is True, text


def test_cancelling_our_own_work_is_an_interrupt_however_it_is_phrased():
    """The object decides: our work, or something out in the world.

    Listing the external nouns is open-ended and kept failing (停水通知,
    取消訂單通知信, 停止付款通知). Self-references are a closed set, so they are
    what the rule allows.
    """
    for text in ("取消這次搜尋", "先取消這個下載", "取消剛剛那個", "停止這個動作",
                 "取消任務"):
        assert interrupt_intent.classify(text)["is_interrupt"] is True, text


def test_stop_with_an_external_object_is_content():
    for text in ("停止訂閱怎麼做", "幫我寫停止付款通知", "幫我寫一份停止扣款申請書",
                 "請停止扣款"):
        assert interrupt_intent.classify(text)["is_interrupt"] is False, text
