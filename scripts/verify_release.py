"""Verify a release ZIP contains no forbidden artifacts.

Run:  python scripts/verify_release.py [path-to-zip]
Exit code 0 == clean (forbidden_count==0), 1 == dirty.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import sys
import zipfile
from pathlib import Path

try:
    from scripts.build_release import REQUIRED_RELEASE_MEMBERS
except ModuleNotFoundError:  # Executed directly from the packaged scripts directory.
    from build_release import REQUIRED_RELEASE_MEMBERS

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ZIP = ROOT / "dist" / "newxiaoyan-clean.zip"

# The DATA `runtime/` dir is forbidden via the anchored second-segment check below — NOT a
# bare "*/runtime/*" glob, which would also flag the REQUIRED source `app/runtime/`.
FORBIDDEN = [
    "*/.git/*", ".git/*", "*/.claude/*", ".claude/*", "*/.venv/*", ".venv/*",
    "*.db", "*.sqlite*", "*.log",
    "*/browser_profile/*", "*/__pycache__/*", "*.pyc", "*.pyo",
    "*/.pytest_cache/*", "*secrets.enc", "*fernet.key", "*.key",
    "*orb_auth*", "*.pem", "*.pfx", "*token*.json", "*key*.json",   # desktop login token / certs
    "*.env", "*.zip", "*.png", "*.jpg", "*.jpeg", "*.gif", "*/img/*",
]


def _parts(name: str) -> list[str]:
    return name.replace("\\", "/").split("/")


def _matches(name: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(name.replace("\\", "/"), pat) for pat in patterns)


def _is_forbidden(name: str) -> bool:
    a = name.replace("\\", "/")
    if _matches(a, FORBIDDEN):
        return True
    # Top-level `<pkg>/runtime/…` (DATA) is forbidden; `<pkg>/app/runtime/…` (SOURCE) is kept.
    parts = _parts(a)
    return len(parts) >= 2 and parts[1] == "runtime"


def _classified_hits(names: list[str]) -> dict[str, list[str]]:
    """Human-readable clean-install categories.

    These are intentionally release-package checks, not source-tree checks. A clean
    installer may include `app/runtime` source code, but it must never include the
    install-local state that lives under top-level `runtime/`.
    """
    categories: dict[str, list[str]] = {
        "runtime_data": [],
        "databases": [],
        "routines_schedules": [],
        "settings_state": [],
        "secrets_keys": [],
        "auth_tokens": [],
        "logs_cache": [],
        "media_artifacts": [],
    }
    for name in names:
        a = name.replace("\\", "/")
        parts = _parts(a)
        in_runtime_data = len(parts) >= 2 and parts[1] == "runtime"
        if in_runtime_data:
            categories["runtime_data"].append(name)
        if _matches(a, ["*.db", "*.sqlite*"]) or (
            in_runtime_data and len(parts) >= 3 and parts[2] == "db"
        ):
            categories["databases"].append(name)
        if _matches(a, [
            "*/routines.json",
            "*/routine*.json",
            "*/schedule*.json",
            "*/scheduled_tasks*.json",
            "*/cron*.json",
        ]) or (
            in_runtime_data and _matches(a, [
                "*/routines/*",
                "*/schedules/*",
                "*/scheduled_tasks/*",
                "*/routine_state/*",
            ])
        ):
            categories["routines_schedules"].append(name)
        if in_runtime_data and _matches(a, ["*/settings.json", "*/settings/*.json", "*/orb_state.json",
                                            "*/orb_config.json", "*/user_rules/*", "*/experience/*"]):
            categories["settings_state"].append(name)
        if _matches(a, ["*secrets.enc", "*fernet.key", "*.key", "*key*.json", "*.pem",
                        "*.pfx", "*.env", "*/secrets/*"]):
            categories["secrets_keys"].append(name)
        if _matches(a, ["*orb_auth*", "*token*.json", "*/auth/*", "*/browser_profile/*",
                        "*/chrome_cdp_profile/*"]):
            categories["auth_tokens"].append(name)
        if _matches(a, ["*.log", "*/logs/*", "*/__pycache__/*", "*.pyc", "*.pyo",
                        "*/.pytest_cache/*"]):
            categories["logs_cache"].append(name)
        if _matches(a, ["*.png", "*.jpg", "*.jpeg", "*.gif"]) or (
            in_runtime_data and _matches(a, ["*/artifacts/*", "*/uploads/*", "*/webshots/*",
                                             "*/vision_trace/*"])
        ):
            categories["media_artifacts"].append(name)
    return categories


def verify(zip_path: Path) -> dict:
    if not zip_path.exists():
        return {"ok": False, "error": "zip_not_found", "zip": str(zip_path)}
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
    hits = [n for n in names if _is_forbidden(n)]
    classified = _classified_hits(names)
    missing_required = [name for name in REQUIRED_RELEASE_MEMBERS if name not in names]
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    return {
        "ok": (len(hits) == 0 and all(not v for v in classified.values())
               and not missing_required),
        "zip": str(zip_path),
        "sha256": sha,
        "file_count": len(names),
        "forbidden_count": len(hits),
        "forbidden_hits": hits,
        "required_present": not missing_required,
        "missing_required": missing_required,
        "clean_state_checks": {k: len(v) == 0 for k, v in classified.items()},
        "classified_hits": classified,
    }


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ZIP
    rep = verify(target)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep.get("ok") else 1)
