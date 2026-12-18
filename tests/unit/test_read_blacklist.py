"""Read-scope = system/sensitive BLACKLIST (block dangerous, allow the rest).

The user can read the Desktop, Documents, other user folders and D:/E: …, but never
Windows/Program Files/ProgramData/AppData, recycle/restore/boot, 小言's own
secrets+db+browser-profile, or credential files. This only governs READS; write /
move / delete / recycle stay bound to the workspace allow-list (asserted here too).
"""

from __future__ import annotations

from pathlib import Path

from app import paths
from app.agent import safety


# ── blocked: system / sensitive ─────────────────────────────────────────────
def test_blocks_windows_and_program_dirs():
    for p in (r"C:\Windows\System32\config\SAM",
              r"C:\Program Files\Foo\bar.txt",
              r"C:\Program Files (x86)\Foo\bar.txt",
              r"C:\ProgramData\app\data.csv",
              r"C:\\", "C:"):
        assert safety.is_read_blocked(p), p


def test_blocks_appdata_anywhere():
    assert safety.is_read_blocked(r"C:\Users\example\AppData\Roaming\app\token.json")
    assert safety.is_read_blocked(r"D:\backup\Users\me\AppData\Local\secret.txt")


def test_blocks_recycle_restore_segments():
    assert safety.is_read_blocked(r"C:\$Recycle.Bin\S-1-5-21\x.txt")
    assert safety.is_read_blocked(r"D:\System Volume Information\x.txt")
    assert safety.is_read_blocked(r"C:\Windows.old\Users\me\x.txt")


def test_blocks_xiaoyan_own_secrets_db_and_profile():
    assert safety.is_read_blocked(str(paths.SECRETS_ROOT / "fernet.key"))
    assert safety.is_read_blocked(str(paths.DATABASE_PATH))
    assert safety.is_read_blocked(str(paths.BROWSER_PROFILE_PATH / "Cookies"))


def test_blocks_credential_files_and_folders(tmp_path):
    for name in ("secret.env", "id_rsa.key", "cert.pem", "store.pfx", "data.db", "x.sqlite"):
        assert safety.is_read_blocked(str(tmp_path / name)), name
    assert safety.is_read_blocked(str(tmp_path / ".ssh" / "id_rsa"))
    assert safety.is_read_blocked(str(tmp_path / ".aws" / "credentials"))


# ── allowed: ordinary user locations + other drives ─────────────────────────
def test_allows_desktop_documents_downloads_and_other_drives():
    # NOTE: a real Desktop path, NOT pytest's tmp_path — on this machine tmp_path is
    # under …\AppData\Local\Temp, which is (correctly) blacklisted.
    for p in (r"C:\Users\example\Desktop\報表.xlsx",
              r"C:\Users\example\Documents\合約.pdf",
              r"C:\Users\example\Downloads\名單.csv",
              r"C:\Users\example\專案\notes.txt",
              r"D:\work\客戶\物件.xlsx",
              r"E:\備份\2026\帳本.csv"):
        assert not safety.is_read_blocked(p), p


# ── evaluate(): read uses the blacklist, NOT allowed_roots ───────────────────
def test_evaluate_read_ignores_allowed_roots_uses_blacklist():
    # outside the (write) workspace but ordinary -> a READ is allowed now
    v = safety.evaluate("file_read_document", {"path": r"C:\Users\example\Desktop\a.xlsx"},
                        allowed_roots=[r"C:\Users\example\Desktop\newxiaoyan"])
    assert v["allow"] and not v["requires_confirmation"]
    # a blacklisted read is refused regardless of allowed_roots
    v = safety.evaluate("file_read", {"path": r"C:\Users\example\AppData\Roaming\x.txt"},
                        allowed_roots=[r"C:\Users\example"])
    assert not v["allow"] and v["reason"] == "read_path_blocked"


# ── write/move/delete are UNCHANGED (still workspace/white-wall bound) ───────
def test_write_outside_workspace_is_asked_first():
    # Asked, once, naming the folder - never run silently (2026-11-02: it was refused, and
    # no settings page was left to authorize the folder).
    home = str(Path.home())                         # this machine's own home folder
    v = safety.evaluate("file_write", {"path": home + r"\Desktop\a.txt"},
                        allowed_roots=[home + r"\Desktop\xiaoyan-ai"])
    if v.get("authorize_folders") is None:          # the Desktop is already a workspace here
        assert v["allow"]
        return
    assert v["requires_confirmation"] and v["authorize_folders"]


def test_write_to_protected_path_still_blocked():
    v = safety.evaluate("file_write", {"path": str(paths.PROJECT_ROOT / "app" / "x.py")})
    assert not v["allow"] and v["reason"] == "protected_path_forbidden"


def test_permanent_delete_still_forbidden():
    v = safety.evaluate("permanent_delete", {"path": r"D:\x.txt"})
    assert not v["allow"]
