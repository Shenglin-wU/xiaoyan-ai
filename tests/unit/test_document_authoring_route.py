"""Asking for something to be WRITTEN is not asking for something to be exported.

The fast document route owns 「把剛剛那些存成 PDF」 — content that already exists in
the conversation. A request to compose the content first left it with nothing to
export, and instead of handing the turn back it answered 「我找不到這次要放進文件的
內容」 — blaming the user for the route being the wrong owner. The same request
succeeds in the agent loop, which composes and then produces the file.
"""

from __future__ import annotations

from app.agent import document_output


def _reason(message: str) -> str:
    result = document_output.maybe_handle(message, "test-doc-route")
    if result is None:
        return "handed_back"
    return str((result.get("meta") or {}).get("reason") or "")


def test_a_request_to_compose_is_handed_to_the_loop():
    """Everything needed was in the sentence — topic, length, format — and it was
    still called missing context."""
    assert _reason("幫我寫一份 200 字的社區公告草稿，主題是停水通知，做成 Word 檔") == "handed_back"
    assert _reason("幫我擬一篇停水通知，做成 Word") == "handed_back"
    assert _reason("幫我想一段開場白，存成 PDF") == "handed_back"


def test_exporting_existing_content_still_reports_honestly():
    """The route keeps what it is actually for. When the user points at content that
    is not there, saying so is correct — that IS about their request."""
    assert _reason("把剛剛那些存成 PDF") == "document_output_missing_context"


def test_an_output_verb_is_not_work_that_must_come_first():
    """寫成 / 做成 / 整理成 are ways of saying 'export'. Treating them as work to be
    done first would hand back the turns this route exists to answer."""
    assert document_output._PRECEDING_WORK_RE.search("把這些寫成 PDF") is None
    assert document_output._PRECEDING_WORK_RE.search("整理成一份報告") is None
    assert document_output._PRECEDING_WORK_RE.search("幫我整理成PDF存桌面") is None
    # Work that genuinely precedes the export — composing it, or finding it.
    assert document_output._PRECEDING_WORK_RE.search("幫我寫一份公告") is not None
    assert document_output._PRECEDING_WORK_RE.search("看看下載資料夾有哪些 pdf") is not None
