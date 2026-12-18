"""The local document index (2026-10-21): passages, ranking, and the note naming the
owner's indexed folders to the model."""

from __future__ import annotations

import pytest

from app.files import doc_index


@pytest.fixture()
def _own_db(tmp_path, monkeypatch):
    monkeypatch.setattr(doc_index, "_db_path", lambda: tmp_path / "index.db")


def test_passages_break_near_a_sentence_end_and_overlap():
    text = ("第一句話。" * 60) + "\n" + ("第二段。" * 60)
    parts = doc_index._split(text)
    assert all(len(p) <= doc_index.CHUNK_CHARS for p in parts)
    assert all(p.endswith("。") for p in parts[:-1])
    assert len(parts) == 2 and parts[1][:20] in parts[0]       # the second starts inside the first


def test_the_rarer_word_decides(tmp_path, _own_db):
    folder = tmp_path / "docs"
    folder.mkdir()
    for n in range(6):
        (folder / f"通知{n}.txt").write_text(f"社區通知第{n}號：本週打掃公共區域。", encoding="utf-8")
    (folder / "停水.txt").write_text("社區通知：十月三十日停水，請提早儲水。", encoding="utf-8")
    assert doc_index.refresh(str(folder))["files"] == 7
    found = doc_index.search(["社區通知", "停水"], folder=str(folder))
    assert found["passages"][0]["file"] == "停水.txt"
    assert doc_index.search(["一"], folder=str(folder))["passages"] == []      # one character is no word


def test_indexed_folders_are_named_to_the_model(monkeypatch):
    from app.agent import loop
    from app.files import doc_index

    monkeypatch.setattr(doc_index, "folders", lambda: [{"folder": "D:\\家裡\\保險", "refreshed_at": 1.0,
                                                        "files": 12}])
    note = loop._indexed_docs_note([{"name": "docs_search"}])
    assert "保險（12 個檔）" in note and "docs_search" in note
    assert loop._indexed_docs_note([{"name": "weather"}]) == ""
    monkeypatch.setattr(doc_index, "folders", lambda: [])
    assert loop._indexed_docs_note([{"name": "docs_search"}]) == ""


def test_saying_the_index_is_built_is_not_a_file_claim():
    from app.agent import completion_claim

    assert not completion_claim.claims_a_file("BOSS，索引已確實建立完成，隨時可以為您查詢文件內容。")
    assert completion_claim.claims_a_file("已經幫你做成 Excel 檔了。")


def test_nested_folders_and_spelling_do_not_fight(tmp_path, _own_db):
    top = tmp_path / "Docs"
    (top / "Sub").mkdir(parents=True)
    (top / "a.txt").write_text("租約押金三萬元", encoding="utf-8")
    (top / "Sub" / "b.txt").write_text("保單理賠電話", encoding="utf-8")
    assert doc_index.refresh(str(top))["added"] == 2
    again = doc_index.refresh(str(top).lower())            # another spelling, same folder
    assert again["added"] == 0 and again["unchanged"] == 2
    assert doc_index.refresh(str(top / "Sub"))["unchanged"] == 1   # the parent's file is reused
    assert doc_index.forget(str(top / "Sub")) == 0         # still the parent's
    assert doc_index.search(["保單"], folder=str(top))["passages"]
    assert doc_index.forget(str(top)) == 2


def test_a_refresh_does_not_hold_up_other_turns(tmp_path, _own_db):
    import threading

    (tmp_path / "x.txt").write_text("內容", encoding="utf-8")
    lock = doc_index._folder_lock(doc_index._norm(str(tmp_path)))
    lock.acquire()                                         # a refresh of this folder is running
    try:
        done = []
        t = threading.Thread(target=lambda: done.append(doc_index.folders()))
        t.start()
        t.join(5)
        assert done == [[]]
    finally:
        lock.release()


def test_an_index_sentence_does_not_hide_a_real_file_claim():
    from app.agent import completion_claim

    assert completion_claim.claims_a_file("索引建好了，也已經幫你做成 Excel 檔了。")
