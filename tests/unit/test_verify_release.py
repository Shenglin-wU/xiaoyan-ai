import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_release  # noqa: E402


def _zip(path: Path, names: list[str]) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.writestr(name, "x")


def test_verify_release_allows_app_runtime_source(tmp_path):
    z = tmp_path / "clean.zip"
    _zip(z, verify_release.REQUIRED_RELEASE_MEMBERS + [
        "newxiaoyan/app/runtime/supervisor.py",
    ])

    rep = verify_release.verify(z)

    assert rep["ok"] is True
    assert rep["forbidden_count"] == 0
    assert rep["clean_state_checks"]["runtime_data"] is True
    assert rep["required_present"] is True


def test_verify_release_rejects_clean_but_incomplete_zip(tmp_path):
    z = tmp_path / "incomplete.zip"
    _zip(z, ["newxiaoyan/app/main.py"])

    rep = verify_release.verify(z)

    assert rep["ok"] is False
    assert rep["forbidden_count"] == 0
    assert rep["required_present"] is False
    assert "newxiaoyan/scripts/record_field_acceptance.py" in rep["missing_required"]


def test_verify_release_rejects_install_local_state(tmp_path):
    z = tmp_path / "dirty.zip"
    _zip(z, [
        "newxiaoyan/runtime/db/xiaoyan.db",
        "newxiaoyan/runtime/orb_auth.json",
        "newxiaoyan/runtime/orb_key.json",
        "newxiaoyan/runtime/server.log",
    ])

    rep = verify_release.verify(z)

    assert rep["ok"] is False
    assert rep["clean_state_checks"]["runtime_data"] is False
    assert rep["clean_state_checks"]["databases"] is False
    assert rep["clean_state_checks"]["auth_tokens"] is False
    assert rep["clean_state_checks"]["secrets_keys"] is False
    assert rep["clean_state_checks"]["logs_cache"] is False


def test_verify_release_rejects_packaged_routines_or_schedules(tmp_path):
    z = tmp_path / "routine-state.zip"
    _zip(z, verify_release.REQUIRED_RELEASE_MEMBERS + [
        "newxiaoyan/runtime/routines/daily.json",
        "newxiaoyan/export/routines.json",
        "newxiaoyan/export/scheduled_tasks.json",
    ])

    rep = verify_release.verify(z)

    assert rep["ok"] is False
    assert rep["clean_state_checks"]["routines_schedules"] is False
    assert "newxiaoyan/runtime/routines/daily.json" in rep["classified_hits"]["routines_schedules"]
