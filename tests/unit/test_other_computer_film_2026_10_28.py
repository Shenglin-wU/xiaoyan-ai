"""What another person's first film turned up (2026-10-27, owner's screenshots): 「剪 2 分鐘」
came out 1 min 29 s, the film went to Videos/小言作品 instead of the footage's folder, nobody
was asked about a CapCut project (the film was made in the turn 「為甚麼無法做」), and asking
for the project afterwards re-cut the whole film until the turn ran out of time."""

from __future__ import annotations

import pytest

from pathlib import Path

import numpy as np

from app.agent import editor_project_ask as epa
from app.media import capcut_draft, video_analysis


def _scores(monkeypatch, n=200):
    rng = np.random.default_rng(3)
    monkeypatch.setattr(video_analysis, "frame_scores", lambda p: {
        "seconds": n, "duration": float(n), "motion": rng.random(n), "loudness": rng.random(n),
        "sharpness": rng.random(n), "brightness": np.full(n, 120.0)})


def test_highlights_reach_the_length_asked(monkeypatch):
    _scores(monkeypatch)
    for target in (30.0, 60.0, 120.0, 150.0):
        picks = video_analysis.highlights(Path("x.mp4"), target)
        got = sum(e - s for s, e, _ in picks)
        assert abs(got - target) <= 0.6, (target, got)
        assert all(b[0] >= a[1] for a, b in zip(picks, picks[1:]))      # in order, no overlap


def test_a_short_film_says_why():
    from app.tools import video

    assert video._length_note(120, 89, 89).startswith("素材全部加起來只有 1 分 29 秒")
    assert "比你要的 2 分鐘短" in video._length_note(120, 400, 89)
    assert video._length_note(120, 400, 119) == ""
    assert video._length_note(0, 400, 50) == ""


def test_the_film_goes_beside_its_footage(monkeypatch, tmp_path):
    from app.files import workspace_policy
    from app.media import video_editor as ve
    from app.tools import video

    folder = tmp_path / "小樹" / "童話森林" / "影片"
    folder.mkdir(parents=True)
    clips = [ve.Clip(folder / f"{i}.mp4") for i in range(3)]
    monkeypatch.setattr(capcut_draft, "_stays_where_it_is", lambda p: True)
    monkeypatch.setattr(workspace_policy, "can_create_new", lambda p: True)
    monkeypatch.setattr("app.paths.PROJECT_ROOT", tmp_path / "elsewhere")   # pytest's tmp is inside the repo
    assert video._beside_footage(clips) == folder.resolve()
    # Spread over two folders of one property: the folder they share.
    (folder.parent / "空拍").mkdir()
    clips.append(ve.Clip(folder.parent / "空拍" / "a.mp4"))
    assert video._beside_footage(clips) == folder.parent.resolve()
    # Not a folder 小言 may add to: the usual place.
    monkeypatch.setattr(workspace_policy, "can_create_new", lambda p: False)
    assert video._beside_footage(clips) != folder.parent.resolve()


def test_our_own_film_in_the_folder_is_not_footage(monkeypatch, tmp_path):
    from app.media import edit_history
    from app.media import video_editor as ve
    from app.tools import video

    clips = [ve.Clip(tmp_path / n) for n in ("a.mp4", "b.mp4", "童話森林_精華.mp4")]
    monkeypatch.setattr(edit_history, "made_here", lambda paths: {str(tmp_path / "童話森林_精華.mp4")})
    kept, note = video._without_our_films(clips)
    assert [c.path.name for c in kept] == ["a.mp4", "b.mp4"] and "童話森林_精華.mp4" in note
    one, _ = video._without_our_films(clips[2:])
    assert len(one) == 1                                  # alone it is a revision, handled elsewhere


def test_a_continued_film_request_is_asked_about_once(monkeypatch):
    monkeypatch.setattr(capcut_draft, "editors", lambda: [{"app": "CapCut"}])
    monkeypatch.setattr(epa, "_ASKED", {})
    # The film is made in the turn that only says 「為甚麼無法做」: still asked.
    assert epa.ask_first(None, "為甚麼無法做", revision=False)
    assert epa.ask_first(False, "為甚麼無法做", revision=False)          # the same turn: the model's guess
    # The owner's answer, in words no fixed rule reads: the model's value carries it.
    assert epa.ask_first(True, "好啊存一份", revision=False) == ""
    assert epa.ask_first(True, "好啊存一份", revision=False) == ""          # every call of that turn
    # Answered once, the conversation's later films go on with that answer: one film was
    # asked about three times (installed log, 2026-11-15 - 「我要存」, then 「那要自己加字」).
    assert epa.ask_first(None, "再幫我剪一支 30 秒的", revision=False) == ""
    assert epa.ask_first(None, "那要自己加字", revision=False) == ""
    # After the window, a new film is asked about again.
    epa._ASKED[epa._conversation()]["at"] -= epa.ASK_WINDOW_S + 1
    assert epa.ask_first(None, "再幫我剪一支 30 秒的", revision=False)


def _a_made_film(monkeypatch, tmp_path):
    from app.media import edit_history

    film = tmp_path / "童話森林_精華.mp4"
    film.write_bytes(b"film")
    clip = tmp_path / "IMG_0001.MOV"
    clip.write_bytes(b"x")
    tl = capcut_draft.Timeline("小言_童話森林_精華", 1080, 1920, 12.0,
                               pieces=[capcut_draft.Piece(clip, 0.0, 12.0, source_start=3.0)])
    capcut_draft.remember(film, tl)
    edit_history.record({"clips": [{"path": str(clip)}], "no_text": True}, film, {})
    return film


