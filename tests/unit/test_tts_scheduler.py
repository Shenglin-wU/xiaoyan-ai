from app.orb.tts_scheduler import ReplyTTSScheduler


def test_preview_and_final_reply_id_speaks_once():
    spoken = []
    scheduler = ReplyTTSScheduler(lambda text, on_started=None: spoken.append(text) or True,
                                  lambda: None)
    assert scheduler.speak_once("reply-1", "第一個完整短句") is True
    assert scheduler.speak_once("reply-1", "完整回覆") is None
    assert spoken == ["第一個完整短句"]


def test_duplicate_final_event_speaks_once():
    spoken = []
    scheduler = ReplyTTSScheduler(lambda text, on_started=None: spoken.append(text) or True,
                                  lambda: None)
    assert scheduler.speak_once("reply-2", "完整回覆") is True
    assert scheduler.speak_once("reply-2", "完整回覆") is None
    assert spoken == ["完整回覆"]


def test_new_user_input_cancels_old_audio():
    stopped = []
    scheduler = ReplyTTSScheduler(lambda text, on_started=None: True,
                                  lambda: stopped.append(True))
    scheduler.cancel_for_new_input()
    assert stopped == [True]


def test_pending_failure_releases_reply_id_for_safe_retry():
    calls = []

    def speak(text, on_started=None, on_completed=None, on_failed=None):
        calls.append(text)
        return len(calls) > 1

    scheduler = ReplyTTSScheduler(speak, lambda: None)
    assert scheduler.speak_once("retryable", "第一次") is False
    assert scheduler.state("retryable") == "failed"
    assert scheduler.speak_once("retryable", "第二次") is True
    assert calls == ["第一次", "第二次"]


def test_started_failure_does_not_replay_same_reply_id():
    calls = []

    def speak(text, on_started=None, on_completed=None, on_failed=None):
        calls.append(text)
        on_started()
        on_failed()
        return True

    scheduler = ReplyTTSScheduler(speak, lambda: None)
    assert scheduler.speak_once("started-reply", "第一遍") is True
    assert scheduler.state("started-reply") == "failed"
    assert scheduler.speak_once("started-reply", "不可重播") is None
    assert calls == ["第一遍"]


def test_sse_resend_does_not_start_same_reply_twice():
    callbacks = []

    def speak(text, on_started=None, on_completed=None, on_failed=None):
        callbacks.append((on_started, on_completed))
        on_started()
        return True

    scheduler = ReplyTTSScheduler(speak, lambda: None)
    assert scheduler.speak_once("stable-reply", "完整回覆") is True
    assert scheduler.speak_once("stable-reply", "重送回覆") is None
    assert scheduler.state("stable-reply") == "started"


def test_old_worker_cannot_start_after_new_input():
    pending = []
    stopped = []

    def speak(text, on_started=None, on_completed=None, on_failed=None):
        pending.append(on_started)
        return True

    scheduler = ReplyTTSScheduler(speak, lambda: stopped.append(True))
    assert scheduler.speak_once("old", "舊回覆") is True
    scheduler.cancel_for_new_input()
    pending[0]()
    assert stopped == [True, True]
    assert scheduler.state("old") == "failed"
