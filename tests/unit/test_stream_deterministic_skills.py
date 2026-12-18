"""問題2:三個確定性 SKILL(calculate / read_document / make_table)在 /api/chat/stream 也生效。

之前它們只接非串流;串流路徑上會「休眠」→ 掉進通用迴圈。結果:離線測試走 SKILL、
真機(前端走串流)走通用迴圈,路徑不一致。這裡鎖住「串流路徑也由 SKILL 認領」:
把 provider 設成 None 以隔離 dev 機上的真實金鑰(deterministic skill 不需 brain);
有接到 → 回該 skill 的 meta.reason;沒接到 → 會掉到 brain gate(reason 不是 skill)。
"""

from __future__ import annotations

import json

import pytest

from app.agent import router
from app.db import database


def _final(frames):
    evs = [json.loads(f[6:].strip()) for f in frames if f.startswith("data: ")]
    return next(e["result"] for e in evs if e.get("event") == "result")


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    database.init_db()
    # No brain: deterministic skills must still own these on the stream path.
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))


def test_stream_calculate_is_handled_by_skill():
    res = _final(list(router.handle_chat_stream("幫我算這幾筆的平均 10 20 30")))
    assert res["meta"]["reason"] == "local_calculation"
    assert "20" in res["friendly_message"]            # the real mean, computed locally


def test_stream_read_document_routes_to_skill():
    # Routed to the read_document skill (missing file -> read_document_failed),
    # NOT the general loop / brain gate.
    res = _final(list(router.handle_chat_stream("幫我讀 C:\\nope\\不存在的報表.xlsx")))
    assert res["meta"]["reason"] in ("read_document", "read_document_failed")


def test_stream_make_table_is_handled_by_skill():
    res = _final(list(router.handle_chat_stream("把這些整理成表格\nA\t1\nB\t2")))
    assert res["meta"]["reason"] == "make_table"


def test_stream_weather_routes_directly(monkeypatch):
    from app.tools.results import ToolResult

    calls = []
    monkeypatch.setattr("app.agent.weather_direct.registry.dispatch",
                        lambda name, args: calls.append((name, args)) or
                        ToolResult(success=True, summary="桃園今天多雲。", verified=True))

    res = _final(list(router.handle_chat_stream("幫我查桃園天氣", "weather-stream")))

    assert res["meta"]["reason"] == "weather_direct"
    assert calls == [("weather", {"location": "桃園", "days": 3})]


def test_stream_self_contained_pdf_routes_directly(monkeypatch):
    from app.agent import document_output
    from tests.unit.test_document_output_direct import _Result

    calls = []
    monkeypatch.setattr(document_output, "_artifact_for_result",
                        lambda result, conversation_id: "art_stream")
    monkeypatch.setattr(document_output.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or _Result())

    res = _final(list(router.handle_chat_stream(
        "幫我整理成 PDF 檔，內容如下：\n標題\n- 第一點\n第二段內容",
        "doc-stream",
    )))

    assert res["meta"]["reason"] == "document_output_direct"
    assert calls and calls[0][0] == "create_pdf"


def test_stream_current_page_read_routes_directly(monkeypatch):
    from app.agent.skills import read_webpage
    from app.browser import web_read
    from app.tools.results import ToolResult

    calls = []
    monkeypatch.setattr(read_webpage.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or
                        ToolResult(success=True,
                                   data={"url": "https://example.com/current",
                                         "title": "目前頁面"}))
    monkeypatch.setattr(web_read, "read",
                        lambda u, **k: {"ok": True, "url": u, "final_url": u,
                                        "title": "目前頁面標題",
                                        "text": "目前頁面的內容。" * 30,
                                        "truncated": False})
    monkeypatch.setattr(read_webpage, "_summarize", lambda title, text: "目前頁面摘要。")

    res = _final(list(router.handle_chat_stream("這頁在講什麼", "current-page-stream")))

    assert res["meta"]["reason"] == "read_webpage"
    assert res["meta"]["current_page"] is True
    assert calls == [("browser_get_url", {})]
    assert "目前頁面摘要" in res["friendly_message"]
