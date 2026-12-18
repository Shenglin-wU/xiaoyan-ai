"""Any screen shape, screen recordings, changing any piece of a finished edit, and
learning the owner's taste from what they change."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.media import aspects, edit_history, edit_taste, footage_read
from app.media import video_editor as ve
from app.media import video_effects as fx


# ── shapes ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("asked, shape", [
    ("抖音", "9:16"), ("剪成 Reels 的", "9:16"), ("YouTube", "16:9"), ("IG貼文", "4:5"),
    ("電影寬螢幕", "21:9"), ("2.35:1", "2.35:1"), ("1920x1080", "16:9"), ("4：3", "4:3"),
    ("original", "original"), ("", "original"), ("8:1", "original"), ("隨便", "original")])
def test_every_way_of_naming_a_shape(asked, shape):
    assert aspects.normalize(asked) == shape


def test_any_shape_has_a_frame_size_in_whole_rows():
    for shape in ("21:9", "2.35:1", "4:5", "3:2", "9:16"):
        w, h = ve.target_size(shape, (1920, 1080))
        assert w % 4 == 0 and h % 4 == 0 and max(w, h) <= 1920
        assert abs(w / h - aspects.value(shape)) < 0.02
    assert aspects.nearest("21:9", ("1:1", "16:9", "9:16")) == "16:9"


# ── screen recordings ───────────────────────────────────────────────────────

def _ui_picture(seed: int = 0) -> Image.Image:
    img = Image.new("RGB", (1280, 720), (245, 246, 248))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1280, 60), fill=(32, 33, 36))
    d.rectangle((0, 60, 220, 720), fill=(230, 233, 240))
    for k in range(8):
        d.rectangle((260, 100 + k * 70, 1200, 150 + k * 70), fill=(255, 255, 255), outline=(200, 200, 205))
        d.text((280, 115 + k * 70), f"項目 {k + seed}", fill=(30, 30, 30))
    return img


def _photo() -> Image.Image:
    rng = np.random.default_rng(4)
    y = np.linspace(0, 1, 720)[:, None, None]
    base = np.concatenate([120 + 80 * y, 140 + 40 * y, 90 + 60 * y], axis=2) * np.ones((1, 1280, 1))
    return Image.fromarray(np.clip(base + rng.normal(0, 12, base.shape), 0, 255).astype("uint8"))


def test_a_screen_is_told_from_a_camera_picture():
    assert footage_read.screen_like(_ui_picture())
    assert not footage_read.screen_like(_photo())


def test_the_place_that_lasted_wins_over_a_flash_nearby():
    spots = [(1.0, 0.7, 0.5, 0.01), (2.0, 0.71, 0.5, 0.01), (3.0, 0.72, 0.51, 0.01),   # typing
             (5.0, 0.74, 0.5, 0.02),                                                  # a dialog closing
             (6.0, 0.1, 0.3, 0.02), (7.0, 0.11, 0.31, 0.02), (8.0, 0.12, 0.3, 0.02)]   # a menu in use
    segs = footage_read.focus_segments(spots)
    assert [round(s[2], 1) for s in segs] == [0.7, 0.1]
    assert all(b - a >= 1.0 for a, b, _x, _y in segs)


def test_the_view_closes_in_on_the_place_and_brings_it_to_the_middle():
    e = fx.Effect("zoom_follow", 1.0, 4.0, strength=5.0, focus=(0.8, 0.5))
    scale, dx, _dy = fx.camera_pose([e], 2.5, 10.0)
    assert scale > 1.8
    shown = 0.5 + (0.8 - 0.5) * scale + dx               # where the focus lands on screen
    assert abs(shown - 0.5) < abs(0.8 - 0.5)                # nearer the middle than it was
    assert 0.5 + (0.0 - 0.5) * scale + dx <= 0.0 + 1e-6     # and the left edge never shows
    assert fx.camera_pose([e], 0.5, 10.0)[0] == 1.0


# ── changing any piece ──────────────────────────────────────────────────────

def _entry():
    return {"payload": {"clips": [{"path": "a.mp4"}], "edit_style": "viral",
                        "storyboard": [{"kind": "callout", "at": "最重要", "text": "別跳過！"},
                                       {"kind": "counter", "at": "三倍", "to": 3, "suffix": "倍"}]},
            "sheet": {"beats": [{"n": 1, "kind": "emoji", "what": "🔥", "start": 0.8, "auto": True, "src": None},
                                {"n": 2, "kind": "callout", "what": "別跳過！", "start": 3.0, "src": 0},
                                {"n": 3, "kind": "counter", "what": "3倍", "start": 6.0, "src": 1}]}}


def test_numbers_from_the_sheet_remove_and_change_the_right_pieces():
    merged, problems = edit_history.apply(_entry(), {"revise_last": True, "remove_items": [1, 3, 9],
                                                     "change_items": [{"n": 2, "text": "千萬別跳過"}]})
    assert [b["kind"] for b in merged["storyboard"]] == ["callout"]
    assert merged["storyboard"][0]["text"] == "千萬別跳過"
    assert merged["auto_emoji_skip"] == [0.8]               # the editor's own emoji at 0:00.8 is not put back
    assert problems == ["沒有第 9 個"]
    assert merged["edit_style"] == "viral" and "revise_last" not in merged


def test_changing_an_automatic_emoji_puts_the_owners_in_its_place():
    merged, _ = edit_history.apply(_entry(), {"change_items": [{"n": 1, "emoji": "💾"}]})
    assert merged["auto_emoji_skip"] == [0.8]
    assert merged["storyboard"][-1] == {"kind": "emoji", "start": 0.8, "emoji": "💾"}


def test_subtitle_fixes_keep_the_times_and_accumulate():
    words = [(0.0, 0.5, "先"), (0.5, 1.0, "燒錄"), (1.0, 1.5, "檔案")]
    fixed = edit_history.fix_words(words, [{"from": "燒錄", "to": "備份一下"}])
    assert [w for _s, _e, w in fixed] == ["先", "備份一下", "檔案"]          # untouched words kept whole
    assert fixed[1][0] == pytest.approx(0.5) and fixed[1][1] == pytest.approx(1.0)
    across = edit_history.fix_words(words, [{"from": "錄檔", "to": "存"}])
    assert "".join(w for _s, _e, w in across) == "先燒存案"
    entry = {"payload": {"subtitle_fixes": [{"from": "a", "to": "b"}],
                         "storyboard": [{"kind": "illustration", "at": "先燒錄", "prompt": "disk"}]}, "sheet": {}}
    merged, _ = edit_history.apply(entry, {"subtitle_fixes": [{"from": "燒錄", "to": "備份"}]})
    assert [f["from"] for f in merged["subtitle_fixes"]] == ["a", "燒錄"]
    assert merged["storyboard"][0]["at"] == "先備份"                     # the picture follows the word
    assert "subtitle_fixes" not in edit_history.REVISION_KEYS              # kept for the next revision


def test_the_sheet_is_numbered_in_film_order_and_said(tmp_path):
    plan = ve.Plan(clips=[], aspect="9:16")
    sheet = edit_history.sheet([{"kind": "callout", "what": "別跳過！", "start": 5.0},
                                {"kind": "emoji", "what": "🔥", "start": 1.0}],
                               [{"start": 0.0, "text": "大家好"}], plan)
    assert [b["n"] for b in sheet["beats"]] == [1, 2] and sheet["beats"][0]["kind"] == "emoji"
    said = edit_history.describe(sheet)
    assert "1. 0:01 表情「🔥」" in said and "2. 0:05 大字「別跳過！」" in said


def test_an_earlier_video_is_found_by_its_name():
    out = ve.Plan(clips=[])
    for name in ("台南美食_1.mp4", "電腦提速_2.mp4"):
        edit_history.record({"clips": [], "title": name}, __import__("pathlib").Path("C:/v") / name,
                            edit_history.sheet([], [], out))
    assert edit_history.find("台南")["name"] == "台南美食_1.mp4"
    assert edit_history.find("")["name"] == "電腦提速_2.mp4"
    assert edit_history.find("不存在") is None


# ── learning the owner's taste ──────────────────────────────────────────────

def test_a_habit_is_two_same_changes_in_a_row_and_a_new_choice_ends_it():
    edit_taste.forget()
    assert edit_taste.learn("edit", {"caption_look": "underline", "clips": ["x"]}) == []
    learned = edit_taste.learn("edit", {"caption_look": "underline"})
    assert learned and "底線" in learned[0]
    payload, applied = edit_taste.apply("edit", {"clips": ["y"]})
    assert payload["caption_look"] == "underline" and applied == {"caption_look": "underline"}
    asked, applied = edit_taste.apply("edit", {"caption_look": "box"})
    assert asked["caption_look"] == "box" and not applied                  # what is asked wins
    edit_taste.learn("edit", {"caption_look": "card"})
    assert "caption_look" not in edit_taste.habits("edit")
    edit_taste.learn("edit", {"hook": False})
    edit_taste.learn("edit", {"hook": False})
    assert "開頭鉤子：不要" in edit_taste.describe(edit_taste.apply("edit", {})[1])
    assert edit_taste.forget("edit", "hook") == 2 and "hook" not in edit_taste.habits("edit")
    assert edit_taste.habits("produce") == {}                              # each tool learns its own
