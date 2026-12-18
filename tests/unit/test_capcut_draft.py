"""A film is also written as a CapCut / 剪映 project (owner, 2026-10-27: 「小言做好成品，另外存
一份剪映草稿」). Checked here on a temporary project folder; never the owner's."""

from __future__ import annotations

import json
from pathlib import Path
import wave

import numpy as np
from PIL import Image

from app.media import capcut_draft as cd


def _wav(path, seconds, rate=24_000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.zeros(int(seconds * rate), dtype="<i2").tobytes())
    return path


def _editor(tmp_path):
    root = tmp_path / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft"
    root.mkdir(parents=True)
    (root / "root_meta_info.json").write_text(json.dumps(
        {"all_draft_store": [{"draft_name": "owner's own"}], "draft_ids": 1, "root_path": str(root)}),
        encoding="utf-8")
    return {"app": "CapCut", "root": root, "exe": "CapCut-not-running.exe", "version": "7.1.0"}


def _timeline(tmp_path):
    pics = []
    for k in range(3):
        p = tmp_path / f"scene{k + 1:02d}.png"
        Image.new("RGB", (1920, 1080), (40 * k, 80, 120)).save(p)
        pics.append(p)
    voice = _wav(tmp_path / "narration.wav", 12.0)
    music = _wav(tmp_path / "music.wav", 14.0)
    return cd.Timeline(
        name="小言_買房三個坑", width=1920, height=1080, seconds=12.0,
        pieces=[cd.Piece(p, 4.0 * k, 4.0, push_in=True) for k, p in enumerate(pics)],
        sounds=[cd.Sound(voice, 0.0, 12.0, 1.0, "旁白"), cd.Sound(music, 0.0, 12.0, 0.3, "配樂", fade_out=1.0)],
        words=[cd.Words("第一次買房", 0.3, 3.0, "title"), cd.Words("很多人以為", 0.5, 2.0),
               cd.Words("存夠頭期款就好", 1.8, 3.5)],
        cover=pics[0])


def test_the_film_becomes_a_project_with_its_own_media(tmp_path):
    editor = _editor(tmp_path)
    got = cd.write(_timeline(tmp_path), editor)
    folder = editor["root"] / got["name"]
    doc = json.loads((folder / "draft_content.json").read_text(encoding="utf-8"))
    assert doc["canvas_config"] == {"width": 1920, "height": 1080, "ratio": "original"}
    assert doc["duration"] == 12_000_000
    kinds = [t["type"] for t in doc["tracks"]]
    assert kinds == ["video", "audio", "audio", "text", "text"]
    main = doc["tracks"][0]["segments"]
    assert [s["target_timerange"] for s in main] == [{"start": 4_000_000 * k, "duration": 4_000_000}
                                                       for k in range(3)]
    assert all(s["common_keyframes"] for s in main)                # the slow push-in
    # Every file the project uses was copied beside it: the production folder is pruned later.
    for m in doc["materials"]["videos"] + doc["materials"]["audios"]:
        assert m["path"].startswith(str(folder).replace("\\", "/") + "/小言素材/")
    assert (folder / "draft_cover.jpg").exists()
    # Subtitles on one track never overlap.
    subs = doc["tracks"][3]["segments"]
    assert subs[1]["target_timerange"]["start"] >= sum(subs[0]["target_timerange"].values())
    texts = [json.loads(m["content"])["text"] for m in doc["materials"]["texts"]]
    assert "第一次買房" in texts and "存夠頭期款就好" in texts
    # Every reference a segment makes exists.
    ids = {m["id"] for arr in doc["materials"].values() if isinstance(arr, list) for m in arr}
    for t in doc["tracks"]:
        for s in t["segments"]:
            assert s["material_id"] in ids and set(s["extra_material_refs"]) <= ids


def test_it_says_capcut_made_it_and_leaves_the_paths_to_capcut(tmp_path):
    """CapCut refused a draft that said 剪映 made it and named its own folder (「目前的專案
    來自異常路徑」); written like this, it opened and saved (2026-10-27)."""
    editor = _editor(tmp_path)
    index = (editor["root"] / "root_meta_info.json").read_text(encoding="utf-8")
    got = cd.write(_timeline(tmp_path), editor)
    folder = editor["root"] / got["name"]
    doc = json.loads((folder / "draft_content.json").read_text(encoding="utf-8"))
    assert doc["platform"]["app_source"] == "cc" and doc["last_modified_platform"]["app_source"] == "cc"
    meta = json.loads((folder / "draft_meta_info.json").read_text(encoding="utf-8"))
    assert meta["draft_fold_path"] == meta["draft_root_path"] == meta["draft_name"] == ""
    assert meta["tm_duration"] == 12_000_000 and meta["draft_cover"] == "draft_cover.jpg"
    # The editor's own project list is never written.
    assert (editor["root"] / "root_meta_info.json").read_text(encoding="utf-8") == index


