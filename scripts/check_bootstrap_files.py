"""Bootstrap-file self-check (啟動修復本輪 §三).

Guards the launcher bootstrap against the failures that stopped 小言 from starting:
  1. requirements.txt is UTF-8 readable.
  2. requirements.txt is ASCII-only (pip may read it under cp950).
  3. no .bat has a BARE Chinese command line (Chinese must live in echo/REM/quotes).
  4. every .bat uses Windows CRLF line endings (cmd.exe misparses mixed/LF files).
  5. every .bat sets PYTHONUTF8=1.
  6. every pip-install line uses -X utf8.
  7. no .bat contains a forbidden token: trusted-host / verify=False /
     dangerously-skip-permissions.

Exit code != 0 on any problem.  Run: python scripts\\check_bootstrap_files.py
"""

from __future__ import annotations

import glob
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
problems: list[str] = []


def _say(text: str) -> None:
    enc = sys.stdout.encoding or "utf-8"
    print(text.encode(enc, errors="replace").decode(enc, errors="replace"))


def fail(m: str) -> None:
    problems.append(m); _say(f"  [FAIL] {m}")


def ok(m: str) -> None:
    _say(f"  [ok]   {m}")


def _read_bat(p: Path) -> str:
    # utf-8-sig strips the BOM that makes cmd.exe parse Chinese echo text correctly.
    return p.read_text(encoding="utf-8-sig", errors="replace")


def _check_req_file(req: Path) -> None:
    raw = req.read_bytes()
    try:
        txt = raw.decode("utf-8")
    except Exception as e:  # noqa: BLE001
        fail(f"{req.name} not UTF-8 readable: {e}"); return
    ok(f"{req.name} is UTF-8 readable")
    bad = [(i, ln) for i, ln in enumerate(txt.splitlines(), 1)
           if any(ord(c) > 127 for c in ln)]
    if bad:
        for i, ln in bad:
            fail(f"{req.name} line {i} has non-ASCII: {ln!r}")
    else:
        ok(f"{req.name} is ASCII-only")


def check_requirements() -> None:
    _check_req_file(ROOT / "requirements.txt")
    # The voice list carried Chinese comments; pip without -X utf8 under cp950 refused it.
    if (ROOT / "requirements-voice.txt").exists():
        _check_req_file(ROOT / "requirements-voice.txt")
    runtime = ROOT / "requirements-runtime.txt"
    if runtime.exists():
        _check_req_file(runtime)
        txt = runtime.read_text(encoding="utf-8")
        for banned in ("pytest", "rembg", "onnxruntime"):
            if banned in txt:
                fail(f"requirements-runtime.txt must not include heavy/test dependency {banned!r}")


def _chinese_line_ok(line: str) -> bool:
    s = line.strip()
    low = s.lower()
    if low.startswith(("rem", "::", "@", "echo", "title")):
        return True
    if " echo " in (" " + low + " "):          # echo appears as a token (e.g. inside if)
        return True
    stripped = re.sub(r'"[^"]*"', "", line)     # drop double-quoted substrings (paths/args)
    return not any(ord(c) > 127 for c in stripped)


def check_bats() -> None:
    bats = sorted(glob.glob(str(ROOT / "*.bat")))
    if not bats:
        fail("no .bat launchers found"); return
    forbidden = ("trusted-host", "verify=False", "dangerously-skip-permissions")
    for b in bats:
        p = Path(b)
        raw = p.read_bytes()
        txt = _read_bat(p)
        name = p.name
        # 3) bare Chinese command lines
        bare = [(i, ln) for i, ln in enumerate(txt.splitlines(), 1)
                if any(ord(c) > 127 for c in ln) and not _chinese_line_ok(ln)]
        if bare:
            for i, ln in bare[:3]:
                fail(f"{name} line {i}: bare non-ASCII command line: {ln.strip()!r}")
        # 4) cmd.exe requires CRLF here; mixed or bare-LF files can turn the
        # remainder of a Chinese REM line into an executable command.
        decoded = raw.decode("utf-8-sig", errors="replace")
        if re.search(r"(?<!\r)\n", decoded):
            fail(f"{name}: contains bare LF line endings; normalize to CRLF")
        # 5) PYTHONUTF8
        if "PYTHONUTF8=1" not in txt:
            fail(f"{name}: missing PYTHONUTF8=1")
        # 6) pip install must use -X utf8
        for i, ln in enumerate(txt.splitlines(), 1):
            if "pip install" in ln and "-X utf8" not in ln:
                fail(f"{name} line {i}: pip install without -X utf8")
        # 7) forbidden tokens
        for tok in forbidden:
            if tok in txt:
                fail(f"{name}: forbidden token {tok!r}")
    if not problems:
        ok(f"all {len(bats)} .bat files clean (CRLF, header, echo-only Chinese, -X utf8, no forbidden)")


def main() -> int:
    _say("== bootstrap-file check ==")
    check_requirements()
    check_bats()
    _say(f"\nproblems = {len(problems)}")
    _say("RESULT: " + ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
