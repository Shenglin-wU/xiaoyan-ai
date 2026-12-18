"""A finished film comes with a cover; asking for only a cover does not re-cut it.

「把 001、002 剪成一部影片並介紹這間房子」 came back titled 「質感好房開箱導覽」 and
with no cover - the cover was made only for high-view edits or when asked.
"""

from __future__ import annotations

from pathlib import Path

from app.tools import video


def test_only_a_cover_is_recognised():
    assert video._asks_only_for_a_cover({"cover": True, "revise_last": True})
    assert video._asks_only_for_a_cover({"cover": True, "clips": ["a.mp4"], "title": "好房"})
    assert not video._asks_only_for_a_cover({"cover": True, "revise_last": True, "captions": ["x"]})
    assert not video._asks_only_for_a_cover({"revise_last": True, "title": "新標題"})
    assert not video._asks_only_for_a_cover({"cover": False, "clips": ["a.mp4"]})


def test_cover_only_uses_the_source_footage_and_the_title(monkeypatch, tmp_path):
    film = tmp_path / "精選房屋導覽.mp4"
    film.write_bytes(b"0")
    src = [tmp_path / "001.mp4", tmp_path / "002.mp4"]
    for f in src:
        f.write_bytes(b"0")
    from app.media import cover, edit_history

    monkeypatch.setattr(edit_history, "load", lambda: [{
        "output": str(film), "payload": {"clips": [{"path": str(s)} for s in src],
                                         "title": "質感好房開箱導覽", "aspect": "9:16"}}])
    monkeypatch.setattr(video, "_readable", lambda raw: Path(str(raw)) if raw and Path(str(raw)).exists() else None)
    seen = {}

    def fake_make(sources, out_png, *, title="", aspect="", font="", **kw):
        seen.update(sources=[Path(s).name for s in sources], title=title, aspect=aspect, out=Path(out_png).name)
        return {"path": str(out_png), "width": 1080, "height": 1920, "face": False, "title_position": "top"}
    monkeypatch.setattr(cover, "make", fake_make)

    r = video._cover_only({"cover": True, "clips": [str(film)]})
    assert r.success and r.data["mime_type"] == "image/png"
    assert seen == {"sources": ["001.mp4", "002.mp4"], "title": "質感好房開箱導覽",
                    "aspect": "9:16", "out": "精選房屋導覽_封面.png"}
    assert "沒有重剪" in r.summary


def test_a_titled_or_joined_film_gets_one_by_default():
    import inspect

    src = inspect.getsource(video._shapes_and_cover)
    assert "plan.viral or title or len(sources) > 1" in src
