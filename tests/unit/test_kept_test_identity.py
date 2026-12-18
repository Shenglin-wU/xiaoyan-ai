"""A kept test identity: the owner confirms the test account ONCE, in person; later fill-only runs
recheck it by its profile and need nobody at the computer (owner, 2026-12-07: 「授權一次，之後自行
核對」).

* only a passed account_bind folder made under the answer rule (the owner's own typed answer),
  at most 30 days old and never revoked, is usable; a record answered by anyone else, an old
  one, a revoked one or a missing secret starts nothing - the run never asks instead;
* the run works on a COPY of the binding and secret in its own data, never on the kept folder,
  and removes its copy at the end;
* the copy must hold exactly the account the approval names;
* the rest is the same run: one approval per run, the profile recheck, the model's own check,
  fill only, never create.

The full runs reuse the fill-only test's stand-ins (Windows, the Facebook pages, the model);
made-up names only; nothing is opened, no model is called.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from app import paths
from app.safety import action_authorization as aa
from app.security import keystore
from tests.unit import test_page_creation_fill_only as fill
from tests.unit.test_page_creation_fill_only import ACCOUNT, _run, harness, restored  # noqa: F401 - fixtures


def _kept_folder(root: Path, **record) -> Path:
    """A kept account_bind folder as a passed bind run leaves it."""
    folder = root / "kept"
    for part in ("db/xiaoyan.db", "secrets/secrets.enc", "secrets_keys/fernet.key"):
        (folder / "data" / part).parent.mkdir(parents=True, exist_ok=True)
        (folder / "data" / part).write_bytes(b"x")
    rec = {"scenario": "account_bind", "started_at": time.time(),
           "bind": {"answer": "confirmed", "bound_to_profile": True, "questions_asked": 1,
                    "answer_check": "key_pressed_here_and_console_in_front:auxiliary_not_proof_of_identity"},
           "verdict": {"passed": True}}
    for k, v in record.items():
        if isinstance(v, dict) and isinstance(rec.get(k), dict):
            rec[k].update(v)
        else:
            rec[k] = v
    (folder / "record_bind.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return folder


# 1. which kept folders are usable
def test_a_kept_identity_is_usable_only_when_the_owner_answered_it_lately_and_it_stands(harness, tmp_path):
    assert harness.kept_identity_problem(_kept_folder(tmp_path / "a")) == ""
    cases = {
        "not_the_owners_own_answer": dict(bind={"answered_by": "claude_code_not_the_owner"}),
        "not_confirmed_under_the_answer_rule": dict(bind={"answer_check": ""}),
        "bind_did_not_pass": dict(verdict={"passed": False}),
        "older_than_30_days": dict(started_at=time.time() - 31 * 86400),
    }
    for i, (why, rec) in enumerate(cases.items()):
        assert harness.kept_identity_problem(_kept_folder(tmp_path / str(i), **rec)) == why, why
    revoked = _kept_folder(tmp_path / "r")
    (revoked / "cleanup.json").write_text("{}", encoding="utf-8")
    assert harness.kept_identity_problem(revoked) == "revoked"
    gone = _kept_folder(tmp_path / "g")
    (gone / "data" / "secrets" / "secrets.enc").unlink()
    assert harness.kept_identity_problem(gone) == "binding_or_secret_missing"
    assert harness.kept_identity_problem(tmp_path / "nothing") == "no_bind_record"


def _kept_database(folder: Path, store: dict, **other_settings) -> None:
    import sqlite3

    db = folder / "data" / "db" / "xiaoyan.db"
    db.unlink(missing_ok=True)
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    for k, v in dict(other_settings, confirmed_accounts=store).items():
        con.execute("INSERT INTO settings VALUES (?, ?, '')", (k, json.dumps(v, ensure_ascii=False)))
    con.commit()
    con.close()


BOUND = {"name": "王小明", "kind": "person", "at": 1.0, "source": "owner", "profile_key": "p1:abc",
         "profile_kind": "username"}


def test_only_the_secret_and_the_bound_facebook_account_are_carried_never_the_database(harness, tmp_path):
    kept = _kept_folder(tmp_path)
    _kept_database(kept, {"facebook": [BOUND, {"name": "只記名字", "kind": "person"},
                                       dict(BOUND, name="某粉專", kind="page")],
                          "threads": [dict(BOUND, name="脆帳號")]},
                   approved_content=[{"platform": "facebook", "hash": "h"}], routines=["每天發文"])
    before = {p: (kept / "data" / p).read_bytes() for p in harness._KEPT_PARTS}
    run_data = tmp_path / "run" / "data"
    why, accounts = harness.copy_kept_identity(kept, run_data)
    assert why == "" and accounts == {"facebook": [BOUND]}      # nothing else: no grants, no content, no page
    assert not (run_data / "db" / "xiaoyan.db").exists()        # the database itself is never copied
    assert all((run_data / p).is_file() for p in harness._KEPT_SECRET_PARTS)
    assert harness.copy_kept_identity(kept, run_data)[0] == "run_data_not_fresh"
    harness.remove_copied_identity(run_data)
    assert not any((run_data / p).exists() for p in harness._KEPT_PARTS)
    assert {p: (kept / "data" / p).read_bytes() for p in harness._KEPT_PARTS} == before   # never written
    _kept_database(kept, {"facebook": [{"name": "只記名字", "kind": "person"}]})
    assert harness.copy_kept_identity(kept, tmp_path / "run2" / "data")[0] == "no_bound_account_kept"


def test_the_owners_real_xiaoyan_data_is_never_a_kept_identity(harness, monkeypatch, tmp_path):
    installed = tmp_path / "XiaoyanAI"
    kept = _kept_folder(installed)
    monkeypatch.setattr(harness, "_the_owners_xiaoyan_data", lambda: [(installed / "kept" / "data").resolve()])
    assert harness.kept_identity_problem(kept) == "a_real_xiaoyan_data_folder"
    monkeypatch.setattr(harness, "_the_owners_xiaoyan_data", lambda: [installed.resolve()])
    assert harness.kept_identity_problem(kept) == "a_real_xiaoyan_data_folder"


# 2. a whole run on a kept identity: nobody asked, rechecked by the profile, filled, never created
def _keep_the_first_runs_binding(harness, monkeypatch, saved):
    real = harness.clean_up_test_binding

    def keep_then_clean(data_dir, why):
        secrets_path, key_path = keystore._default_fernet_paths()
        saved.update(store=json.loads(json.dumps(aa._store())), secret=secrets_path.read_bytes(),
                     key=key_path.read_bytes())
        return real(data_dir, why)

    monkeypatch.setattr(harness, "clean_up_test_binding", keep_then_clean)


def _load_the_kept_copy(harness, monkeypatch, saved):
    """Stands in for the file copy (the test's data folder is shared by the whole test run): the
    copied binding and secret are exactly what the owner's earlier answer left."""
    def copy(folder, data_dir):
        secrets_path, key_path = keystore._default_fernet_paths()
        for f, b in ((secrets_path, saved["secret"]), (key_path, saved["key"])):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b)
        keystore.reset_backend()
        return "", json.loads(json.dumps(saved["store"]))

    monkeypatch.setattr(harness, "copy_kept_identity", copy)


