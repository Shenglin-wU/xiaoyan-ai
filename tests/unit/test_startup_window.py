"""The startup window and what the launcher registers (owner, 2026-11-20).

The window is drawn here without a screen: the frame buffers are checked directly.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from app.bootstrap import autostart, orb_picture, progress_window as pw, stop

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def layout():
    return pw.Layout(1.0)


@pytest.fixture(scope="module")
def background(layout):
    return pw.render_background(layout)


def _px(buf, layout, x, y):
    i = (y * layout.w + x) * 4
    return tuple(buf[i:i + 4])


def test_the_card_is_opaque_and_its_corners_and_shadow_are_soft(layout, background):
    L = layout
    inside = _px(background, L, L.card_x + L.card_w // 2, L.card_y + L.card_h // 2)
    assert inside[3] == 255
    corner = _px(background, L, L.card_x, L.card_y)          # the rounded corner: not painted
    assert corner[3] < 60
    below = _px(background, L, L.card_x + L.card_w // 2, L.card_y + L.card_h + 8)
    assert 10 < below[3] < 120                               # a soft shadow, not a hard line
    far = _px(background, L, 1, 1)
    assert far[3] < 5


def test_the_bar_eases_forward_and_never_runs_back():
    v = 0.1
    for _ in range(10):
        nv = pw.ease(v, 0.5, 1 / 60)
        assert v < nv <= 0.5
        v = nv
    assert pw.ease(0.6, 0.3, 1 / 60) == 0.6


def test_a_frame_is_cheap_and_the_light_moves(layout, background):
    frames = pw.Frames(layout, background)
    frames.prepare_one()
    t0 = time.perf_counter()
    a = bytes(frames.compose(frames.started + 0.4, 0.5))
    b = bytes(frames.compose(frames.started + 0.9, 0.5))
    per = (time.perf_counter() - t0) / 2
    assert per < 0.01, per                                   # well inside a 15 ms frame
    assert a != b                                            # the sweep moved along the bar


def test_the_real_ball_plays_without_a_square_around_it(layout, background, tmp_path):
    n = layout.orb_patch
    # A stand-in rest loop: an opaque dot in a transparent square, two frames.
    frame = bytearray(n * n * 4)
    c = n // 2
    for y in range(c - 5, c + 5):
        for x in range(c - 5, c + 5):
            frame[(y * n + x) * 4:(y * n + x) * 4 + 4] = bytes((200, 120, 40, 255))
    path = orb_picture.write(tmp_path / orb_picture.file_name(n), [bytes(frame), bytes(frame)], n,
                             tint="天空藍", version=1, loop_s=12.0)
    found = orb_picture.find(n, tmp_path)
    assert found and found[1]["n"] == 2 and path.is_file()
    frames = pw.Frames(layout, background, found)
    frames.prepare_one()
    out = frames.compose(frames.started, 0.3)
    L = layout
    # the picture's transparent corner is the card itself, row by row (no seam)
    for y in (L.orb_y0, L.orb_y0 + n - 1):
        assert _px(out, L, L.orb_x0, y)[:3] == _px(background, L, L.orb_x0, y)[:3]
    assert _px(out, L, L.orb_x0 + c, L.orb_y0 + c)[:3] == (200, 120, 40)


def test_the_ball_draws_its_own_rest_loop_in_its_colour(tmp_path, monkeypatch):
    from app.orb import launcher_picture, render

    monkeypatch.setattr(launcher_picture, "draw", lambda size, frames=90: [bytes(size * size * 4)] * 2)
    out = tmp_path / "pic.bin"
    old = render.current_tint()
    try:
        render.set_tint("櫻花粉")
        assert launcher_picture.write(out, 1.0, force=True) == out
        assert launcher_picture.up_to_date(out)
        render.set_tint("天空藍")                       # a new colour: drawn again
        assert not launcher_picture.up_to_date(out)
    finally:
        render.set_tint(old)
    meta, frames = orb_picture.read(out)
    assert meta["w"] == orb_picture.size_for(1.0) and len(frames) == 2 and meta["tint"] == "櫻花粉"


def test_a_real_rest_frame_is_the_size_asked():
    from app.orb import launcher_picture

    frames = launcher_picture.draw(64, 2)
    assert len(frames) == 2 and all(len(f) == 64 * 64 * 4 for f in frames)
    assert max(frames[0][3::4]) == 255 and frames[0][3] == 0     # a ball in a clear square


def test_a_picture_drawn_for_another_screen_scale_is_resized():
    src = bytes(range(4)) * (4 * 4)
    assert len(orb_picture.resample(src, 4, 8)) == 8 * 8 * 4
    assert orb_picture.resample(src, 4, 4) is src


def test_the_installer_carries_a_picture_when_built():
    text = (ROOT / "scripts" / "build_installer.py").read_text(encoding="utf-8")
    assert "app.orb.launcher_picture" in text and "orb_default.bin" in text


def test_logon_start_is_the_launcher_by_a_quoted_windowless_python(tmp_path):
    (tmp_path / "python311").mkdir()
    (tmp_path / "python311" / "python.exe").write_bytes(b"")
    (tmp_path / "python311" / "pythonw.exe").write_bytes(b"")
    cmd = autostart.launch_command(tmp_path)
    assert cmd.startswith(f'"{tmp_path / "python311" / "pythonw.exe"}" ')
    assert "XiaoyanLauncher.pyw" in cmd and cmd.endswith("--packaged")
    assert "wscript" not in cmd.lower() and "powershell" not in cmd.lower()


def test_stop_ends_only_this_installs_processes(tmp_path, monkeypatch):
    root = tmp_path / "XiaoyanAI"
    root.mkdir()
    other = tmp_path / "newxiaoyan"
    table = {10: (1, "pythonw.exe"), 11: (1, "python.exe"), 12: (1, "pythonw.exe"),
             13: (1, "chrome.exe"), os.getpid(): (99, "python.exe")}
    lines = {10: f'"{root}\\python311\\pythonw.exe" -m app.orb',
             11: f'"{root}\\.venv\\Scripts\\python.exe" -m app.runtime.supervisor',
             12: f'"{other}\\.venv\\Scripts\\pythonw.exe" -m app.orb',     # a development copy
             13: f'"{root}\\x\\chrome.exe"'}
    monkeypatch.setattr(stop.procs, "snapshot", lambda: table)
    monkeypatch.setattr(stop.procs, "command_line", lambda pid: lines.get(pid, f'"{root}\\me.py"'))
    assert sorted(stop.ours(root)) == [10, 11]


def test_the_launch_chain_has_no_script_host_left():
    for gone in ("LaunchXiaoyan.vbs", "StartXiaoyan.ps1", "scripts/manage_autostart.ps1",
                 "scripts/initialize_user_data.ps1"):
        assert not (ROOT / gone).exists(), gone
    iss = "\n".join(line for line in (ROOT / "scripts" / "installer.iss").read_text(encoding="utf-8").splitlines()
                    if not line.lstrip().startswith((";", "//"))).lower()
    assert "wscript" not in iss and "powershell" not in iss and "executionpolicy" not in iss
    assert "signeduninstaller=yes" in iss
