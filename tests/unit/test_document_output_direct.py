from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app import paths
from app.agent import document_output
from app.artifacts import service as artifact_service


class _Result:
    success = True
    verified = True
    summary = "ok"
    error_type = ""
    error_message = ""
    data = {
        "local_path": "",
        "filename": "out.pdf",
        "mime_type": "application/pdf",
        "artifact_type": "pdf",
    }


def test_self_contained_pdf_routes_directly(monkeypatch):
    calls = []
    monkeypatch.setattr(document_output, "_artifact_for_result",
                        lambda result, conversation_id: "art_1")
    monkeypatch.setattr(document_output.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or _Result())

    env = document_output.maybe_handle(
        "幫我整理成 PDF 檔，內容如下：\n標題\n- 第一點\n第二段內容",
        "doc-direct-1",
    )

    assert env is not None
    assert env["meta"]["native_tool"] == "create_pdf"
    assert calls[0][0] == "create_pdf"
    assert env["context_update"]["artifacts"] == ["art_1"]


def test_contextual_pdf_request_uses_previous_result_directly(monkeypatch):
    calls = []
    monkeypatch.setattr(document_output.database, "recent_messages", lambda *_a, **_k: [
        {"role": "assistant", "content": "楊梅區民生街實價登錄摘要\n近一年成交均價每坪約二十八萬元。"},
    ])
    monkeypatch.setattr(document_output, "_artifact_for_result",
                        lambda result, conversation_id, **kwargs: "art_context")
    monkeypatch.setattr(document_output.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or _Result())

    env = document_output.maybe_handle("幫我把剛剛的實價登錄整理成 PDF 給我下載", "c")

    assert env is not None
    assert env["meta"]["reason"] == "document_output_direct"
    assert calls[0][0] == "create_pdf"
    assert calls[0][1]["title"] == "實價登錄"
    assert "成交均價" in " ".join(block["text"] for block in calls[0][1]["blocks"])


def test_pdf_without_inline_body_uses_recent_context_instead_of_search(monkeypatch):
    calls = []
    monkeypatch.setattr(document_output.database, "recent_messages", lambda *_a, **_k: [
        {"role": "assistant", "content": "這是已整理完成的房市內容，包含成交件數與平均單價。"},
    ])
    monkeypatch.setattr(document_output, "_artifact_for_result",
                        lambda result, conversation_id, **kwargs: "art_recent")
    monkeypatch.setattr(document_output.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or _Result())

    env = document_output.maybe_handle("幫我整理成PDF存桌面", "c")

    assert env is not None
    assert calls and calls[0][0] == "create_pdf"
    assert env["meta"]["tool_loop"] is False


def test_pdf_without_context_asks_for_content_and_never_dispatches(monkeypatch):
    calls = []
    monkeypatch.setattr(document_output.database, "recent_messages", lambda *_a, **_k: [])
    monkeypatch.setattr(document_output.database, "get_task_state", lambda *_a, **_k: {})
    monkeypatch.setattr(document_output.registry, "dispatch",
                        lambda *args: calls.append(args))

    env = document_output.maybe_handle("幫我整理成 PDF", "empty")

    assert env is not None
    assert env["meta"]["reason"] == "document_output_missing_context"
    assert calls == []


def test_pdf_prefix_is_not_copied_into_document_body(monkeypatch):
    calls = []
    monkeypatch.setattr(document_output, "_artifact_for_result",
                        lambda result, conversation_id: "art_clean")
    monkeypatch.setattr(document_output.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or _Result())

    env = document_output.maybe_handle(
        "幫我把以下內容整理成 PDF：小言正式版驗收摘要。安裝與登入都要驗證。",
        "doc-clean-prefix",
    )

    assert env is not None
    assert calls[0][1]["title"].startswith("小言正式版驗收摘要")
    rendered = " ".join(block["text"] for block in calls[0][1]["blocks"])
    assert "整理成 PDF" not in rendered


def test_plain_article_request_does_not_become_docx():
    assert document_output.maybe_handle("幫我寫一篇部落格文章：今天市場很熱鬧", "c") is None


def test_real_document_artifact_registration_uses_current_store_contract():
    output = paths.ARTIFACTS_PATH / "generated" / "direct-contract.pdf"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"%PDF-1.4\n%%EOF")
    result = SimpleNamespace(data={
        "local_path": str(output),
        "filename": output.name,
        "mime_type": "application/pdf",
        "artifact_type": "pdf",
    })

    aid = document_output._artifact_for_result(result, "doc-contract-task")

    artifact = artifact_service.get(aid)
    assert artifact is not None
    assert artifact.task_id == "doc-contract-task"
    assert artifact.type == "pdf"


def test_copy_to_desktop_is_verified_and_never_overwrites(tmp_path, monkeypatch):
    desktop = tmp_path / "Desktop"
    source = tmp_path / "report.pdf"
    source.write_bytes(b"%PDF-1.4\ncontent")
    monkeypatch.setattr(document_output, "_desktop_path", lambda: desktop)

    first = document_output._copy_to_desktop(source)
    second = document_output._copy_to_desktop(source)

    assert first.read_bytes() == source.read_bytes()
    assert second.read_bytes() == source.read_bytes()
    assert first != second
    assert second.name == "report_2.pdf"


def test_context_pdf_requested_on_desktop_registers_desktop_copy(tmp_path, monkeypatch):
    source = tmp_path / "generated.pdf"
    source.write_bytes(b"%PDF-1.4\ncontent")
    result = SimpleNamespace(
        success=True, verified=True, summary="ok", error_type="", error_message="",
        data={"local_path": str(source), "filename": source.name,
              "mime_type": "application/pdf", "artifact_type": "pdf"},
    )
    registered = []
    monkeypatch.setattr(document_output.database, "recent_messages", lambda *_a, **_k: [
        {"role": "assistant", "content": "楊梅區民生街實價登錄摘要，近一年共有十二筆成交資料。"},
    ])
    monkeypatch.setattr(document_output.registry, "dispatch", lambda *_a, **_k: result)
    monkeypatch.setattr(document_output, "_desktop_path", lambda: tmp_path / "Desktop")
    monkeypatch.setattr(document_output, "_artifact_for_result",
                        lambda _r, _c, **kw: registered.append(kw.get("local_path")) or "art_desktop")

    env = document_output.maybe_handle("幫我把剛剛的實價登錄整理成 PDF 在桌面", "desktop")

    assert env["context_update"]["saved_to_desktop"] is True
    assert registered and Path(registered[0]).parent.name == "Desktop"
    assert Path(registered[0]).read_bytes() == source.read_bytes()
