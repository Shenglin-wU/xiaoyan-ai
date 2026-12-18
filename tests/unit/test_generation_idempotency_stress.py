from concurrent.futures import ThreadPoolExecutor
import threading
import time

from app.agent import cancellation
from app.agent.cancel_token import CancelToken
from app.api import chat as chat_api
from app.api import chat_idempotency


def setup_function():
    chat_idempotency.reset_for_tests(clear_persistent=True)


def test_twenty_rapid_generations_leave_only_latest_worker_live():
    tokens = []
    conversation_id = "twenty-generation-stress"
    for _index in range(20):
        cancellation.start(conversation_id)
        tokens.append(CancelToken(conversation_id))

    assert sum(token.is_cancelled() for token in tokens[:-1]) == 19
    assert tokens[-1].is_cancelled() is False


def test_same_transport_request_resent_five_times_executes_router_once(monkeypatch):
    calls = []
    entered = threading.Event()

    def slow_router(*args, **kwargs):
        calls.append((args, kwargs))
        entered.set()
        time.sleep(0.08)
        return {"status": "done", "friendly_message": "完成", "meta": {}}

    monkeypatch.setattr(chat_api.agent_router, "handle_chat", slow_router)
    request = chat_api.ChatRequest(
        message="開啟 LINE",
        conversation_id="transport-five",
        request_id="same-request-five-times",
    )
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(chat_api.chat, request) for _ in range(5)]
        assert entered.wait(1.0)
        rows = [future.result(timeout=2.0) for future in futures]

    assert len(calls) == 1
    assert {row["reply_id"] for row in rows} == {"same-request-five-times"}
    assert all(row["friendly_message"] == "完成" for row in rows)


def test_new_generation_cancels_provider_wait_without_late_result():
    conversation_id = "provider-timeout-takeover"
    cancellation.start(conversation_id)
    old_token = CancelToken(conversation_id)
    released = threading.Event()

    def old_provider_wait():
        while not old_token.is_cancelled():
            time.sleep(0.005)
        released.set()

    worker = threading.Thread(target=old_provider_wait, daemon=True)
    worker.start()
    started = time.perf_counter()
    cancellation.start(conversation_id)
    new_token = CancelToken(conversation_id)

    assert released.wait(0.5)
    assert time.perf_counter() - started < 0.5
    assert old_token.is_cancelled() is True
    assert new_token.is_cancelled() is False
