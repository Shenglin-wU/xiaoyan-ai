"""Two windows, two answers about whether there was an update.

The desktop orb was already asking the published release feed and offering 0.1.29
to an install running 0.1.26. /api/product/updates said 「雲端更新來源尚未連接」 and
reported the version as 0.6.0-slice4 — the internal number, which matches nothing
the owner has ever seen. So whether they heard about a new version depended on
which window they happened to open.

The unwired half was at least honest about being unwired, which is exactly why
nothing looked broken.
"""
from __future__ import annotations

import app
from app.product import store


def test_the_version_reported_is_the_one_on_the_website():
    status = store.update_status()
    assert status["current_version"] == app.RELEASE_VERSION
    assert status["internal_version"] == app.__version__
    assert status["current_version"] != status["internal_version"]


def test_status_endpoint_names_the_product_version():
    from fastapi.testclient import TestClient

    from app.main import app as fastapi_app

    body = TestClient(fastapi_app).get("/api/status").json()
    assert body["release_version"] == app.RELEASE_VERSION


def test_the_api_asks_the_same_feed_as_the_orb(monkeypatch):
    from app.orb import auth, updater

    monkeypatch.setattr(auth, "latest_version",
                        lambda: {"version": "9.9.9", "download_url": "https://x/y.exe"})
    monkeypatch.setattr(updater, "update_plan",
                        lambda info, current_version="": {"can_install": True,
                                                          "version": "9.9.9"})
    result = store.check_for_updates()
    assert result["update_source_connected"] is True
    assert result["up_to_date"] is False
    assert result["latest_version"] == "9.9.9"
    assert app.RELEASE_VERSION in result["message"]


def test_up_to_date_is_reported_as_such(monkeypatch):
    from app.orb import auth, updater

    # up_to_date means BOTH: nothing newer on the feed, and no notice the owner has
    # been shown and not dismissed. Another test in this suite leaves one behind.
    for notice in store.update_status()["available"]:
        store.set_notice_status(notice["id"], "dismissed")
    monkeypatch.setattr(auth, "latest_version",
                        lambda: {"version": app.RELEASE_VERSION})
    monkeypatch.setattr(updater, "update_plan",
                        lambda info, current_version="": {"can_install": False,
                                                          "version": app.RELEASE_VERSION})
    result = store.check_for_updates()
    assert result["up_to_date"] is True
    assert "已是最新版本" in result["message"]


def test_a_feed_outage_is_not_reported_as_up_to_date(monkeypatch):
    """Not reachable is not the same as nothing new — saying 「已是最新」 when the
    check failed is the shape of lie this project exists to avoid."""
    from app.orb import auth

    def boom():
        raise OSError("no route to host")

    monkeypatch.setattr(auth, "latest_version", boom)
    result = store.check_for_updates()
    assert result["update_source_connected"] is False
    assert "連不上" in result["message"]
