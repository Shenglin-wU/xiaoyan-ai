"""What a NEW user gets: a fresh environment from the bundled Python, the newest
packages the requirement files allow, Playwright's Chromium - and the test suites.

The dev .venv and an installed copy both keep the package versions they were built
with, so they never see what pip resolves today. Doing this by hand found
sqlmodel 0.0.48 (resolved for any fresh install) refusing a naive datetime: the
recall tool's 「最近幾天聊了什麼」 crashed there and nowhere else. Run it before a
release; it changes nothing in the project.

    .venv\\Scripts\\python scripts\\fresh_env_check.py            # unit + safe integration
    .venv\\Scripts\\python scripts\\fresh_env_check.py --unit-only
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Live browser / desktop / screen work is left out, as in the usual safe run.
_UNSAFE = re.compile(r"browser|desktop|screen|vision|click|window|media_tools|youtube|uia|orb|chrome|"
                     r"fb_task|save_like|notepad", re.I)


def _base_python() -> Path:
    bundled = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "XiaoyanAI" / "python311" / "python.exe"
    return bundled if bundled.is_file() else Path(sys.executable)


def _run(cmd: list, **kw) -> int:
    print("$", " ".join(str(c) for c in cmd[:6]), "…" if len(cmd) > 6 else "", flush=True)
    return subprocess.run(cmd, cwd=str(ROOT), **kw).returncode


def main() -> int:
    unit_only = "--unit-only" in sys.argv
    work = Path(tempfile.mkdtemp(prefix="xiaoyan_fresh_env_"))
    venv = work / "venv"
    py = venv / "Scripts" / "python.exe"
    try:
        if _run([str(_base_python()), "-X", "utf8", "-m", "venv", str(venv)]):
            return 2
        # -X utf8, as the launcher runs pip: a requirement file is read as UTF-8.
        if _run([str(py), "-X", "utf8", "-m", "pip", "install", "--disable-pip-version-check", "--quiet",
                 "--use-feature=truststore", "-r", "requirements-runtime.txt", "-r", "requirements-voice.txt",
                 "pytest"]):
            return 3
        _run([str(py), "-X", "utf8", "-m", "playwright", "install", "chromium"])
        listed = subprocess.run([str(py), "-m", "pip", "list", "--disable-pip-version-check"],
                                capture_output=True, text=True).stdout
        keep = ("sqlmodel", "sqlalchemy", "fastapi", "starlette", "av", "numpy", "playwright", "cryptography")
        print("resolved:", "; ".join(ln for ln in listed.splitlines() if ln.split(" ")[0].lower() in keep))
        # The release-readiness gate compares the built installer with the source tree;
        # it says nothing about the packages and is the release step's own check.
        failed = _run([str(py), "-m", "pytest", "tests/unit", "-q", "-p", "no:warnings",
                       "--deselect", "tests/unit/test_release_readiness.py::test_release_readiness_source_gate_passes"])
        if not unit_only:
            skip = [f"--ignore=tests/integration/{n}" for n in os.listdir(ROOT / "tests" / "integration")
                    if _UNSAFE.search(n)]
            failed |= _run([str(py), "-m", "pytest", "tests/integration", "-q", "-p", "no:warnings", *skip])
        print("FRESH ENV:", "FAIL" if failed else "PASS")
        return 1 if failed else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
