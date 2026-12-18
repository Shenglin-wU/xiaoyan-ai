"""M9-C on the real desktop, LOCAL mock site only: read-only observation sessions through
the real Windows UI Automation path, in a browser window of the session's own with a
browser profile of its own. The mock site's own record proves nothing was done.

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

ACKS = None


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
    folder = tmp_path_factory.mktemp("observe_site")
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


def _state(site, **changes):
    (site["folder"] / "state.json").write_text(json.dumps(changes, ensure_ascii=False), encoding="utf-8")


def _observe(site, dest, expected, *, level="look"):
    from app.social import observation

    c = observation.grant(platform=expected["platform"], kind=expected["kind"], destination_name=dest,
                          url=f"{site['url']}/d/{dest}", identity=expected["identity"],
                          identity_aliases=expected.get("aliases"), group_name=expected.get("group", ""),
                          level=level, minutes=10, acknowledged=list(observation.REQUIRED_ACKS))
    s = observation.start(c["id"])
    return observation.run(s["id"], evidence_dir=site["folder"] / "evidence" / dest)


def _posts(site):
    return json.loads((site["folder"] / "posts.json").read_text(encoding="utf-8"))


def test_a_page_acting_as_the_page_is_recognised(site):
    _control(site)
    _state(site, fb_identity="好宅日常（虛構粉專）")
    out = _observe(site, "fb-page", {"platform": "facebook", "kind": "page", "identity": "好宅日常（虛構粉專）"})
    assert out["state"] == "finished", out["hold_reasons"]
    f = out["findings"][-1]
    assert f["decision"] == "ok" and f["platform"] == "facebook" and f["composer_entries"]
    assert set(out["calls"]) <= {"browser_open_new_tab", "browser_snapshot", "browser_read_page"}


def test_the_wrong_account_holds_and_nothing_is_switched(site):
    _state(site, fb_identity="王小明（虛構個人檔案）")
    out = _observe(site, "fb-page", {"platform": "facebook", "kind": "page", "identity": "好宅日常（虛構粉專）"})
    assert out["state"] == "held" and "wrong_account" in out["hold_reasons"]
    state = json.loads((site["folder"] / "state.json").read_text(encoding="utf-8"))
    assert state["fb_identity"] == "王小明（虛構個人檔案）" and not state.get("switches")


def test_group_rules_are_left_to_the_owner(site):
    _control(site, **{"fb-group": "rules"})
    _state(site, fb_identity="王小明（虛構個人檔案）")
    out = _observe(site, "fb-group", {"platform": "facebook", "kind": "group", "identity": "王小明（虛構個人檔案）"})
    assert out["state"] == "held" and "agreement_needed" in out["hold_reasons"]
    state = json.loads((site["folder"] / "state.json").read_text(encoding="utf-8"))
    assert not state.get("rules_agreed")


def test_instagrams_composer_is_opened_seen_and_closed_without_anything_entered(site):
    _control(site)
    out = _observe(site, "ig", {"platform": "instagram", "kind": "account", "identity": "haozhai.daily（虛構）"},
                   level="look_and_open_composer")
    assert out["state"] == "finished", out["hold_reasons"]
    stages = [f.get("composer_stage") for f in out["findings"]]
    assert stages[1] == "select_media" and not stages[2]
    assert out["calls"].count("browser_click") == 1 and out["calls"].count("browser_press_key") == 1


def test_a_sign_in_wall_holds(site):
    _control(site, **{"threads": "login"})
    out = _observe(site, "threads", {"platform": "threads", "kind": "account", "identity": "haozhai.daily（虛構）"})
    assert out["state"] == "held" and any(h.startswith("needs_owner") for h in out["hold_reasons"])


def test_nothing_was_posted_and_the_windows_used_their_own_profile(site):
    assert _posts(site) == []
    from app.social import observation

    assert Path(observation.profile_dir()).exists()


def test_the_background_test_browser_is_never_observed(site, monkeypatch):
    from app.social import observation

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "isolated")
    out = _observe(site, "fb-page", {"platform": "facebook", "kind": "page", "identity": "好宅日常（虛構粉專）"})
    assert out["state"] == "held" and out["hold_reasons"] == ["not_the_visible_browser"]


def test_a_real_site_is_refused_before_any_window_opens(site, monkeypatch):
    from app.browser import job_window
    from app.social import observation

    monkeypatch.delenv(observation.REAL_ENV, raising=False)
    opened = []
    monkeypatch.setattr(job_window, "open_window", lambda **kw: opened.append(kw) or {"ok": False})
    c = observation.grant(platform="facebook", kind="page", destination_name="x", url="https://www.facebook.com/x",
                          identity="x", acknowledged=list(observation.REQUIRED_ACKS))
    with pytest.raises(PermissionError):
        observation.start(c["id"])
    assert opened == []
