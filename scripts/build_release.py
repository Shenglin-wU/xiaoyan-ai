"""Build a CLEAN release ZIP of 小言 AI.

Allow-list based (safer than deny-list): only known-good program/UI/docs files go
in. Screenshots, caches, runtime, secrets, git, venv are all excluded. The result
is scanned for forbidden artifacts and the build FAILS if any slip through. A
compile + import smoke test runs against the dev tree. Produces:
    dist/newxiaoyan-clean.zip
    dist/SHA256SUMS.txt
    dist/release-report.json
    dist/release-report.md

Run:  python scripts/build_release.py
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
ZIP_PATH = DIST / "newxiaoyan-clean.zip"

# Only these top-level entries are shipped. Dev-only trees (tests / docs / reports) are
# NOT shipped — they are never imported at runtime. `scripts/` STAYS: the launchers call
# scripts/win_ca_bundle.py (OS trust store fix), so removing it would break TLS/LLM.
INCLUDE = [
    "app",
    "scripts",
    "requirements.txt",
    "requirements-runtime.txt",
    "requirements-voice.txt",
    "XiaoyanLauncher.pyw",
    "start-xiaoyan-orb.bat",
    "啟動小言.bat",
    "啟動小言對話球.bat",
    "重啟小言.bat",
    "停止小言.bat",
    "修復小言.bat",
    "安裝語音引擎.bat",
    "啟動小言背景服務.bat",
    "停止小言背景服務.bat",
    "啟用開機自動啟動.bat",
    "停用開機自動啟動.bat",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "tool_contract_manifest.json",
    "build_info.json",
]

# Patterns that must NEVER appear in a clean release (checked against arcnames).
# NOTE: the DATA `runtime/` dir is excluded by the anchored second-segment check in
# _is_forbidden — NOT by a bare "*/runtime/*" glob, which would wrongly drop the SOURCE
# package `app/runtime/` (supervisor / autostart / control) and ship a broken installer.
FORBIDDEN = [
    # The development rule books describe the whole design - every module, and why it
    # is built that way. Nothing reads them at runtime; shipping them handed the
    # design to everyone who installed the program.
    "*/CLAUDE.md", "*/AGENTS.md", "*/docs/*",
    "*/.git/*", ".git/*", "*/.claude/*", ".claude/*", "*/.venv/*", ".venv/*",
    "*.db", "*.sqlite*", "*.log",
    "*/browser_profile/*", "*/__pycache__/*", "*.pyc", "*.pyo",
    "*/.pytest_cache/*", "*secrets.enc", "*fernet.key", "*.key",
    "*orb_auth*", "*.pem", "*.pfx", "*token*.json", "*key*.json",   # desktop login token / certs
    "dist/*", "*/dist/*", "*.env", "*.zip",
    "*.png", "*.jpg", "*.jpeg", "*.gif",          # screenshots / dev images
    "*/img/*",
]

# Files/dirs filtered out while walking included dirs. "runtime" is NOT here — that would
# also skip the SOURCE `app/runtime/`; the DATA runtime dir is never in INCLUDE anyway.
SKIP_FILE_PATTERNS = ["*.pyc", "*.pyo", "*.log", "*.db", "*.sqlite*",
                      "*.png", "*.jpg", "*.jpeg", "*.gif"]
SKIP_DIR_NAMES = {"__pycache__", ".pytest_cache", ".git", ".venv", ".claude",
                  "dist", "img", "staging"}   # 'staging' = build_installer's temp extract (never ship)

REQUIRED_RELEASE_MEMBERS = [
    # Without this the installed copy cannot identify its build, and every field
    # sample it produces is orphaned instead of counting toward the release gate.
    "newxiaoyan/build_info.json",
    "newxiaoyan/app/main.py",
    "newxiaoyan/app/api/skills.py",
    "newxiaoyan/app/agent/skill_share.py",
    "newxiaoyan/app/agent/skills/teach_skill.py",
    "newxiaoyan/app/skills/store.py",
    "newxiaoyan/app/runtime/release_requirements.py",
    "newxiaoyan/requirements.txt",
    "newxiaoyan/requirements-runtime.txt",
    "newxiaoyan/requirements-voice.txt",
    "newxiaoyan/scripts/install_voice_engine.ps1",
    "newxiaoyan/app/bootstrap/launcher.py",
    "newxiaoyan/app/bootstrap/progress_window.py",
    "newxiaoyan/app/bootstrap/stop.py",
    "newxiaoyan/scripts/formal_release_gate.py",
    "newxiaoyan/scripts/record_field_acceptance.py",
    "newxiaoyan/scripts/field_acceptance_status.py",
    "newxiaoyan/scripts/field_acceptance_packet.py",
    "newxiaoyan/scripts/release_gap_summary.py",
    "newxiaoyan/scripts/release_dashboard.py",
    "newxiaoyan/scripts/local_operation_preflight.py",
    "newxiaoyan/scripts/local_operation_field_session.py",
    "newxiaoyan/scripts/local_operation_field_readiness.py",
    "newxiaoyan/scripts/skill_marketplace_preflight.py",
    "newxiaoyan/scripts/prepare_public_release.py",
    "newxiaoyan/scripts/skill_marketplace_live_smoke.py",
    "newxiaoyan/scripts/promote_standby_soak.py",
    "newxiaoyan/scripts/auto_promote_standby_soak.py",
    "newxiaoyan/scripts/field_quality_readiness.py",
    "newxiaoyan/scripts/field_quality_session.py",
    "newxiaoyan/scripts/run_product_quality_session.py",
    "newxiaoyan/scripts/quality_evidence_audit.py",
    "newxiaoyan/scripts/production_acceptance.py",
    "newxiaoyan/scripts/live_task_acceptance.py",
    "newxiaoyan/scripts/package_coldstart_smoke.py",
    "newxiaoyan/XiaoyanLauncher.pyw",
    "newxiaoyan/start-xiaoyan-orb.bat",
    "newxiaoyan/啟動小言.bat",
    "newxiaoyan/啟動小言對話球.bat",
    "newxiaoyan/停止小言.bat",
    "newxiaoyan/修復小言.bat",
    "newxiaoyan/安裝語音引擎.bat",
    "newxiaoyan/README.md",
    # The terms a person agrees to at install time, and the ones their copy carries.
    "newxiaoyan/LICENSE",
    "newxiaoyan/tool_contract_manifest.json",
]


def _iter_files() -> list[Path]:
    out: list[Path] = []
    for entry in INCLUDE:
        p = ROOT / entry
        if not p.exists():
            continue
        if p.is_file():
            out.append(p)
            continue
        for f in p.rglob("*"):
            if f.is_dir():
                continue
            if any(part in SKIP_DIR_NAMES for part in f.relative_to(ROOT).parts):
                continue
            if any(fnmatch.fnmatch(f.name, pat) for pat in SKIP_FILE_PATTERNS):
                continue
            out.append(f)
    return out


def _is_forbidden(arcname: str) -> bool:
    a = arcname.replace("\\", "/")
    if any(fnmatch.fnmatch(a, pat) for pat in FORBIDDEN):
        return True
    # The DATA runtime dir (top-level `<pkg>/runtime/…`) is forbidden, but the SOURCE
    # `<pkg>/app/runtime/…` is REQUIRED. Anchor on the second path segment so we drop the
    # data dir without dropping the package.
    parts = a.split("/")
    if len(parts) >= 2 and parts[1] == "runtime":
        return True
    return False


def _smoke() -> dict:
    py = sys.executable
    compile_rc = subprocess.run(
        [py, "-m", "compileall", "-q", "-x", r"[\\/](staging|__pycache__)[\\/]",
         str(ROOT / "app"), str(ROOT / "scripts")],
        cwd=str(ROOT), capture_output=True,
    ).returncode
    import_rc = subprocess.run([py, "-c", "import app.main"],
                               cwd=str(ROOT), capture_output=True).returncode
    # Also import from the ACTUAL extracted zip — catches a package that is missing a
    # source dir (e.g. the app/runtime drop bug) which a dev-tree import would never see.
    packaged = _smoke_packaged()
    return {"compile_ok": compile_rc == 0, "import_ok": import_rc == 0,
            "packaged_import_ok": packaged["ok"], "packaged_error": packaged["error"]}


def _smoke_packaged() -> dict:
    import os
    import tempfile

    if not ZIP_PATH.exists():
        return {"ok": False, "error": "zip_missing"}
    try:
        with tempfile.TemporaryDirectory() as td:
            with zipfile.ZipFile(ZIP_PATH) as z:
                z.extractall(td)
            appdir = Path(td) / "newxiaoyan"
            env = {**os.environ, "XIAOYAN_DATA_ROOT": str(Path(td) / "rt")}
            r = subprocess.run([sys.executable, "-c", "import app.main"], cwd=str(appdir),
                               capture_output=True, text=True, env=env)
            return {"ok": r.returncode == 0, "error": (r.stderr or "")[-400:] if r.returncode else ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _app_version() -> str:
    sys.path.insert(0, str(ROOT))
    try:
        from app import __version__

        return __version__
    except Exception:  # noqa: BLE001
        return "unknown"


def _clean_state_report() -> dict:
    try:
        import verify_release

        rep = verify_release.verify(ZIP_PATH)
        return {
            "ok": bool(rep.get("ok")),
            "clean_state_checks": rep.get("clean_state_checks", {}),
            "classified_hits": rep.get("classified_hits", {}),
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def build() -> dict:
    DIST.mkdir(parents=True, exist_ok=True)
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()

    # Stamp the build identity BEFORE collecting files so the package carries it.
    # An installed copy has no .git, so without this it cannot say which build it
    # is — and quality_session then refuses to open an evidence window, silently
    # orphaning every field sample a real person produces.
    _stamp_build_identity()

    files = _iter_files()
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            arc = "newxiaoyan/" + str(f.relative_to(ROOT)).replace("\\", "/")
            if _is_forbidden(arc):
                continue
            z.write(f, arc)

    with zipfile.ZipFile(ZIP_PATH) as z:
        names = z.namelist()
    forbidden_hits = [n for n in names if _is_forbidden(n)]
    missing_required = [r for r in REQUIRED_RELEASE_MEMBERS if r not in names]

    sha = hashlib.sha256(ZIP_PATH.read_bytes()).hexdigest()
    clean_state = _clean_state_report()
    (DIST / "SHA256SUMS.txt").write_text(f"{sha}  {ZIP_PATH.name}\n", encoding="utf-8")

    report = {
        "app_version": _app_version(),
        "zip": str(ZIP_PATH),
        "sha256": sha,
        "commit": _git_commit(),
        "file_count": len(names),
        "size_bytes": ZIP_PATH.stat().st_size,
        "forbidden_count": len(forbidden_hits),
        "forbidden_hits": forbidden_hits,
        "clean_state_ok": clean_state.get("ok", False),
        "clean_state_checks": clean_state.get("clean_state_checks", {}),
        "classified_hits": clean_state.get("classified_hits", {}),
        "excluded_categories": ["__pycache__", ".pytest_cache", ".git", ".venv",
                                "runtime", "browser_profile", "artifacts(runtime)",
                                "db", "logs", "secrets", "dist", "screenshots", "output"],
        "missing_required": missing_required,
        "required_present": len(missing_required) == 0,
        "smoke": _smoke(),
        "launcher_files": ["XiaoyanLauncher.pyw", "start-xiaoyan-orb.bat", "啟動小言.bat", "啟動小言對話球.bat", "停止小言.bat", "修復小言.bat"],
        "top_level_included": sorted({n.split("/")[1] for n in names if "/" in n}),
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    (DIST / "release-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # Spec-named clean-delivery artifacts (開發指令 §九).
    (DIST / "newxiaoyan-clean-manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (DIST / "newxiaoyan-clean.sha256").write_text(f"{sha}  {ZIP_PATH.name}\n", encoding="utf-8")
    _write_md(report)
    return report


def _git_commit() -> str:
    import subprocess
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=8).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _stamp_build_identity() -> dict:
    """Write build_info.json so the packaged copy knows which build it is."""
    sys.path.insert(0, str(ROOT))
    from app.runtime import build_identity

    commit = _git_commit()
    if not commit:
        return {}
    # RELEASE_VERSION, not __version__: quality_session keys the evidence window on
    # the public release version, so the stamp has to name the same thing.
    from app import RELEASE_VERSION

    return build_identity.write(version=RELEASE_VERSION, git_commit=commit)


def _write_md(r: dict) -> None:
    md = f"""# 小言 AI — Release Report