def test_a_project_afterwards_is_written_without_cutting_again(monkeypatch, tmp_path):
    from app.agent import turn_context
    from app.media import video_editor as ve
    from app.tools import video

    film = _a_made_film(monkeypatch, tmp_path)
    root = tmp_path / "drafts"
    root.mkdir()
    monkeypatch.setattr(capcut_draft, "editors", lambda: [{"app": "CapCut", "root": root, "exe": "x.exe"}])
    monkeypatch.setattr(capcut_draft, "content", lambda tl, media, app="CapCut": {"pieces": len(tl.pieces)})
    monkeypatch.setattr(capcut_draft, "_running", lambda exe: False)
    monkeypatch.setattr(ve, "edit", lambda *a, **k: (_ for _ in ()).throw(AssertionError("re-cut")))
    turn_context.set_owner_text("我需要建立專案 我需要修改")
    try:
        assert video.asks_only_for_a_project({"revise_last": True, "editor_draft": None, "clips": []})
        res = video._video_edit({"revise_last": True, "clips": []})
    finally:
        turn_context.set_owner_text("")
    assert res.success and res.verified, res.summary
    assert "沒有重剪" in res.summary and film.name in res.summary
    assert (root / "小言_童話森林_精華" / "draft_meta_info.json").exists()


def test_a_project_without_capcut_says_so_every_time(monkeypatch, tmp_path):
    from app.agent import turn_context
    from app.tools import video

    _a_made_film(monkeypatch, tmp_path)
    monkeypatch.setattr(capcut_draft, "editors", lambda: [])
    turn_context.set_owner_text("我需要建立專案")
    try:
        for _ in range(2):
            res = video._video_edit({"revise_last": True, "editor_draft": True, "clips": []})
            assert not res.success and "沒有裝 CapCut 或剪映" in res.error_message and "app_install" in res.error_message
    finally:
        turn_context.set_owner_text("")


def test_a_change_to_the_film_is_not_a_project_only_call(monkeypatch):
    from app.agent import turn_context
    from app.tools import video

    turn_context.set_owner_text("字幕大一點，也存成專案")
    try:
        assert not video.asks_only_for_a_project({"revise_last": True, "editor_draft": True,
                                                  "caption_size": "large"})
    finally:
        turn_context.set_owner_text("")


def test_an_old_file_link_is_opened_with_a_fresh_token(monkeypatch):
    """A 「點此下載」 in an older reply carries a 10-minute token; clicked later it answered
    {"ok":false,"reason":"expired"}. The orb asks for a fresh link first."""
    import io
    import json as _json

    from app.orb import app as orb

    old = orb.BACKEND + "/api/artifacts/abc123/download?token=old"

    def fake_urlopen(url, timeout=None):
        assert url == orb.BACKEND + "/api/artifacts/abc123"
        return io.BytesIO(_json.dumps({"ok": True, "artifact": {
            "download_url": "/api/artifacts/abc123/download?token=new",
            "preview_url": "/api/artifacts/abc123/preview?token=new2"}}).encode("utf-8"))

    monkeypatch.setattr(orb.urllib.request, "urlopen", fake_urlopen)
    assert orb._fresh_artifact_link(old) == orb.BACKEND + "/api/artifacts/abc123/download?token=new"
    assert orb._fresh_artifact_link(old.replace("download", "preview")).endswith("token=new2")
    assert orb._fresh_artifact_link("https://twfzai.com/x") == "https://twfzai.com/x"

    def down(url, timeout=None):
        raise OSError("server not up")

    monkeypatch.setattr(orb.urllib.request, "urlopen", down)
    assert orb._fresh_artifact_link(old) == old          # the old link is still tried


def test_the_question_asked_in_words_is_answered_by_the_next_sentence(monkeypatch):
    """Installed log, 2026-11-15: the model asked about the CapCut project in its own words
    (the loop note), 「我要存」 answered it, and the tool refused - nobody had 「asked」."""
    from app.agent import media_intent

    monkeypatch.setattr(capcut_draft, "editors", lambda: [{"app": "CapCut"}])
    monkeypatch.setattr(epa, "_ASKED", {})
    monkeypatch.setattr(epa, "_conversation", lambda: "conv-1")
    monkeypatch.setattr(media_intent, "is_video_request", lambda t: True)
    assert "先用你自己的話問" in epa.note("幫我把桌面剪影片資料夾裡的影片剪一支")
    assert epa.ask_first(None, "我要存", revision=False) == ""
    assert epa.answered() is True
    assert "不要再問" in epa.note("你幫我重剪一支溫馨的")


@pytest.mark.parametrize("said,choice", [("我要存", True), ("要存一份", True), ("好，存", True), ("我不要", False),
                                         ("不存", False), ("那要自己加字", None)])
def test_short_answers_to_the_project_question(said, choice):
    assert epa.choice_for_call(None, said) is choice


def test_a_length_the_owner_did_not_ask_for_is_not_his():
    from app.tools import video

    assert video._length_note(30, 0, 24, asked=False) == ""
    assert "比你要的" in video._length_note(30, 0, 24, asked=True)
