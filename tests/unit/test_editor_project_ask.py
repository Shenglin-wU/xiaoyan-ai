"""Whether a film is also a CapCut / 剪映 project is the owner's choice, asked by 小言 in its own
words before a new film (owner, 2026-10-27). Live: with only the loop note the brain went
straight on; on the cut of 01-03 it passed editor_draft=false itself and nobody was asked."""

from __future__ import annotations

from app.agent import editor_project_ask as epa
from app.media import capcut_draft


def _installed(monkeypatch, app="CapCut"):
    monkeypatch.setattr(capcut_draft, "editors", lambda: [{"app": app}] if app else [])


def test_a_new_film_is_asked_about_first(monkeypatch):
    _installed(monkeypatch)
    film = "把桌面剪影片資料夾裡的 01 到 03 剪成一支 15 秒的短影音"
    assert "CapCut" in epa.note(film) and "editor_draft" in epa.note(film)
    stop = epa.ask_first(None, film, revision=False)
    assert "先用你自己的話問" in stop and "剪映" in stop
    # The model's own guess does not count while the owner's sentence is the film request.
    assert epa.ask_first(False, film, revision=False)


def test_the_answer_or_the_sentence_decides(monkeypatch):
    _installed(monkeypatch)
    assert epa.choice_for_call(None, "要") is True
    assert epa.choice_for_call(None, "不用。") is False
    assert epa.ask_first(None, "要", revision=False) == ""
    said = "幫我做一支夜市影片，順便存成剪映專案"
    assert epa.choice_for_call(None, said) is True and epa.ask_first(None, said, revision=False) == ""
    assert epa.choice_for_call(None, "幫我做一支影片，不要專案") is False
    assert "不用再問" in epa.note(said)


def test_no_question_for_revisions_other_work_or_no_editor(monkeypatch):
    _installed(monkeypatch)
    assert epa.ask_first(None, "幫我做一支夜市影片", revision=True) == ""
    assert epa.note("幫我看這支影片在說什麼，給我逐字稿") == ""
    assert epa.note("幫我播一支夜市影片") == ""
    _installed(monkeypatch, app="")
    assert epa.note("幫我做一支夜市影片") == "" and epa.ask_first(None, "幫我做一支夜市影片", False) == ""


def test_without_an_editor_it_is_mentioned_once(monkeypatch):
    _installed(monkeypatch, app="")
    first = epa.not_installed_note()
    assert "CapCut" in first and "剪映" in first
    assert epa.not_installed_note() == ""
