"""The same 28 instructions on a free and a paid key (2026-11-05, owner: 「我還希望他準確執行
任何命令 不管是免費金鑰 還是付費金鑰」). The paid key did all 28; on the free key the
follow-up 「裡面有跟契約有關的嗎？把檔名告訴我」 ran a 73 s search inside 104 PDFs, then
the next model call met 「high demand」 inside the stream, was retried on the same busy
model, and the reply was only 「伺服器忙不過來」 with the finished search thrown away."""

from __future__ import annotations

import urllib.error

from app.agent import loop, model_availability
from app.agent.providers import gemini
from app.agent.providers.base import ProviderStreamError

BUSY_EVENT = ('data: {"error": {"code": 503, "message": "This model is currently experiencing high demand.", '
              '"status": "UNAVAILABLE"}}')


def test_busy_said_inside_the_stream_walks_to_a_free_model(monkeypatch):
    from app.providers import http_client_factory

    asked = []

    class _Resp:
        status_code = 200

        def __init__(self, lines):
            self._lines = lines

        def iter_lines(self):
            yield from self._lines

        def read(self):
            return b""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            model = url.split("/models/")[1].split(":")[0]
            asked.append(model)
            if len(asked) == 1:
                return _Resp([BUSY_EVENT])
            return _Resp(['data: {"candidates": [{"content": {"parts": [{"text": "找到 8 個"}]}}]}'])

    busy = []
    monkeypatch.setattr(http_client_factory, "make_httpx_client", lambda timeout=None: _Client())
    monkeypatch.setattr(model_availability, "mark_busy", lambda p, m: busy.append(m))
    p = gemini.GeminiAgentProvider(api_key="AQ.fake", model="gemini-3.5-flash")
    monkeypatch.setattr(p, "sleep_alive", lambda s, alive=None: None)
    out = p.generate(p.build_initial_messages("hi", "hi"), [])
    assert out.text == "找到 8 個"
    assert asked[0] == "gemini-3.5-flash" and asked[1] != asked[0]
    assert busy == ["gemini-3.5-flash"]


def test_busy_after_words_were_said_is_not_resent():
    """Once text streamed, a second model would say it twice: the error stands."""
    acc = {"text": ["已經說了一半"], "calls": [], "names": {}, "sigs": []}
    try:
        gemini._apply_chunk({"error": {"code": 503, "message": "high demand"}}, acc)
    except ProviderStreamError as e:
        assert e.status_code == 503
    else:  # pragma: no cover
        raise AssertionError("an in-stream error must raise")


def test_finished_work_is_kept_when_the_brain_is_busy():
    steps = [{"tool": "file_search_text", "success": True, "verified": True,
              "summary": "在「Downloads」找到 8 個提到「契約」的檔案"}]
    err = urllib.error.HTTPError("x", 503, "high demand", None, None)
    assert loop._brain_was_busy(err)
    assert loop._brain_was_busy(ProviderStreamError("gemini", "overloaded", 503, "UNAVAILABLE"))
    msg = loop._kept_when_brain_was_busy(steps)
    assert "找到 8 個提到「契約」的檔案" in msg and "繼續" in msg
    assert not loop._brain_was_busy(urllib.error.HTTPError("x", 400, "bad request", None, None))


def test_one_slow_file_does_not_hold_the_search(tmp_path, monkeypatch):
    import time

    from app.files import document_reader, workspace_policy
    from app.tools import documents

    (tmp_path / "買賣契約書.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "慢.txt").write_text("沒有", encoding="utf-8")
    (tmp_path / "另一份.txt").write_text("租賃契約內容", encoding="utf-8")
    real = document_reader.read_document

    def read(path, **kw):
        if path.endswith("慢.txt"):
            time.sleep(3)
        return real(path, **kw)

    monkeypatch.setattr(document_reader, "read_document", read)
    monkeypatch.setattr(workspace_policy, "can_read", lambda p: True)
    monkeypatch.setattr(documents, "_TEXT_SEARCH_BUDGET_S", 1.0)
    t = time.monotonic()
    res = documents._search_text({"root": str(tmp_path), "text": "契約"})
    assert time.monotonic() - t < 2.5
    names = [m["name"] for m in res.data["matches"]]
    assert "買賣契約書.pdf" in names          # its name says it, without opening it


def test_a_stated_count_matches_the_list_it_introduces():
    from app.agent.list_count import correct_stated_count as fix

    listed = "\n".join(f"{i}. 契約{i}.pdf" for i in range(1, 9))
    assert fix("共有以下 6 個：\n\n" + listed + "\n\n要打開哪一個？").startswith("共有以下 8 個")
    assert fix("相關的共有 7 個：\n" + listed).startswith("相關的共有 8 個")
    # A count larger than the list may be the first page of a longer result: kept.
    assert fix("找到的共有 103 個：\n1. a\n2. b\n3. c").startswith("找到的共有 103 個")
    assert fix("共 3 個：\n1. a\n2. b\n3. c") == "共 3 個：\n1. a\n2. b\n3. c"


def test_the_corrected_count_reaches_every_surface(monkeypatch):
    from app.agent import router

    listed = "\n".join(f"{i}. 契約{i}.pdf" for i in range(1, 9))
    env = router._with_conv({"status": "done", "friendly_message": "共有以下 6 個：\n" + listed,
                             "steps": [], "confirmation": None, "context_update": {},
                             "meta": {"tool_loop": True}}, "c_count")
    assert "共有以下 8 個" in env["friendly_message"] and "共有以下 8 個" in env["display_text"]
    assert "6 個" not in str(env.get("content_blocks"))
