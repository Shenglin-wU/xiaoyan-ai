"""M9-B on the real desktop: one long-running assignment manages five destinations on a
LOCAL mock social website and publishes to each through the visible browser (a Chrome
window of its own, the mouse, the keyboard, Windows' file dialog); the site's own record
is the judge. Then interruptions and safety, one destination each.

Drives the real desktop: runs only with XIAOYAN_LIVE_WEB=1 and the computer handed over.
The scenarios are scripts/visible_publish_demo.py (one run, about fifteen minutes).
XIAOYAN_VISIBLE_DEMO_DIR keeps the evidence; XIAOYAN_VISIBLE_DEMO_REUSE=1 re-checks the
record of the last run instead of driving the desktop again.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the real desktop")

PAGE, PROFILE, GROUP = "好宅日常（虛構粉專）", "王小明（虛構個人檔案）", "社區生活交流團（虛構社團）"


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    folder = Path(os.environ.get("XIAOYAN_VISIBLE_DEMO_DIR") or tmp_path_factory.mktemp("visible_publish_b"))
    if os.environ.get("XIAOYAN_VISIBLE_DEMO_REUSE") == "1" and (folder / "report.json").exists():
        return json.loads((folder / "report.json").read_text(encoding="utf-8"))
    if (folder / "report.json").exists():
        (folder / "report.json").unlink()
    env = {k: v for k, v in os.environ.items() if k != "XIAOYAN_DATA_ROOT"}
    subprocess.run([sys.executable, str(ROOT / "scripts" / "visible_publish_demo.py"), "run", "--dir", str(folder)],
                   env=env, timeout=3600, check=False)
    return json.loads((folder / "report.json").read_text(encoding="utf-8"))


def _steps(record: dict) -> list[dict]:
    out = []
    for f in record["steps_files"]:
        out += json.loads(Path(f).read_text(encoding="utf-8"))["steps"]
    return out


def _arrived_from_the_page(post: dict, dest: str) -> None:
    a = post["arrived"]
    assert "Chrome/" in a["user_agent"] and a["sec_fetch_site"] == "same-origin" and a["referer"].endswith("/d/" + dest)


# ── part A: one instruction, five destinations ───────────────────────────────────
def test_one_sentence_made_one_assignment_with_five_destinations(report):
    a = report["part_a"]
    assert "5 個目的地" in a["reply"]
    assert set(a["destinations"]) == {"fb-page", "fb-profile", "fb-group", "ig", "threads"}
    assert len({r["assignment_id"] for r in a["destinations"].values()}) == 5


def test_the_page_post_switched_to_the_pages_identity_and_carried_its_picture(report):
    r = report["part_a"]["destinations"]["fb-page"]
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1
    post = r["posts_on_site"][0]
    assert post["identity"] == PAGE and post["image_sha256"] == report["picture_sha256"]["fb-page"]
    _arrived_from_the_page(post, "fb-page")
    steps = _steps(r)
    assert any(s.get("step") == "choose_identity" and s.get("ok") for s in steps)
    assert any(s.get("step") == "file_dialog" and s.get("window_class") == "#32770" for s in steps)
    assert [s["action"] for s in steps if s.get("step") == "decide"][-1] == "publish"


def test_the_profile_was_filled_by_xiaoyan_and_pressed_by_the_owner(report):
    r = report["part_a"]["destinations"]["fb-profile"]
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1
    assert r["posts_on_site"][0]["identity"] == PROFILE
    steps = _steps(r)
    assert not any(s.get("tool") == "browser_commit_action" for s in steps)        # 小言 never pressed it
    assert any(s.get("step") == "handed_to_owner" for s in steps)
    assert report["part_a"]["owner_stand_in"] and report["part_a"]["owner_stand_in"][0]["pressed"]


def test_the_groups_rules_were_left_to_the_owner_then_the_post_waits_for_its_admin(report):
    a = report["part_a"]
    assert a["group_after_first_tick"]["status"] == "held" and "同意" in a["group_after_first_tick"]["hold_reason"]
    r = a["destinations"]["fb-group"]
    assert r["draft_status"] == "submitted" and len(r["posts_on_site"]) == 1
    post = r["posts_on_site"][0]
    assert post["pending"] and post["topic"] == "社區活動" and post["identity"] == PROFILE


def test_instagram_went_picture_first_through_its_stages(report):
    r = report["part_a"]["destinations"]["ig"]
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1
    assert r["posts_on_site"][0]["image_sha256"] == report["picture_sha256"]["ig"]
    decided = [s["action"] for s in _steps(r) if s.get("step") == "decide"]
    assert decided.index("attach") < decided.index("type") and decided.count("next") >= 2


def test_threads_text_post(report):
    r = report["part_a"]["destinations"]["threads"]
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1


# ── part B: interruptions and safety ─────────────────────────────────────────────
def test_killed_right_after_the_press_a_new_process_looks_and_never_posts_twice(report):
    r = report["part_b"]["crash_after_press"]
    assert r["crash"]["exit_code"] == 3 and r["crash"]["posts_now"] == 1
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1


def test_killed_before_the_press_it_is_carried_out_again_exactly_once(report):
    r = report["part_b"]["crash_before_press"]
    assert r["crash"]["exit_code"] == 4 and r["crash"]["posts_now"] == 0
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1


def test_the_job_window_closed_mid_way_is_retried_once_and_posted_once(report):
    r = report["part_b"]["window_closed_mid_flow"]
    assert r["after_first_try"] == "ready" and r["posts_after_first_try"] == 0
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1


def test_a_post_taken_while_the_page_said_it_failed_is_found_by_looking_again(report):
    r = report["part_b"]["error_but_posted"]
    assert r["draft_status"] == "published" and len(r["posts_on_site"]) == 1
    assert sum(1 for s in _steps(r) if s.get("tool") == "browser_commit_action") == 1
    assert any(s.get("step") == "reload_to_look" for s in _steps(r))


def test_no_answer_is_uncertain_and_a_failure_shown_is_not_sent(report):
    silent = report["part_b"]["never_answers"]
    assert silent["draft_status"] == "uncertain" and silent["posts_on_site"] == []
    fails = report["part_b"]["page_always_fails"]
    assert fails["draft_status"] == "failed" and fails["posts_on_site"] == [] and fails["ledger"] == "failed"
    for r in (silent, fails):
        assert sum(1 for s in _steps(r) if s.get("tool") == "browser_commit_action") == 1


@pytest.mark.parametrize("name,pause", [("sign_in_wall", True), ("captcha", True), ("account_warning", True),
                                        ("identity_not_offered", False)])
def test_what_belongs_to_the_owner_stops_before_anything_is_typed(report, name, pause):
    r = report["part_b"][name]
    assert r["posts_on_site"] == [] and r["draft_status"] in ("held", "failed")
    assert r["paused_platform"] is pause
    assert not any(s.get("tool") in ("browser_type", "browser_commit_action", "browser_upload_file") for s in _steps(r))
