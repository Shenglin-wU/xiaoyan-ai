from app.desktop import worker
from app.system.clipboard import ClipResult


def test_type_text_clipboard_paste_restores_previous_clipboard(monkeypatch):
    calls = []

    monkeypatch.setattr(worker.win, "get_foreground", lambda: {
        "window_handle": "h1",
        "title": "LINE",
        "process_name": "LINE.exe",
    })
    monkeypatch.setattr(worker.win, "read_control_text", lambda _handle: "收到，我晚點看")
    monkeypatch.setattr(worker.win, "has_edit_child", lambda _handle: False)
    monkeypatch.setattr(worker.keyboard, "press_key", lambda key: calls.append(("press", key)) or True)
    monkeypatch.setattr(worker.clipboard, "read_text",
                        lambda: calls.append(("read",)) or ClipResult(True, text="old"))

    def fake_write(text):
        calls.append(("write", text))
        return ClipResult(True)

    monkeypatch.setattr(worker.clipboard, "write_text", fake_write)

    result = worker._type_text({"text": "收到，我晚點看", "use_clipboard_paste": True})

    assert result["success"] is True
    assert result["verified"] is True
    assert result["input_method"] == "clipboard_paste"
    assert result["clipboard_restored"] is True
    assert result["verification_evidence"] == [
        "clipboard_paste_executed",
        "control_text_contains",
        "clipboard_restored",
    ]
    assert calls == [
        ("read",),
        ("write", "收到，我晚點看"),
        ("press", "Ctrl+V"),
        ("write", "old"),
    ]


def test_type_text_clipboard_paste_clears_when_previous_clipboard_unreadable(monkeypatch):
    calls = []

    monkeypatch.setattr(worker.win, "get_foreground", lambda: {
        "window_handle": "h1",
        "title": "LINE",
        "process_name": "LINE.exe",
    })
    monkeypatch.setattr(worker.win, "read_control_text", lambda _handle: "")
    monkeypatch.setattr(worker.win, "has_edit_child", lambda _handle: False)
    monkeypatch.setattr(worker.keyboard, "press_key", lambda key: calls.append(("press", key)) or True)
    monkeypatch.setattr(worker.clipboard, "read_text",
                        lambda: calls.append(("read",)) or ClipResult(False))
    monkeypatch.setattr(worker.clipboard, "write_text",
                        lambda text: calls.append(("write", text)) or ClipResult(True))
    monkeypatch.setattr(worker.clipboard, "clear",
                        lambda: calls.append(("clear",)) or ClipResult(True))

    result = worker._type_text({"text": "測試", "use_clipboard_paste": True})

    assert result["success"] is True
    assert result["input_method"] == "clipboard_paste"
    assert result["clipboard_restored"] is True
    assert calls == [
        ("read",),
        ("write", "測試"),
        ("press", "Ctrl+V"),
        ("clear",),
    ]
