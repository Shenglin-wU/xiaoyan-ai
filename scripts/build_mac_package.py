"""Build a SLIM, clean Mac source package: dist/XiaoyanAI-mac.zip.

Only what an end user needs to RUN 小言 on macOS — app code + requirements + the
mac launchers + the tool-contract manifest. No tests / scripts / docs / reports /
CLAUDE.md (dev-only). Reuses build_release's forbidden-artifact scan so the package
is guaranteed clean (no keys / accounts / tokens / db / runtime), and runs an
import smoke test against the SLIMMED tree so we never ship something that can't boot.

Top-level folder in the zip is `XiaoyanAI/` so the mac launchers (which `cd` to
their parent) resolve `XiaoyanAI/app`, `XiaoyanAI/requirements.txt`.

Run:  .venv\\Scripts\\python scripts\\build_mac_package.py
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
ZIP_PATH = DIST / "XiaoyanAI-mac.zip"
TOP = "XiaoyanAI"

sys.path.insert(0, str(ROOT / "scripts"))
import build_release as BR  # reuse SKIP/FORBIDDEN + _is_forbidden

# Only these ship in the Mac package (runtime essentials only).
MAC_INCLUDE = ["app", "requirements.txt", "mac", "README.md", "tool_contract_manifest.json"]


def _iter_files() -> list[Path]:
    out: list[Path] = []
    for entry in MAC_INCLUDE:
        p = ROOT / entry
        if not p.exists():
            continue
        if p.is_file():
            out.append(p)
            continue
        for f in p.rglob("*"):
            if f.is_dir():
                continue
            if any(part in BR.SKIP_DIR_NAMES for part in f.relative_to(ROOT).parts):
                continue
            if any(fnmatch.fnmatch(f.name, pat) for pat in BR.SKIP_FILE_PATTERNS):
                continue
            out.append(f)
    return out


def _smoke_slim(names: list[str]) -> dict:
    """Extract the slim tree and confirm `import app.main` still works without
    tests/scripts/docs — otherwise the package is broken."""
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(ZIP_PATH) as z:
            z.extractall(td)
        appdir = Path(td) / TOP
        env = {"XIAOYAN_DATA_ROOT": str(Path(td) / "rt")}
        import os

        full_env = {**os.environ, **env}
        rc = subprocess.run([sys.executable, "-c", "import app.main"],
                            cwd=str(appdir), capture_output=True, text=True, env=full_env)
        return {"import_ok": rc.returncode == 0, "stderr": (rc.stderr or "")[-400:]}


def build() -> dict:
    DIST.mkdir(parents=True, exist_ok=True)
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()

    files = _iter_files()
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            arc = f"{TOP}/" + str(f.relative_to(ROOT)).replace("\\", "/")
            if BR._is_forbidden(arc):  # noqa: SLF001 — full arcname; _is_forbidden anchors on segment 2
                continue
            z.write(f, arc)

    with zipfile.ZipFile(ZIP_PATH) as z:
        names = z.namelist()
    # cleanliness scan (same forbidden rules as the Windows clean release)
    forbidden = [n for n in names if BR._is_forbidden(n)]  # noqa: SLF001
    required = [f"{TOP}/app/main.py", f"{TOP}/requirements.txt",
                f"{TOP}/tool_contract_manifest.json", f"{TOP}/mac/啟動小言.command"]
    missing = [r for r in required if r not in names]
    excluded = [d for d in ("tests", "scripts", "docs", "reports") if not any(
        n.startswith(f"{TOP}/{d}/") for n in names)]
    sha = hashlib.sha256(ZIP_PATH.read_bytes()).hexdigest()
    smoke = _smoke_slim(names)
    return {"zip": str(ZIP_PATH), "sha256": sha, "file_count": len(names),
            "size_mb": round(ZIP_PATH.stat().st_size / 1_048_576, 2),
            "forbidden_count": len(forbidden), "forbidden_hits": forbidden,
            "missing_required": missing, "excluded_dev_dirs": excluded,
            "smoke": smoke}


if __name__ == "__main__":
    rep = build()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    ok = (rep["forbidden_count"] == 0 and not rep["missing_required"]
          and rep["smoke"]["import_ok"])
    print("MAC PACKAGE OK" if ok else "MAC PACKAGE FAILED", file=sys.stderr if not ok else sys.stdout)
    sys.exit(0 if ok else 1)