def test_an_existing_project_is_never_replaced(tmp_path):
    editor = _editor(tmp_path)
    (editor["root"] / "小言_買房三個坑").mkdir()
    got = cd.write(_timeline(tmp_path), editor)
    assert got["name"] == "小言_買房三個坑 (2)"


def test_editors_are_found_where_they_keep_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "_local", lambda: tmp_path)
    assert cd._find_editors() == []
    (tmp_path / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft").mkdir(parents=True)
    (tmp_path / "CapCut" / "Apps" / "7.1.0.2881").mkdir(parents=True)
    (tmp_path / "CapCut" / "Apps" / "6.9.0.100").mkdir(parents=True)
    found = cd._find_editors()
    assert [e["app"] for e in found] == ["CapCut"] and found[0]["version"] == "7.1.0.2881"
    assert cd.editors() == []                                      # the tests' guard


def test_an_edit_of_the_owners_footage_uses_it_where_it_is(tmp_path, monkeypatch):
    """A cut of the owner's own clips (01-06 of a party) is laid out from the editor's layout;
    the footage is referenced where it is, only what 小言 made is copied."""
    import tempfile

    from app import paths

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))   # the tests' tmp_path is in TEMP
    footage = tmp_path / "owner" / "01.mp4"
    footage.parent.mkdir()
    footage.write_bytes(b"x")
    made_music = Path(paths.DATA_ROOT) / "music_test_capcut.wav"
    _wav(made_music, 30.0)
    monkeypatch.setattr(cd, "_media_size", lambda p: (1080, 1920, 20.0, False))
    layout = {"fps": 30, "total": 9.0,
              "clips": [{"path": str(footage), "start": 2.0, "end": 8.0, "speed": 1.0, "image": False,
                         "film_start": 0.0, "film_seconds": 4.5},
                        {"path": str(footage), "start": 10.0, "end": 20.0, "speed": 2.0, "image": False,
                         "film_start": 4.0, "film_seconds": 5.0}],
              "captions": [{"text": "猛男穿上女僕裝", "start": 0.5, "end": 3.0}],
              "title": "全場／笑翻", "title_seconds": 3.0, "music": str(made_music), "music_start": 4.0,
              "music_volume": 0.4, "voiceover": "", "original_volume": 0.8}
    tl = cd.from_layout("小言_尾牙", layout, 1080, 1920)
    assert [(p.start, p.seconds, p.speed) for p in tl.pieces] == [(0.0, 4.0, 1.0), (4.0, 5.0, 2.0)]
    assert tl.words[-1].text == "全場\n笑翻"
    editor = _editor(tmp_path)
    got = cd.write(tl, editor)
    doc = json.loads((editor["root"] / got["name"] / "draft_content.json").read_text(encoding="utf-8"))
    assert {m["path"] for m in doc["materials"]["videos"]} == {str(footage).replace("\\", "/")}
    assert "/小言素材/" in doc["materials"]["audios"][0]["path"]
    fast = doc["tracks"][0]["segments"][1]
    assert fast["speed"] == 2.0 and fast["source_timerange"] == {"start": 10_000_000, "duration": 10_000_000}
    music = doc["tracks"][1]["segments"][0]
    assert music["source_timerange"]["start"] == 4_000_000
    made_music.unlink()


def test_the_reply_always_says_the_project_is_there():
    """The project is made unasked, so the owner must hear of it: the live 01-06 edit's reply
    left it out (2026-10-27). Said once - not again when the reply already names it."""
    from app.agent import loop
    from app.tools import video_produce

    note = video_produce._short_project_note({"app": "CapCut", "name": "小言_尾牙精華"})
    steps = [{"owner_note": "\n".join(["以後都不打字（你上次說的）", note])}]
    said = loop._with_owner_notes("影片剪好了。", steps)
    assert "小言_尾牙精華" in said and "以後都不打字" in said
    named = loop._with_owner_notes("影片剪好了，也存了 CapCut 專案「小言_尾牙精華」。", steps)
    assert named.count("小言_尾牙精華") == 1
    assert video_produce._short_project_note({"error": "x"}) == ""