def _with_kept_identity(monkeypatch, folder):
    real = fill._approve

    def approve(tmp_path, *, account=ACCOUNT):
        f = real(tmp_path, account=account)
        data = json.loads(f.read_text(encoding="utf-8"))
        f.unlink()
        fill._sup().write_approval(f, dict(data, kept_identity=str(folder)))
        return f

    monkeypatch.setattr(fill, "_approve", approve)


def test_a_later_run_asks_nobody_rechecks_by_the_profile_and_fills(harness, monkeypatch, tmp_path):
    saved: dict = {}
    first = tmp_path / "first"
    first.mkdir()
    _keep_the_first_runs_binding(harness, monkeypatch, saved)
    code, rec, *_ = _run(harness, monkeypatch, first)                  # the owner answered, once
    assert code == 0 and rec["verdict"]["passed"] and saved["store"]
    assert aa.confirmed("facebook") == []                              # that run cleaned up after itself

    kept = _kept_folder(tmp_path)
    _load_the_kept_copy(harness, monkeypatch, saved)
    _with_kept_identity(monkeypatch, kept)
    second = tmp_path / "second"
    second.mkdir()
    code, rec, approval, desk, asked, state = _run(harness, monkeypatch, second,
                                                   answers=())        # nobody there to answer
    v = rec["verdict"]
    assert code == 0 and v["passed"] is True, v
    assert asked == [] and v["questions_asked_now"] == 0 and v["identity"] == "kept_from_the_owners_earlier_answer"
    assert rec["kept_identity"]["copied"] is True and rec["bind"]["kept_identity"] is True
    assert v["recheck"] == {"account_status": "ok", "account_basis": "profile_identifier", "verified_as": "person",
                            "profile_match": "same"}
    assert v["ai_account_ok_by_profile"] and v["name_read_back"] and v["category_read_back"] == ["軟體"]
    assert v["create_button_pressed"] is False and v["commit_tools_called"] == []
    assert approval["state"] == "used" and v["cleaned_up"] and aa.confirmed("facebook") == []


@pytest.mark.parametrize("bad, why", [
    (dict(bind={"answered_by": "claude_code_not_the_owner"}), "not_the_owners_own_answer"),
    (dict(started_at=time.time() - 40 * 86400), "older_than_30_days"),
])
def test_without_a_usable_kept_identity_the_run_does_not_start_and_asks_nobody(harness, monkeypatch, tmp_path,
                                                                               bad, why):
    kept = _kept_folder(tmp_path, **bad)
    _with_kept_identity(monkeypatch, kept)
    monkeypatch.setattr(harness, "copy_kept_identity", lambda *a: pytest.fail("nothing may be copied"))
    run = tmp_path / "run"
    run.mkdir()
    code, rec, approval, desk, asked, state = _run(harness, monkeypatch, run, answers=())
    assert code == 3 and rec["not_started"] == "kept_identity_not_usable:" + why
    assert asked == [] and state["acted"] == [] and approval["state"] == "unused"


def test_a_kept_identity_of_another_account_starts_nothing(harness, monkeypatch, tmp_path):
    saved: dict = {}
    first = tmp_path / "first"
    first.mkdir()
    _keep_the_first_runs_binding(harness, monkeypatch, saved)
    _run(harness, monkeypatch, first)
    _load_the_kept_copy(harness, monkeypatch, saved)
    _with_kept_identity(monkeypatch, _kept_folder(tmp_path))
    run = tmp_path / "run"
    run.mkdir()
    code, rec, approval, desk, asked, state = _run(harness, monkeypatch, run, answers=(), account="陳大文")
    assert code == 3 and rec["not_started"] == "kept_identity_is_not_the_approved_account"
    assert asked == [] and state["acted"] == []
    assert Path(paths.DATA_ROOT).is_dir()
