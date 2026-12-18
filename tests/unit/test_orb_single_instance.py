import socket
import threading
import time

import pytest

from app.orb import app as orb_app


def test_single_instance_lock_refuses_second_holder():
    first = orb_app._acquire_single_instance()
    if first is None:
        pytest.skip("orb single-instance port is already held by a live local orb")
    assert first is not None
    try:
        assert orb_app._acquire_single_instance() is None
    finally:
        first.close()


def test_existing_instance_can_receive_show_request():
    sock = orb_app._acquire_single_instance()
    if sock is None:
        pytest.skip("orb single-instance port is already held by a live local orb")
    assert sock is not None
    received = []
    stop = threading.Event()
    try:
        sock.settimeout(0.2)

        def server():
            while not stop.is_set():
                try:
                    conn, _addr = sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                with conn:
                    received.append(conn.recv(64))
                    return

        thread = threading.Thread(target=server, daemon=True)
        thread.start()

        assert orb_app._notify_existing_instance(timeout=0.5) is True
        deadline = time.time() + 1.0
        while not received and time.time() < deadline:
            time.sleep(0.02)

        assert received == [b"show\n"]
    finally:
        stop.set()
        sock.close()


def test_notify_existing_instance_returns_false_when_no_orb_running():
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 8806))
    except OSError:
        probe.close()
        return
    probe.close()

    assert orb_app._notify_existing_instance(timeout=0.05) is False
