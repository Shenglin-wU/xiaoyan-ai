"""Safety white-wall unit tests — the explicit risk classifier + forbidden paths."""

from app import paths
from app.agent import safety


def test_classify_risk_basic_tiers():
    assert safety.classify_risk("read")["risk"] == "low"
    assert safety.classify_risk("read")["confirmation_required"] is False
    assert safety.classify_risk("recycle")["risk"] == "high"
    assert safety.classify_risk("recycle")["reversible"] is True
    assert safety.classify_risk("clipboard_clear")["risk"] == "medium"


def test_permanent_delete_is_always_blocked():
    v = safety.classify_risk("permanent_delete", target="C:/Users/me/x.txt")
    assert v["risk"] == "blocked"
    assert v["reversible"] is False


def test_overwrite_requires_confirmation():
    v = safety.classify_risk("write", target="C:/Users/me/x.txt", reversibility=False)
    assert v["risk"] == "medium" and v["confirmation_required"]


def test_bulk_operation_confirms():
    v = safety.classify_risk("move", count=25)
    assert v["risk"] in ("medium", "high") and v["confirmation_required"]


def test_forbidden_paths_white_wall():
    assert safety.is_forbidden_path(str(paths.PROJECT_ROOT / "app" / "main.py"))
    assert safety.is_forbidden_path(str(paths.SECRETS_ROOT / "key"))
    assert safety.is_forbidden_path("C:/Windows/System32/cmd.exe")
    assert safety.is_forbidden_path("C:/Users/me/.ssh/id_rsa")
    assert safety.is_forbidden_path("C:/Users/me/project/.env")
    assert safety.is_forbidden_path("C:/data/app.db")
    # a normal user file is NOT forbidden
    assert not safety.is_forbidden_path("C:/Users/me/Documents/report.txt")


def test_evaluate_blocks_write_to_protected_path():
    v = safety.evaluate("file_write", {"path": str(paths.PROJECT_ROOT / "app" / "x.py")})
    assert not v["allow"] and v["reason"] == "protected_path_forbidden"


def test_evaluate_blocks_outside_workspace():
    v = safety.evaluate("file_write", {"path": "C:/Users/me/elsewhere/x.txt"},
                        allowed_roots=["C:/Users/me/ws"])
    assert not v["allow"] and v["reason"] == "outside_workspace"


def test_evaluate_low_risk_read_runs():
    v = safety.evaluate("file_read", {"path": "C:/Users/me/ws/x.txt"},
                        allowed_roots=["C:/Users/me/ws"])
    assert v["allow"] and not v["requires_confirmation"]


def test_evaluate_recycle_requires_confirmation():
    v = safety.evaluate("file_move_to_recycle_bin", {"path": "C:/Users/me/ws/x.txt"},
                        allowed_roots=["C:/Users/me/ws"])
    assert v["allow"] and v["requires_confirmation"] and v["risk"] == "high"


def test_evaluate_clipboard_clear_confirms():
    v = safety.evaluate("clipboard_clear", {})
    assert v["allow"] and v["requires_confirmation"] and v["risk"] == "medium"


def test_browser_tools_unaffected_low_risk():
    v = safety.evaluate("browser_navigate", {"url": "https://example.com"})
    assert v["allow"] and not v["requires_confirmation"]


def test_close_page_shortcuts_are_blocked():
    for tool in ("browser_press_key", "desktop_press_key"):
        v = safety.evaluate(tool, {"key": "Ctrl+W"})
        assert v["allow"] is False
        assert v["reason"] == "close_page_shortcut_forbidden"
        v = safety.evaluate(tool, {"key": "Alt+F4"})
        assert v["allow"] is False


def test_a_protected_path_is_protected_however_the_call_spells_it():
    """The deny list applied to file tools but not to the same operation as code.

    `file_move_to_recycle_bin(path=<app source>)` was blocked, while
    `run_python(code='shutil.rmtree(r"<app source>")')` was merely confirmed — so
    wrapping a deletion in code walked straight through the white-wall.
    """
    app_source = str(paths.PROJECT_ROOT / "app")
    direct = safety.evaluate("file_move_to_recycle_bin", {"path": app_source},
                             declared_risk="high")
    as_code = safety.evaluate(
        "run_python", {"code": f'import shutil\nshutil.rmtree(r"{app_source}")'},
        declared_risk="high")

    assert direct["allow"] is False
    assert as_code["allow"] is False
    assert as_code["reason"] == "protected_path_forbidden_in_code"



def test_a_system_directory_in_code_is_refused():
    code = r'import os' + "\n" + r'os.remove(r"C:\Windows\System32\drivers\etc\hosts")'
    verdict = safety.evaluate("run_python", {"code": code}, declared_risk="high")

    assert verdict["allow"] is False
    assert verdict["reason"] == "system_path_forbidden_in_code"


def test_ordinary_scripts_are_not_blocked_by_the_code_scan():
    """Over-blocking would make run_python useless; these still just confirm."""
    for code in (r'import os' + "\n" + r'print(r"C:\Users\example\Downloads")',
                 'open("result.csv", "w").write("a,b")',
                 "print(sum(range(10)))"):
        verdict = safety.evaluate("run_python", {"code": code}, declared_risk="high")
        assert verdict["allow"] is True, code


def test_path_extraction_reports_only_absolute_literals():
    literal = r"C:\Users\me\a.txt"
    found = safety.paths_in_code('shutil.copy(r"%s", "relative.txt")' % literal)
    assert found == [literal]


def test_common_spellings_of_a_system_path_are_all_refused():
    """The first version only caught one form; these are how code actually writes it.

    Escaped separators are the most common spelling of a Windows path in Python,
    and the earlier scan neither normalised them nor survived a space in the path.
    """
    bs = chr(92)
    app_source = str(paths.PROJECT_ROOT / "app")
    variants = [
        'shutil.rmtree("C:' + bs * 2 + "Windows" + bs * 2 + 'System32")',
        'shutil.rmtree("C:/Windows/System32")',
        'shutil.rmtree(r"C:' + bs + "Program Files" + bs + 'x")',
        'shutil.rmtree("/etc/ssh")',
        'shutil.rmtree(r"%s")' % app_source,
        'shutil.rmtree("%s")' % app_source.replace(bs, bs * 2),
    ]
    for code in variants:
        verdict = safety.evaluate("run_python", {"code": code}, declared_risk="high")
        assert verdict["allow"] is False, code


def test_a_unc_path_survives_normalisation():
    """Collapsing escaped separators must not eat the two that START a UNC path."""
    bs = chr(92)
    unc = bs * 2 + "server" + bs + "share"
    assert safety.paths_in_code('shutil.rmtree(r"%s")' % unc) == [unc]
