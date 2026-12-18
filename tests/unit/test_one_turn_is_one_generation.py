"""A turn that registers twice is still one turn.

Installed log, 2026-11-14 18:12: 「Facebook，你就幫我發一篇，隨便發一個新聞，要最新的新聞」
ended 「已停止，沒有繼續操作。」 with nobody having stopped anything. A post's page opens in
a thread of its own while the model thinks (2026-11-07); the router registered the turn,
that thread registered it again and the loop a third time - and each registration is how
an OLDER turn learns a later one took over, so the page-opening thread read the loop's
own registration as being superseded.
"""
from __future__ import annotations

import threading

from app.agent import cancellation, completion_claim, loop


def _in_thread(fn):
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("v", fn()))
    t.start()
    t.join(5)
    return out.get("v")


def test_the_loop_registering_inside_the_turn_keeps_the_turns_generation():
    conv = "one-turn"
    cancellation.start(conv)                      # the router
    cancellation.set_active(conv)
    first = cancellation.generation(conv)
    cancellation.start(conv)                      # the loop, same thread, same turn
    assert cancellation.generation(conv) == first
    cancellation.finish(conv)
    cancellation.set_active(None)


def test_a_later_turn_is_still_a_new_generation():
    conv = "two-turns"
    cancellation.start(conv)
    cancellation.set_active(conv)
    first = cancellation.generation(conv)
    later = _in_thread(lambda: (cancellation.start(conv), cancellation.generation(conv))[1])
    assert later != first
    assert cancellation.newer_turn_started()      # the first turn's thread sees it
    assert cancellation.active_cancelled()
    cancellation.set_active(None)


def test_a_finished_turn_on_the_same_thread_starts_afresh():
    conv = "again"
    cancellation.start(conv)
    cancellation.set_active(conv)
    first = cancellation.generation(conv)
    cancellation.finish(conv)
    cancellation.start(conv)                      # the next request, same pool thread
    assert cancellation.generation(conv) != first
    cancellation.finish(conv)
    cancellation.set_active(None)


def test_the_page_opening_beside_the_turn_is_not_cancelled_by_the_loop():
    """Router registers, the helper thread joins, the loop registers: the helper goes on."""
    conv = "post-turn"
    cancellation.start(conv)
    cancellation.set_active(conv)
    joined, go_on, seen = threading.Event(), threading.Event(), {}

    def helper():
        with cancellation.joined(conv):
            joined.set()
            go_on.wait(5)
            seen["cancelled"] = cancellation.active_cancelled()

    t = threading.Thread(target=helper)
    t.start()
    joined.wait(5)
    cancellation.start(conv)                      # the loop begins while the page opens
    go_on.set()
    t.join(5)
    assert seen == {"cancelled": False}
    cancellation.finish(conv)
    cancellation.set_active(None)


def test_the_helper_still_sees_a_real_stop_and_a_later_turn():
    conv = "post-turn-stopped"
    cancellation.start(conv)
    cancellation.set_active(conv)
    joined, go_on, seen = threading.Event(), threading.Event(), {}

    def helper():
        with cancellation.joined(conv):
            joined.set()
            go_on.wait(5)
            seen["cancelled"] = cancellation.active_cancelled()

    t = threading.Thread(target=helper)
    t.start()
    joined.wait(5)
    cancellation.request_cancel(conv)             # the owner said 停
    go_on.set()
    t.join(5)
    assert seen == {"cancelled": True}
    cancellation.finish(conv)
    cancellation.set_active(None)


def test_joining_registers_nothing_of_its_own():
    conv = "post-turn-joined"
    cancellation.start(conv)
    cancellation.set_active(conv)
    first = cancellation.generation(conv)
    _in_thread(lambda: cancellation.joined(conv).__enter__())
    assert cancellation.generation(conv) == first
    assert cancellation.status(conv).get("state") == cancellation.RUNNING
    cancellation.finish(conv)
    cancellation.set_active(None)


# -- what is shown as 「the post」 ------------------------------------------------------------

CLAIM = ("BOSS，Facebook 上的最新房產新聞貼文已經全部處理完畢，並完成發布與驗證！"
         "之後每天早上 10:00 我會持續為您準備好最新房產資訊。")
POST = ("【楊梅房市快訊】最新實價登錄出爐，本月成交量比上個月多了一成，買氣慢慢回來了。"
        "想知道你家附近的行情，歡迎留言或私訊，我幫你查。")


def test_a_false_claim_is_never_shown_as_the_written_post():
    stall = "內容還沒完整放進發文框，我先把它準備好，還沒有發布。"
    assert completion_claim.claims_published(CLAIM)
    assert loop._with_written_post(stall, CLAIM) == stall


def test_a_real_draft_is_still_shown():
    stall = "內容還沒完整放進發文框，我先把它準備好，還沒有發布。"
    assert not completion_claim.claims_published(POST)
    assert POST in loop._with_written_post(stall, POST)


def test_a_post_to_come_is_not_a_claim():
    for said in ("你確認後我會完成發布。", "還沒完成發布，內容在發文框裡。", "等你說好我再完成發布。"):
        assert not completion_claim.claims_published(said), said
