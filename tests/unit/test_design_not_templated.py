"""「我希望小言剪影片、產圖不要套版」: every film had the same centred box and bottom
bar, one font and one rotation of transitions; every poster the same band. Designs
now come from the model's choices and, where it leaves them open, from the content."""

from __future__ import annotations

import numpy as np
from PIL import Image

from app.media import design, poster_layout
from app.media import video_production as vp


def _half_busy(busy_band: str) -> Image.Image:
    """A calm picture with fine detail in one band only."""
    rng = np.random.default_rng(0)
    a = np.full((800, 450, 3), 120, np.uint8)
    rows = {"top": slice(40, 250), "center": slice(290, 510), "bottom": slice(530, 740)}[busy_band]
    a[rows] = rng.integers(0, 255, a[rows].shape)
    return Image.fromarray(a)


def test_words_go_where_the_picture_is_calm():
    assert design.calm_position(_half_busy("bottom")) in ("top", "center")
    assert design.calm_position(_half_busy("top")) in ("bottom", "center")
    # The band the subtitles use is left alone.
    assert design.calm_position(_half_busy("top"), avoid=("bottom",)) == "center"


def test_the_accent_comes_from_the_picture():
    red = np.zeros((200, 200, 3), np.uint8)
    red[..., 0] = 220
    red[..., 1] = 40
    hex_ = design.accent_color(Image.fromarray(red))
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    assert r > 200 and g < 120
    assert design.accent_color(Image.new("RGB", (100, 100), (128, 128, 128))) == ""


def test_typefaces_are_real_and_differ():
    roles = design.available_fonts()
    assert "黑體" in roles and len(roles) >= 3
    a, b = design.font("楷體", 40), design.font("黑體", 40)
    assert getattr(a, "path", "") != getattr(b, "path", "")
    assert design.font_role("標楷體") == "楷體" and design.font_role("nonsense") == "黑體"


def _scenes(n=5):
    return [vp.Scene(narration=f"第{i}段", text=f"重點{i}") for i in range(n)]


def test_two_films_do_not_share_one_look():
    calm = vp._design(vp.Production(scenes=_scenes(), title="母親節回憶", music_mood="emotional"), _scenes())
    loud = vp._design(vp.Production(scenes=_scenes(), title="電競大賽", music_mood="energetic", style_key="poster"),
                      _scenes())
    assert calm["font"] != loud["font"]
    assert calm["title_style"] != loud["title_style"]
    assert calm["text_style"] != loud["text_style"]
    assert set(calm["transitions"]).isdisjoint({"glitch", "flash"})       # no glitch in a tender film
    assert len(set(loud["transitions"])) > 1                               # and cuts are varied


def test_the_models_choices_win():
    sc = _scenes(3)
    sc[2].transition = "page_turn"
    look = vp._design(vp.Production(scenes=sc, title="x", font="明體", text_style="underline",
                                    accent="#123456", title_position="center", transition="auto"), sc)
    assert look["font"] == "明體" and look["text_style"] == "underline" and look["accent"] == "#123456"
    assert look["title_position"] == "center" and look["transitions"][1] == "page_turn"


def test_camera_moves_vary_scene_to_scene():
    moves = design.motions_for(6, "台南小吃")
    assert all(a != b for a, b in zip(moves, moves[1:])) and len(set(moves)) == 4


def test_no_lonely_two_character_subtitle():
    lines = vp.caption_pieces("來到美食之都台南，你知道嗎？", 12)
    assert all(len(ln) > 2 for ln in lines), lines


def test_poster_words_vary_by_choice_and_stay_off_the_subject():
    pic = _half_busy("bottom")
    looks = set()
    for style in poster_layout.STYLES:
        out = poster_layout.lay_out(pic, title="府城魚肚香", subtitle="香煎虱目魚肚", position="auto",
                                    color="auto", style=style, font="楷體")
        looks.add(hash(np.asarray(out).tobytes()))
        changed = np.abs(np.asarray(out, dtype=int) - np.asarray(pic, dtype=int)).sum(axis=2) > 30
        rows = np.flatnonzero(changed.any(axis=1))
        assert rows.size and rows.max() < 530, style            # nothing drawn on the busy bottom
    assert len(looks) == len(poster_layout.STYLES)


def test_image_text_design_is_not_one_band_for_every_poster():
    from app.tools.image_create import _text_design

    # Coarse detail everywhere (fine noise turns smooth when the picture is shrunk to be read).
    yy, xx = np.indices((800, 600))
    tiles = (((yy // 12) + (xx // 12)) % 2 * 200 + 20).astype(np.uint8)
    busy_pic = Image.fromarray(np.dstack([tiles] * 3))
    styles = {_text_design(busy_pic, {}, title)["style"]
              for title in ("中秋快樂", "社區二手市集", "週年慶", "電競之夜", "親子共讀", "年終尾牙", "花博")}
    assert len(styles) >= 3
    assert _text_design(busy_pic, {"text_style": "plain", "font": "明體"}, "x")["style"] == "plain"


def test_words_never_cross_a_face_even_when_asked():
    pic = Image.new("RGB", (450, 800), (120, 120, 120))
    face_in_middle = [(0.35, 0.40, 0.30, 0.18)]
    calm = design.calm_position(pic, faces=face_in_middle)
    assert calm != "center"
    assert design.keep_or_move(pic, "center", calm, face_in_middle) == calm
    assert design.keep_or_move(pic, "bottom", "top", []) == "bottom"      # a free choice is kept


def test_a_landscape_photo_is_judged_as_the_vertical_film_shows_it():
    wide = Image.new("RGB", (1600, 900))
    assert design.as_framed(wide, "9:16").size == (506, 900)
    assert design.as_framed(wide, "").size == (1600, 900)


def test_an_edit_of_own_footage_keeps_titles_off_faces(monkeypatch, tmp_path):
    from app.media import video_editor as ve
    from app.tools import video

    pic = tmp_path / "p.png"
    Image.new("RGB", (900, 1600), (110, 120, 130)).save(pic)
    monkeypatch.setattr(design, "faces_in", lambda img: [(0.3, 0.08, 0.4, 0.2)])   # a face at the top
    look = video._edit_design({"aspect": "9:16"}, [ve.Clip(pic, seconds=3)])
    assert look["title_position"] != "top"
    asked = video._edit_design({"aspect": "9:16", "title_position": "top"}, [ve.Clip(pic, seconds=3)])
    assert asked["title_position"] != "top"                        # even when asked: never across a face
    styles = {video._edit_design({}, [ve.Clip(tmp_path / f"{n}.png", seconds=3)])["text_style"]
              for n in ("a", "b", "c", "d", "e", "f", "g", "h")}
    assert len(styles) >= 3                                          # not one look for every video
