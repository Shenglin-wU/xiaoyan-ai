"""網站給了「下載技能檔」，下載到的 .zip 沒有任何地方可以裝。

The site's skill cards offer a zip download, and `POST /api/skills/install-zip`
has accepted one for a while -- but nothing in any UI ever called it. The orb's
技能市集 window only had 安裝 buttons for skills fetched over the network, so a
person who downloaded a skill file was holding something the product could not
open. That is a download that leads nowhere, and the marketplace page told people
to do it.

These cover the piece that was missing: the orb builds a correct multipart body,
and the real endpoint installs from it.
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest

from app.orb import app as orb


def _skill_zip() -> bytes:
    buf = io.BytesIO()
    manifest = {"id": "market_demo_skill", "name": "示範技能",
                "description": "測試用", "version": "0.1.0",
                "permissions": [], "allowed_tools": [], "enabled": True}
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("market_demo_skill/skill.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("market_demo_skill/SKILL.md", "# 示範技能")
    return buf.getvalue()


class _Replay:
    """Feed a real server response back through the urlopen contract."""

    def __init__(self, response):
        self._body = response.content

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Sent:
    def __init__(self, request):
        self.body = request.data
        self.headers = {k.lower(): v for k, v in request.headers.items()}

    def read(self):
        return json.dumps({"ok": True, "skill": {"name": "示範技能"}}).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_orb_body_is_parsed_by_the_server_it_posts_to(tmp_path, monkeypatch):
    """The orb hand-builds the multipart body, so prove the real server reads it.

    Asserting on the bytes we wrote would only restate them. This posts exactly what
    _post_skill_zip puts on the wire at the endpoint it puts it on -- including a
    Chinese filename, which is where a hand-rolled body usually goes wrong.
    """
    from fastapi.testclient import TestClient

    from app.main import app as fastapi_app

    path = tmp_path / "示範技能.zip"
    path.write_bytes(_skill_zip())
    captured = {}

    def _urlopen(request, timeout=0):
        captured["body"] = request.data
        captured["content_type"] = request.headers["Content-type"]
        return _Sent(request)

    monkeypatch.setattr(orb.urllib.request, "urlopen", _urlopen)
    orb._post_skill_zip("http://127.0.0.1:8800/api/skills/install-zip", str(path))

    assert captured["content_type"].startswith("multipart/form-data; boundary=")
    client = TestClient(fastapi_app)
    response = client.post("/api/skills/install-zip", content=captured["body"],
                           headers={"Content-Type": captured["content_type"]})
    assert response.status_code == 200, response.text
    assert response.json().get("ok"), response.text


def test_a_downloaded_zip_installs_through_the_real_endpoint(tmp_path):
    """End to end against the app the orb actually posts to."""
    from fastapi.testclient import TestClient

    from app.main import app as fastapi_app

    client = TestClient(fastapi_app)
    files = {"file": ("示範技能.zip", _skill_zip(), "application/zip")}
    response = client.post("/api/skills/install-zip", files=files,
                           data={"owner_confirmed": "true"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("ok"), body


def test_the_owner_is_shown_what_the_skill_wants_before_it_is_installed(tmp_path, monkeypatch):
    """The gate is the point: a downloaded skill is a stranger's code.

    The first post is a preview -- it comes back ok=False with the skill it read,
    which is what the orb puts in front of the owner. Only the second post, after a
    yes, installs. Posting owner_confirmed=true immediately would walk past the one
    check that exists for a file from the internet.
    """
    from fastapi.testclient import TestClient

    from app.main import app as fastapi_app

    path = tmp_path / "示範技能.zip"
    path.write_bytes(_skill_zip())
    client = TestClient(fastapi_app)
    posted = []

    def _urlopen(request, timeout=0):
        posted.append(client.post("/api/skills/install-zip", content=request.data,
                                  headers={"Content-Type": request.headers["Content-type"]}))
        return _Replay(posted[-1])

    monkeypatch.setattr(orb.urllib.request, "urlopen", _urlopen)

    preview = orb._post_skill_zip("http://127.0.0.1:8800/api/skills/install-zip",
                                  str(path), owner_confirmed=False)
    assert preview["ok"] is False
    assert preview["reason"] == "owner_confirmation_required"
    assert preview["skill"]["name"] == "示範技能"
    assert "permissions" in preview["skill"]

    installed = orb._post_skill_zip("http://127.0.0.1:8800/api/skills/install-zip",
                                    str(path), owner_confirmed=True)
    assert installed["ok"], installed