- app_version: `{r['app_version']}`
- zip: `{r['zip']}`
- sha256: `{r['sha256']}`
- file_count: {r['file_count']}
- size_bytes: {r['size_bytes']}
- forbidden_count: **{r['forbidden_count']}**
- clean_state_ok: {r.get('clean_state_ok')}
- required_present: {r['required_present']} (missing: {r['missing_required'] or 'none'})
- compile_ok: {r['smoke']['compile_ok']}
- import_ok: {r['smoke']['import_ok']}
- launcher_files: {', '.join(r['launcher_files'])}
- top_level_included: {', '.join(r['top_level_included'])}
- built_at: {r['built_at']}

Cold-install / second-launch / stop / UI results are recorded by the cold-start
verification run (see docs and the session report).
"""
    (DIST / "release-report.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    rep = build()
    print(json.dumps({k: v for k, v in rep.items() if k != "forbidden_hits"},
                     ensure_ascii=False, indent=2))
    if rep["forbidden_count"] != 0 or not rep["required_present"] or not rep.get("clean_state_ok"):
        print("RELEASE FAILED", file=sys.stderr)
        sys.exit(1)
    if not (rep["smoke"]["compile_ok"] and rep["smoke"]["import_ok"]
            and rep["smoke"].get("packaged_import_ok")):
        print("RELEASE FAILED: smoke test", file=sys.stderr)
        print(rep["smoke"].get("packaged_error", ""), file=sys.stderr)
        sys.exit(1)
    print("RELEASE OK")
