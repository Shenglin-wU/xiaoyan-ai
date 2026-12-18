from pathlib import Path


def test_frontend_takeover_reuses_existing_user_bubble():
    source = Path("app/static/app.js").read_text(encoding="utf-8")

    assert "setTimeout(() => sendMessage(text, false, false), 250)" in source
    assert "目前任務還在進行，我先處理完" not in source


def test_frontend_reuses_one_request_id_for_stream_and_plain_fallback():
    source = Path("app/static/app.js").read_text(encoding="utf-8")

    assert "const requestId = newRequestId();" in source
    assert "streamChat(text, spin, controller.signal, requestId)" in source
    assert source.count("request_id: requestId") == 2
