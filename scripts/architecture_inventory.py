"""Architecture inventory scanner (架構收斂 §三).

Builds the real intra-`app` import graph by AST (captures lazy in-function imports
too), computes reachability from the FORMAL entry points, and classifies every
module as active / test_only / orphan / legacy. Writes reports/architecture_
inventory.{json,md}. Read-only analysis — changes nothing.

Run:  .venv\\Scripts\\python scripts\\architecture_inventory.py
"""

from __future__ import annotations

import ast
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
TESTS = ROOT / "tests"

# The FORMAL entry points: what the running service / launchers actually start.
FORMAL_ROOTS = {
    "app.main", "app.runtime.supervisor", "app.runtime.lifecycle", "app.runtime.heartbeat",
    "app.api.chat", "app.api.runtime", "app.api.artifacts", "app.api.tasks",
    "app.api.voice", "app.api.extension", "app.api.settings", "app.api.system",
    "app.agent.router", "app.agent.loop", "app.tools.registry",
}


def mod_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def all_modules(base: Path) -> dict[str, Path]:
    out = {}
    for p in base.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        out[mod_name(p)] = p
    return out


def imports_of(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return set()
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("app"):
                    found.add(a.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.startswith("app"):
                found.add(node.module)
                for a in node.names:           # from app.pkg import submodule
                    found.add(f"{node.module}.{a.name}")
    return found


def _reached_without_import(name: str, app_mods: dict, names: set) -> str:
    """Why a module with no importer is nonetheless live, or "".

    Two shapes get flagged as orphans and are not. A worker is launched as a
    SUBPROCESS by file path — kws_worker, whisper_worker, melo_worker — so nothing
    imports it and it is entirely load-bearing; recommending its deletion because the
    import graph cannot see a subprocess would break the feature it implements. And a
    package __init__ shows up bare when callers import its submodules directly.
    """
    leaf = name.rsplit(".", 1)[-1]
    if any(other != name and other.startswith(name + ".") for other in names):
        return "package whose submodules are imported"
    for other, other_path in app_mods.items():
        if other == name:
            continue
        source = other_path.read_text(encoding="utf-8", errors="ignore")
        if f'"{leaf}.py"' in source or f"'{leaf}.py'" in source or f"{leaf}.py" in source:
            return f"launched as a subprocess by {other}"
    return ""


def main() -> int:
    app_mods = all_modules(APP)
    names = set(app_mods)

    edges: dict[str, set[str]] = {}
    for name, path in app_mods.items():
        deps = {d for d in imports_of(path) if d in names}
        edges[name] = deps

    imported_by: dict[str, set[str]] = defaultdict(set)
    for name, deps in edges.items():
        for d in deps:
            imported_by[d].add(name)

    # reachability from formal roots
    reachable: set[str] = set()
    stack = [r for r in FORMAL_ROOTS if r in names]
    while stack:
        cur = stack.pop()
        if cur in reachable:
            continue
        reachable.add(cur)
        stack.extend(edges.get(cur, ()))

    # test-imported modules
    test_imports: set[str] = set()
    for p in TESTS.rglob("*.py"):
        if "__pycache__" in p.parts:
            continue
        test_imports |= {d for d in imports_of(p) if d in names}

    records = []
    for name in sorted(names):
        path = app_mods[name]
        text = path.read_text(encoding="utf-8", errors="ignore")
        is_legacy = ("legacy" in name.split(".")) or ("# DEPRECATED" in text)
        in_formal = name in reachable
        if is_legacy:
            status, decision = "legacy", "deprecate"
        elif in_formal:
            status, decision = "active", "keep"
        elif _reached_without_import(name, app_mods, names):
            # Checked BEFORE test_only: kws_worker is imported by a test AND launched
            # as a subprocess in production. Reporting it as test-only invites exactly
            # the deletion this check exists to prevent.
            status, decision = "active", "keep"
        elif name in test_imports:
            status, decision = "test_only", "review"
        else:
            status, decision = "orphan", "review"
        records.append({
            "module": name,
            "status": status,
            "imported_by": sorted(imported_by.get(name, ())),
            "imports": sorted(edges.get(name, ())),
            "formal_entry_path": in_formal,
            "runtime_used": in_formal,
            "test_imported": name in test_imports,
            "decision": decision,
            "reason": ("legacy/deprecated marker" if is_legacy else
                       "reachable from a formal entry point" if in_formal else
                       "only imported by tests" if name in test_imports else
                       "not imported by any formal entry or test"),
        })

    summary = defaultdict(int)
    for r in records:
        summary[r["status"]] += 1

    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "architecture_inventory.json").write_text(
        json.dumps({"summary": dict(summary), "formal_roots": sorted(FORMAL_ROOTS),
                    "modules": records}, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# 小言AI Architecture Inventory", "",
             f"Total app modules: **{len(records)}**",
             "Status counts: " + ", ".join(f"`{k}`={v}" for k, v in sorted(summary.items())),
             "", "Formal entry roots: " + ", ".join(f"`{r}`" for r in sorted(FORMAL_ROOTS)),
             "", "| module | status | decision | formal | tests | imported_by | reason |",
             "|---|---|---|---|---|---|---|"]
    for r in records:
        lines.append("| `{module}` | {status} | {decision} | {f} | {t} | {n} | {reason} |".format(
            f="✓" if r["formal_entry_path"] else "✗",
            t="✓" if r["test_imported"] else "·",
            n=len(r["imported_by"]), **r))
    (ROOT / "reports" / "architecture_inventory.md").write_text("\n".join(lines), encoding="utf-8")

    print("modules:", len(records), "| status:", dict(summary))
    print("orphans:", [r["module"] for r in records if r["status"] == "orphan"])
    print("test_only:", [r["module"] for r in records if r["status"] == "test_only"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
