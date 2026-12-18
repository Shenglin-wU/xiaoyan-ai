"""Step 2: the bundled (isolated) browser autoplays media WITH sound, so background
「播 X」 actually plays. The flag is scoped to OUR browser only — never the user's Chrome.
"""

from __future__ import annotations

from app.browser import worker


def test_bundled_args_add_autoplay_with_sound():
    out = worker.bundled_launch_args(["--disable-notifications"])
    assert "--autoplay-policy=no-user-gesture-required" in out
    assert "--disable-notifications" in out               # base args preserved


def test_bundled_args_do_not_mutate_input():
    base = ["--a"]
    worker.bundled_launch_args(base)
    assert base == ["--a"]                                # caller's list untouched (system path safe)
