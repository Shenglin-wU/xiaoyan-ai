"""Local skill export + in-app update check (the local half of the cloud features).

The cloud upload/download/auto-update SOURCE is intentionally NOT wired here — these cover
the on-device pieces: export an installed skill to a shareable .zip, and a check-for-updates
that is HONEST that no remote source is connected yet.
"""

from __future__ import annotations

import io
import zipfile

from app import paths
from app.product import store as product_store
from app.skills import store as skill_store


def _make_skill(skill_id: str) -> None:
    d = paths.SKILLS_PATH / skill_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "skill.json").write_text(
        '{"id":"%s","name":"匯出測試","description":"d","version":"0.1.0","permissions":[]}' % skill_id,
        encoding="utf-8")
    (d / "SKILL.md").write_text("# 匯出測試\n步驟一二三。", encoding="utf-8")
    (d / "extra.txt").write_text("bundled file", encoding="utf-8")


def test_export_skill_zip_bundles_manifest_readme_and_files():
    _make_skill("export_demo")
    fname, data = skill_store.export_skill_zip("export_demo")
    assert fname == "export_demo.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
    assert "export_demo/skill.json" in names
    assert "export_demo/SKILL.md" in names
    assert "export_demo/extra.txt" in names


def test_install_skill_zip_uses_same_owner_confirmation_gate():
    _make_skill("zip_import_demo")
    _fname, data = skill_store.export_skill_zip("zip_import_demo")

    preview = skill_store.install_from_zip_bytes(data, owner_confirmed=False,
                                                source_name="zip_import_demo.zip")
    assert preview["ok"] is False
    assert preview["reason"] == "owner_confirmation_required"

    installed = skill_store.install_from_zip_bytes(data, owner_confirmed=True,
                                                  source_name="zip_import_demo.zip")
    assert installed["ok"] is True
    assert installed["installed"]["id"] == "zip_import_demo"


def test_install_skill_zip_rejects_zip_slip_paths():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../skill.json", "{}")
        zf.writestr("../SKILL.md", "# bad")

    res = skill_store.install_from_zip_bytes(buf.getvalue(), owner_confirmed=True)

    assert res == {"ok": False, "reason": "unsafe_zip_path"}


def test_install_skill_zip_rejects_oversized_archive(monkeypatch):
    monkeypatch.setattr(skill_store, "MAX_SKILL_ZIP_BYTES", 10)

    res = skill_store.install_from_zip_bytes(b"x" * 11, owner_confirmed=True)

    assert res == {"ok": False, "reason": "zip_too_large"}


def test_install_skill_zip_rejects_too_many_files(monkeypatch):
    monkeypatch.setattr(skill_store, "MAX_SKILL_ZIP_FILES", 2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("many/skill.json", '{"id":"many","name":"Many"}')
        zf.writestr("many/SKILL.md", "# Many")
        zf.writestr("many/extra.txt", "extra")

    res = skill_store.install_from_zip_bytes(buf.getvalue(), owner_confirmed=True)

    assert res == {"ok": False, "reason": "zip_too_many_files"}


def test_install_skill_zip_rejects_large_member(monkeypatch):
    monkeypatch.setattr(skill_store, "MAX_SKILL_ZIP_MEMBER_BYTES", 8)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("large/skill.json", '{"id":"large","name":"Large"}')
        zf.writestr("large/SKILL.md", "# Large")

    res = skill_store.install_from_zip_bytes(buf.getvalue(), owner_confirmed=True)

    assert res == {"ok": False, "reason": "zip_member_too_large"}


def test_export_unknown_skill_is_honest_error():
    import pytest
    with pytest.raises(ValueError):
        skill_store.export_skill_zip("no_such_skill_xyz")


def test_export_rejects_a_bad_id_no_traversal():
    import pytest
    with pytest.raises(ValueError):
        skill_store.export_skill_zip("../../etc/passwd")


def test_export_excludes_symlink_pointing_outside_the_skill_folder(tmp_path):
    import pytest
    _make_skill("symlink_demo")
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET_OUTSIDE", encoding="utf-8")
    link = paths.SKILLS_PATH / "symlink_demo" / "leak.txt"
    try:
        link.symlink_to(secret)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted on this platform/user")
    _fname, data = skill_store.export_skill_zip("symlink_demo")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        blob = b"".join(zf.read(n) for n in zf.namelist())
    assert b"SECRET_OUTSIDE" not in blob   # a symlink out of the folder must not be exported


def test_check_for_updates_is_honest_when_the_feed_is_unreachable(monkeypatch):
    """Was: the source is never connected. It is now — the API asks the same feed the
    desktop orb asks, instead of telling the owner 「雲端更新來源尚未連接」 while the orb
    offered them the update. Unreachable must still never read as 「已是最新」."""
    from app.orb import auth

    def unreachable():
        raise OSError("no route to host")

    monkeypatch.setattr(auth, "latest_version", unreachable)
    res = product_store.check_for_updates()
    assert res["update_source_connected"] is False
    assert res["current_version"]
    assert "連不上" in res["message"]


def test_publish_then_check_then_dismiss_update(monkeypatch):
    from app.orb import auth, updater

    # Offline: this test is about the local notice list, not the release feed.
    monkeypatch.setattr(auth, "latest_version", lambda: {"version": "0.0.1"})
    monkeypatch.setattr(updater, "update_plan",
                        lambda info, current_version="": {"can_install": False,
                                                          "version": "0.0.1"})
    pub = product_store.publish_update_notice(version="9.9.9", title="測試新版",
                                              notes="n", download_url="https://example.com/x")
    nid = pub["id"]
    res = product_store.check_for_updates()
    assert any(u["id"] == nid for u in res["available"])
    assert res["up_to_date"] is False
    # dismiss → no longer in the available list
    product_store.set_notice_status(nid, "dismissed")
    res2 = product_store.check_for_updates()
    assert not any(u["id"] == nid for u in res2["available"])
