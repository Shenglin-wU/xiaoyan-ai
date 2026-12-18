"""Workspace permission policy unit tests (read_only / organize / output)."""

from app.db import database
from app.files import workspace_policy


def _add(tmp_path, name, level):
    d = tmp_path / name
    d.mkdir(parents=True, exist_ok=True)
    database.init_db()
    database.add_workspace(name, str(d), level)
    return str(d)


def test_unregistered_path_has_no_level(tmp_path):
    # Not in any workspace -> no write level (write/move stay workspace-gated)...
    assert workspace_policy.level_for(str(tmp_path / "nope")) is None
    assert not workspace_policy.can_write(str(tmp_path / "nope"))
    # ...but READ is now blacklist-bound: an ordinary path is readable without a
    # workspace. (A real Desktop path, not tmp_path — tmp_path is under AppData here.)
    assert workspace_policy.can_read(r"C:\Users\example\Desktop\nope.txt")


def test_read_only_can_read_not_write(tmp_path):
    # read_only workspace grants NO write level (can_read is now blacklist-bound and
    # tested separately; tmp_path is under AppData so it is not used for read here).
    ro = _add(tmp_path, "ro", "read_only")
    f = ro + "/a.txt"
    assert not workspace_policy.can_write(f)
    assert not workspace_policy.can_organize(f)
    assert not workspace_policy.can_recycle(f)


def test_organize_allows_move_not_via_readonly(tmp_path):
    org = _add(tmp_path, "org", "organize")
    f = org + "/a.txt"
    assert workspace_policy.can_write(f)
    assert workspace_policy.can_organize(f)
    assert workspace_policy.can_recycle(f)


def test_output_is_writable(tmp_path):
    out = _add(tmp_path, "out", "output")
    f = out + "/a.txt"
    assert workspace_policy.can_write(f)
    assert workspace_policy.can_organize(f)


def test_deny_reason_is_machine_readable(tmp_path):
    ro = _add(tmp_path, "ro2", "read_only")
    assert workspace_policy.deny_reason(ro + "/a.txt", "write") == "workspace_is_read_only_cannot_write"
    # read denials now come from the system/sensitive blacklist, not the workspace
    assert workspace_policy.deny_reason(str(tmp_path / "x"), "read") == "read_path_blocked"


def test_can_read_blocks_system_and_sensitive_allows_ordinary():
    # ordinary user locations are readable without registering a workspace
    assert workspace_policy.can_read(r"C:\Users\example\Desktop\report.xlsx")
    assert workspace_policy.can_read(r"D:\work\物件.xlsx")
    # system / sensitive locations are blocked
    for blocked in (r"C:\Windows\System32\drivers\etc\hosts",
                    r"C:\Program Files\app\x.txt",
                    r"C:\Users\someone\AppData\Roaming\app\token.txt",
                    r"C:\Users\example\Desktop\secret.env",
                    r"C:\Users\example\Desktop\id_rsa.key"):
        assert not workspace_policy.can_read(blocked), blocked
