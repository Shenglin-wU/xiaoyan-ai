"""A client closing its connection first is not an error worth a traceback."""
from __future__ import annotations

from app.main import _quiet_closed_connection_noise


class _Loop:
    def __init__(self):
        self.passed_on = []

    def default_exception_handler(self, context):
        self.passed_on.append(context)


def test_the_known_windows_reset_is_dropped():
    loop = _Loop()
    _quiet_closed_connection_noise(loop, {
        "exception": ConnectionResetError(10054, "reset"),
        "handle": "<Handle _ProactorBasePipeTransport._call_connection_lost(None)>"})
    assert loop.passed_on == []


def test_every_other_error_is_still_logged():
    loop = _Loop()
    _quiet_closed_connection_noise(loop, {"exception": ValueError("real"), "handle": "x"})
    _quiet_closed_connection_noise(loop, {"exception": ConnectionResetError(),
                                          "handle": "somewhere else"})
    assert len(loop.passed_on) == 2
