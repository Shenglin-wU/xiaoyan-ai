from __future__ import annotations

from app.orb import relay_client as R


def test_cycle_pushes_small_artifact_files():
    pushed = []

    def exec_(_text, _conv):
        return {
            "status": "done",
            "display_text": "PDF ready",
            "artifacts": [{"artifact_id": "a1", "name": "report.pdf", "mime_type": "application/pdf"}],
        }

    def fetch(aid):
        assert aid == "a1"
        return {"name": "report.pdf", "mime": "application/pdf", "data": b"%PDF"}

    n = R._cycle(lambda: [{"id": 7, "text": "make pdf"}], exec_, lambda r: pushed.append(r),
                 fetch_artifact=fetch)
    assert n == 1
    assert pushed[0][0]["files"][0]["name"] == "report.pdf"
    assert pushed[0][0]["files"][0]["mime"] == "application/pdf"
    assert pushed[0][0]["files"][0]["data_b64"] == "JVBERg=="


def test_cycle_can_use_stable_conversation_id():
    execed = []

    def exec_(text, conv):
        execed.append((text, conv))
        return {"status": "done", "display_text": "ok", "artifacts": []}

    n = R._cycle(lambda: [{"id": 1, "text": "first"}, {"id": 2, "text": "next"}],
                 exec_, lambda _r: None, conversation_id="orb")
    assert n == 2
    assert execed == [("first", "orb"), ("next", "orb")]


def test_relay_client_defaults_remote_commands_to_orb_conversation():
    c = R.RelayClient(site="http://site", brain="http://brain",
                      get_token=lambda: "tok", enabled=lambda: True)
    assert c.conversation_id == "orb"


def test_transcript_entries_only_include_visible_chat_rows():
    rows = R._transcript_entries([
        {"id": 1, "role": "user", "content": "hello", "created_at": "t1"},
        {"id": 2, "role": "tool", "content": "secret tool payload", "created_at": "t2"},
        {"id": 3, "role": "assistant", "content": "hi", "created_at": "t3"},
        {"id": None, "role": "assistant", "content": "no id", "created_at": "t4"},
    ], conversation_id="orb")
    assert rows == [
        {"local_key": "orb:1", "role": "user", "text": "hello", "created_at": "t1"},
        {"local_key": "orb:3", "role": "assistant", "text": "hi", "created_at": "t3"},
    ]


def test_fetch_artifact_reads_nested_public_view(monkeypatch):
    import urllib.request

    calls = []

    class _R:
        def __init__(self, data):
            self._data = data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return self._data

    def fake_urlopen(url_or_req, timeout=0):
        url = url_or_req if isinstance(url_or_req, str) else url_or_req.full_url
        calls.append(url)
        if url.endswith("/api/artifacts/a1"):
            return _R(
                b'{"ok":true,"artifact":{"name":"report.pdf","mime_type":"application/pdf",'
                b'"download_url":"/api/artifacts/a1/download?token=t"}}'
            )
        if url.endswith("/api/artifacts/a1/download?token=t"):
            return _R(b"%PDF")
        raise AssertionError(url)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    c = R.RelayClient(site="http://site", brain="http://brain",
                      get_token=lambda: "tok", enabled=lambda: True)
    assert c._fetch_artifact("a1") == {
        "name": "report.pdf",
        "mime": "application/pdf",
        "data": b"%PDF",
    }
    assert calls == [
        "http://brain/api/artifacts/a1",
        "http://brain/api/artifacts/a1/download?token=t",
    ]


def test_push_transcript_posts_recent_orb_history(monkeypatch):
    import json
    import urllib.request

    payloads = []

    class _R:
        def __init__(self, data=b"{}"):
            self._data = data

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return self._data

    def fake_urlopen(req_or_url, timeout=0):
        if isinstance(req_or_url, str):
            assert "conversation_id=orb" in req_or_url
            assert "include_ids=true" in req_or_url
            return _R(
                b'{"ok":true,"conversation_id":"orb","messages":['
                b'{"id":1,"role":"user","content":"hello","created_at":"t1"},'
                b'{"id":2,"role":"assistant","content":"hi","created_at":"t2"}]}'
            )
        payloads.append(json.loads(req_or_url.data.decode("utf-8")))
        return _R()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    c = R.RelayClient(site="http://site", brain="http://brain",
                      get_token=lambda: "tok", enabled=lambda: True)
    assert c._push_transcript() == 2
    assert payloads == [{
        "transcript": [
            {"local_key": "orb:1", "role": "user", "text": "hello", "created_at": "t1"},
            {"local_key": "orb:2", "role": "assistant", "text": "hi", "created_at": "t2"},
        ]
    }]
