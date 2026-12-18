from app.agent import cancellation
from app.browser import runtime_router


def test_uia_wait_reports_cancelled_instead_of_success(monkeypatch):
    monkeypatch.setattr(runtime_router, "_ensure_normal_window",
                        lambda: {"ok": True, "handle": "h"})
    monkeypatch.setattr(cancellation, "active_cancelled", lambda: True)

    result = runtime_router._uia_direct("wait", {"ms": 1000})  # noqa: SLF001

    assert result["success"] is False
    assert result["status"] == "cancelled"
    assert result["error_type"] == "task_cancelled"
