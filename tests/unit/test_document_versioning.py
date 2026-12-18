"""Asking for the same document twice must not destroy the first one.

The office tools built a filename from the title and saved straight onto it. The
second 「做成 Word 檔」 overwrote the first file, and when the safety layer caught
the overwrite it stopped the task to ask permission for the very thing the user had
just requested — so the same request succeeded or stalled depending on what was
already on disk. file_write has auto-versioned since it was written; these had not.
"""

from __future__ import annotations

from pathlib import Path

from app.tools import office


def test_a_second_document_gets_its_own_name(tmp_path):
    target = tmp_path / "提案.docx"
    assert office._fresh(target) == target

    target.write_text("first", encoding="utf-8")
    second = office._fresh(target)
    assert second != target
    assert second.name == "提案_1.docx"
    assert target.read_text(encoding="utf-8") == "first", "the first file must survive"

    second.write_text("second", encoding="utf-8")
    assert office._fresh(target).name == "提案_2.docx"


def test_every_produced_document_is_versioned(tmp_path, monkeypatch):
    """All four producers, not just the one that was reported.

    They share ONE target rule, _office_target, which versions both branches: the
    output folder and the path the user named.
    """
    source = Path("app/tools/office.py").read_text(encoding="utf-8")
    helper = source.split("def _office_target", 1)[1].split("def _where", 1)[0]
    assert helper.count("_fresh(") == 2
    for ext in ("xlsx", "docx", "pdf", "pptx"):
        assert f'"{ext}")' in source.split("def _office_target", 1)[1], ext
    assert "path = _out_dir() / _safe_name(" not in source
    assert "_fresh(_out_dir()" not in source.split("def _where", 1)[1], \
        "no producer picks its own path around the shared rule"

    from app.files import workspace_policy

    monkeypatch.setattr(workspace_policy, "can_write", lambda p: True)
    named = tmp_path / "夜市.pptx"
    named.write_bytes(b"first")
    assert office._office_target({"path": str(named)}, "夜市", "pptx").name == "夜市_1.pptx"
    assert office._office_target({"path": str(tmp_path / "報告")}, "報告", "pdf").name == "報告.pdf"


def test_the_versioning_rule_has_one_definition():
    """A second copy of 「what does _1 mean」 would drift from file_write's."""
    source = Path("app/tools/office.py").read_text(encoding="utf-8")
    assert "from app.files.service import _versioned" in source
