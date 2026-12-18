"""A fast route must not answer half of a compound instruction.

I fixed this for the news route and assumed it generalised. Testing every fast path
with 「do X, then make a file」 found two more: a folder listing that was answered with
「我找不到這次要放進文件的內容」, and a time question whose file stopped to ask
permission for the very thing that had just been requested.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import document_output, safety


def _doc_route(message: str) -> str:
    result = document_output.maybe_handle(message, "test-compound")
    return "declined" if result is None else str((result.get("meta") or {}).get("reason") or "")


def test_content_that_must_be_gathered_first_is_not_this_route_s_turn():
    """「看看下載資料夾有哪些 pdf，整理成一份清單文件」 answered that it could not find
    the content. The content did not exist yet — it had to be looked up."""
    assert _doc_route("看看下載資料夾有哪些 pdf，整理成一份清單文件") == "declined"


def test_content_that_must_be_written_first_is_not_this_route_s_turn():
    assert _doc_route("幫我寫一份停水通知，做成 Word") == "declined"


def test_pointing_at_earlier_content_still_belongs_here():
    """The route keeps what it is for, and when the referenced content is missing,
    saying so is correct — that IS about the request."""
    assert _doc_route("把剛剛那些存成 PDF") == "document_output_missing_context"


def test_overwriting_still_confirms():
    """The gate is right and stays. What was wrong was asking for an overwrite when
    creating a new file, which turned 「做成一個文字檔」 into 「要覆蓋嗎？」."""
    plain = safety.evaluate("file_write", {"path": "新檔.txt", "content": "x"},
                            declared_risk="low", allowed_roots=None)
    over = safety.evaluate("file_write", {"path": "新檔.txt", "content": "x", "overwrite": True},
                           declared_risk="low", allowed_roots=None)
    assert plain["requires_confirmation"] is False
    assert over["requires_confirmation"] is True


def test_the_schema_tells_the_model_to_leave_overwrite_alone():
    source = Path("app/tools/files.py").read_text(encoding="utf-8")
    assert "建立新檔請省略此參數" in source
    assert "不要指定 overwrite" in source


def test_a_written_file_is_downloadable():
    """Artifact tracking registers any result carrying local_path; file_write simply
    never reported one, so a requested file had no link back to it."""
    source = Path("app/tools/files.py").read_text(encoding="utf-8")
    assert 'op.data.setdefault("local_path", loc)' in source


def test_exporting_results_already_found_is_not_a_new_lookup():
    """Found by review. 「把剛剛查到的新聞整理成 PDF」 contains a lookup verb but asks to
    export what was ALREADY found; refusing it sent an offline-capable export back
    through the model to search again."""
    assert _doc_route("把剛剛查到的新聞整理成 PDF") != "declined"
    assert _doc_route("把搜尋結果做成 PDF") != "declined"
