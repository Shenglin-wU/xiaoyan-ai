"""An imported skill never becomes a built-in.

A zip whose skill.json said managed_by "xiaoyan" installed as a built-in and could
then never be deleted; one reusing a built-in's id installed 「ok」 and was silently
put back by bundled.sync().
"""
from __future__ import annotations

import io
import json
import shutil
import zipfile

import pytest

from app import paths
from app.skills import bundled, store


def _zip(skill_id: str, **extra) -> bytes:
    manifest = {"id": skill_id, "name": "匯入技能", "version": "9.9.9",
                "description": "test", **extra}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{skill_id}/skill.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr(f"{skill_id}/SKILL.md", "# 匯入技能\n照著做。\n")
    return buf.getvalue()


@pytest.fixture()
def cleanup():
    made = []
    yield made
    for sid in made:
        shutil.rmtree(paths.SKILLS_PATH / sid, ignore_errors=True)


def test_an_import_claiming_to_be_builtin_is_stored_as_a_user_skill(cleanup):
    cleanup.append("imported_claims_builtin")
    res = store.install_from_zip_bytes(_zip("imported_claims_builtin", managed_by="xiaoyan"),
                                       owner_confirmed=True, source_name="x.zip")
    assert res["ok"] is True
    assert res["installed"]["managed_by"] != store.BUILTIN_MANAGED_BY
    gone = store.delete_skill("imported_claims_builtin", owner_confirmed=True)
    assert gone["ok"] is True, "the owner can delete what they imported"


def test_importing_over_a_builtin_id_is_refused_honestly(cleanup):
    bundled.sync()
    builtin_id = sorted(p.name for p in bundled.BUNDLED_ROOT.iterdir() if p.is_dir())[0]
    before = (paths.SKILLS_PATH / builtin_id / "skill.json").read_text(encoding="utf-8")
    res = store.install_from_zip_bytes(_zip(builtin_id), owner_confirmed=True,
                                       source_name="y.zip")
    assert res["ok"] is False and res["reason"] == "builtin_skill_id_taken"
    assert res["message"]
    after = (paths.SKILLS_PATH / builtin_id / "skill.json").read_text(encoding="utf-8")
    assert after == before, "the built-in was not touched"


def test_rollback_may_still_restore_a_builtin_revision():
    bundled.sync()
    builtin_id = sorted(p.name for p in bundled.BUNDLED_ROOT.iterdir() if p.is_dir())[0]
    store.set_enabled(builtin_id, False)     # snapshots the enabled revision first
    history = store.version_history(builtin_id)
    assert history
    res = store.rollback(builtin_id, history[0]["revision"], owner_confirmed=True)
    assert res["ok"] is True
    assert res["installed"]["managed_by"] == store.BUILTIN_MANAGED_BY
    store.set_enabled(builtin_id, True)
