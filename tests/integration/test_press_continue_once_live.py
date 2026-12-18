"""Step 3 on the real desktop, LOCAL mock site only (2026-12-13): fill the draft, press the
composer's 「下一步」 once, read the 「貼文設定」 page, press nothing more. A Chrome window of the
session's own, with a browser profile of its own; the mock site's own record proves nothing
was posted.

Drives the real desktop: XIAOYAN_LIVE_WEB=1 and the computer handed over.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the real desktop")
PAGE = "好宅日常（虛構粉專）"
DRAFT = "小言第三步測試 🏠" + chr(10) + "這篇不會發布"


@pytest.fixture(scope="module", autouse=True)
def visible_browser():
    old = os.environ.get("XIAOYAN_BROWSER_RUNTIME")
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    yield
    if old is None:
        os.environ.pop("XIAOYAN_BROWSER_RUNTIME", None)
    else:
        os.environ["XIAOYAN_BROWSER_RUNTIME"] = old


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    folder = tmp_path_factory.mktemp("continue_site")
    proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "mock_social_site.py"), "--dir", str(folder)],
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(50):
        if (folder / "site.json").exists():
            break
        time.sleep(0.2)
    port = json.loads((folder / "site.json").read_text())["port"]
    yield {"folder": folder, "url": f"http://127.0.0.1:{port}"}
    proc.terminate()


def _control(site, **conditions):
    (site["folder"] / "control.json").write_text(json.dumps(conditions), encoding="utf-8")


def _posts(site):
    p = site["folder"] / "posts.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def _run(site, dest="fb-page"):
    from app.social import observation

    c = observation.grant(platform="facebook", kind="page", destination_name=dest, url=f"{site['url']}/d/{dest}",
                          identity=PAGE, level="fill_and_continue", minutes=10, draft_text=DRAFT,
                          acknowledged=list(observation.TEST_CONTINUE_ACKS))
    s = observation.start(c["id"])
    return observation.run(s["id"], evidence_dir=site["folder"] / "evidence" / dest)


def _acting_as(site, who):
    (site["folder"] / "state.json").write_text(json.dumps({"fb_identity": who}, ensure_ascii=False), encoding="utf-8")


def test_acting_as_the_person_holds_before_anything_is_pressed(site):
    """The first live try (2026-12-13): the mock page acted as the person by default and the
    session held at the first look - nothing clicked, nothing typed."""
    _control(site, **{"fb-page": "author_line"})
    _acting_as(site, "王小明（虛構個人檔案）")
    out = _run(site)
    assert out["state"] == "held" and "wrong_account" in out["hold_reasons"]
    assert "browser_click" not in out["calls"] and "browser_type" not in out["calls"]


def test_continue_is_pressed_once_and_the_settings_page_is_read_and_nothing_is_posted(site):
    _control(site, **{"fb-page": "author_line+page_view"})
    _acting_as(site, PAGE)
    out = _run(site)
    (site["folder"] / "session.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    assert out["state"] == "finished", (out["hold_reasons"], out.get("continue"), out.get("fill"))
    assert out["calls"].count("browser_click") == 2          # the entry, then 下一步
    assert out["calls"].count("browser_type") == 1 and out["calls"].count("browser_press_key") == 0
    after = [f for f in out["findings"] if f["step"] == "look_after_continue"][0]["after_continue"]
    assert after["verdict"] == "second_page", after
    labels = {b["label"] for d in after["dialogs"] for b in d["buttons"]}
    assert "發佈" in labels and "返回" in labels
    assert out["continue"]["pressed_label"] == "下一步"
    assert _posts(site) == []                                # the site saw no post


def test_nothing_was_posted(site):
    assert _posts(site) == []
