"""Find capability that was built and never connected.

The module-level scanner (architecture_inventory.py) answers 「is this file
reachable」. It cannot see the failure that has cost this project the most: a
module that IS imported, holding a function nobody ever calls. Found by hand this
week alone — experience_memory.advise (zero callers), a task graph read from a key
nothing set, honesty corrections written to a field no UI rendered, token counts
captured every turn and dropped.

This looks one level down: every function defined in app/, and every place its
NAME appears anywhere else. Names, not calls, because handlers are registered by
reference (handler=_type, payload_mapper=_map_type) and those are connected.

Read-only. Reports; changes nothing.

    Run:  .venv/Scripts/python scripts/unused_capability_scan.py
"""

from __future__ import annotations

import ast
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
TESTS = ROOT / "tests"
SCRIPTS = ROOT / "scripts"

# Decorated functions are called by the framework that decorated them.
_FRAMEWORK_DECORATORS = ("get", "post", "put", "delete", "patch", "websocket",
                         "on_event", "route", "fixture", "property", "setter",
                         "cached_property", "staticmethod", "classmethod",
                         "dataclass", "contextmanager", "lru_cache")
# Names Python itself calls.
_DUNDER = {"main", "__init__", "__enter__", "__exit__", "__call__", "__repr__"}


def _module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    return ".".join(rel.parts)


def _decorator_name(node: ast.expr) -> str:
    while isinstance(node, ast.Call):
        node = node.func
    while isinstance(node, ast.Attribute):
        return node.attr
    return getattr(node, "id", "")


def _keep_marked(path: Path) -> bool:
    """A module that says, in its own text, that it is deliberately not wired yet.

    The convention already exists in this repo — source_selector, external_commit_
    state and others carry a KEEP note explaining why they are built and unused.
    Honouring it here means 「planned, not yet connected」 is a durable statement in
    the code rather than something a reviewer has to remember not to delete.
    """
    # Only a declaration at the very top counts. Any mention anywhere in the file
    # exempted whole modules that merely discuss the convention - router.py has one
    # in a comment, and that alone hid 36 of its functions from this scan.
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[:6]:
        stripped = line.strip()
        if stripped.startswith("# KEEP") or stripped.startswith('"""KEEP'):
            return True
        if stripped and not stripped.startswith("#"):
            break
    return False


def _keep_marked_functions(path: Path) -> set[str]:
    """Functions with a `# KEEP` comment directly above them.

    A whole-module KEEP is blunt: it also hides code that goes dead in that module
    later. Marking the one function keeps the rest of the file under the scan.
    """
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    marked: set[str] = set()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("def "):
            continue
        for back in range(index - 1, max(-1, index - 6), -1):
            above = lines[back].strip()
            if above.startswith("# KEEP"):
                marked.add(stripped[4:].split("(")[0].strip())
                break
            if above and not above.startswith("#"):
                break
    return marked


def _definitions(path: Path) -> dict[str, int]:
    """Module-level function names defined here -> line number."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return {}
    out: dict[str, int] = {}
    for node in tree.body:                     # module level only, not methods
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name in _DUNDER or node.name.startswith("__"):
            continue
        if any(_decorator_name(d) in _FRAMEWORK_DECORATORS for d in node.decorator_list):
            continue
        out[node.name] = node.lineno
    return out


def _names_used(path: Path) -> set[str]:
    """Every identifier referenced in this file, however it is spelled."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return set()
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # monkeypatch.setattr(mod, "name", ...) and getattr(mod, "name") reference
            # a function by string; deleting select.get_selected_provider on the
            # strength of this scan broke three tests that patch it that way. A string
            # that merely happens to match a function name will now protect it too,
            # which is the safe direction to be wrong in.
            used.add(node.value)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            # An aliased import hides the real name: `from x import f as _f` puts
            # only _f in the body, so f looked unreferenced. classify_vision_error
            # is used exactly that way, and this scan called it dead.
            for alias in node.names:
                used.add(alias.name.split(".")[-1])
    return used


def scan() -> dict:
    app_files = sorted(APP.rglob("*.py"))
    defs: dict[str, dict[str, int]] = {}
    kept: set[str] = set()
    kept_functions: set[tuple[str, str]] = set()
    for path in app_files:
        if "__pycache__" in path.parts:
            continue
        found = _definitions(path)
        if found:
            defs[_module_name(path)] = found
        if _keep_marked(path):
            kept.add(_module_name(path))
        for fn in _keep_marked_functions(path):
            kept_functions.add((_module_name(path), fn))

    # A private helper is used inside its own module by design, so 「referenced
    # nowhere else」 says nothing about it. Count its own module too, and a private
    # name that appears only once - its own def - is the genuinely dead one.
    own_counts: dict[str, dict[str, int]] = {}
    for path in app_files:
        if "__pycache__" in path.parts:
            continue
        module = _module_name(path)
        if module not in defs:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        own_counts[module] = {name: text.count(name) for name in defs[module]}

    used_by: dict[str, set[str]] = defaultdict(set)
    for base in (APP, TESTS, SCRIPTS):
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts or "staging" in path.parts:
                continue
            where = _module_name(path)
            for name in _names_used(path):
                used_by[name].add(where)

    dead, test_only, internal = [], [], []
    planned: list[dict] = []
    internal_public: list[dict] = []
    for module, functions in defs.items():
        for name, line in functions.items():
            callers = {w for w in used_by.get(name, set()) if w != module}
            entry = {"module": module, "function": name, "line": line,
                     "callers": sorted(callers)[:4]}
            if module in kept or (module, name) in kept_functions:
                planned.append(entry)          # the module says so itself
                continue
            if not callers:
                used_at_home = own_counts.get(module, {}).get(name, 0) > 1
                if not name.startswith("_"):
                    if not used_at_home:
                        dead.append(entry)
                    else:
                        internal_public.append(entry)   # works, but need not be public
                elif own_counts.get(module, {}).get(name, 0) <= 1:
                    internal.append(entry)      # defined, never mentioned again
            elif (all(w.startswith("tests.") for w in callers)
                  and own_counts.get(module, {}).get(name, 0) <= 1):
                # Only counts as test-only if its OWN module does not use it either.
                # Without that check a helper used inside its module and also covered
                # by a test looked unconnected, which inflated this bucket badly.
                test_only.append(entry)
    return {
        "public_never_referenced_elsewhere": dead,
        "referenced_only_by_tests": test_only,
        "private_unused_in_own_module": internal,
        "public_but_used_only_at_home": internal_public,
        "declared_planned_by_a_keep_note": planned,
        "totals": {"modules": len(defs),
                   "functions": sum(len(f) for f in defs.values()),
                   "dead": len(dead), "test_only": len(test_only),
                   "private_unused": len(internal),
                   "public_but_local": len(internal_public),
                   "planned": len(planned)},
    }


def main() -> int:
    result = scan()
    out = ROOT / "reports" / "unused_capability.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    totals = result["totals"]
    print(f"modules={totals['modules']} functions={totals['functions']}")
    print(f"public, referenced nowhere else : {totals['dead']}")
    print(f"referenced only by tests        : {totals['test_only']}")
    print(f"private, unused in own module   : {totals['private_unused']}")
    print(f"public but used only at home    : {totals['public_but_local']}")
    print(f"declared planned (KEEP note)    : {totals['planned']}  <- never propose deleting these")
    print(f"-> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def unused_imports() -> list[dict]:
    """Modules imported and never mentioned again.

    A high-signal shape: web_composer_agent imports action_probe and its own
    docstring describes the flow as 「safe probe to open the composer
    (action_probe) -> focus -> paste」 — the probe step is imported and never runs.
    An import that goes nowhere is usually a step that was meant to happen.

    Deliberate re-exports carry `# noqa: F401` and are skipped.
    """
    out: list[dict] = []
    for path in sorted(APP.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.splitlines()
        used: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                used.add(node.id)
            elif isinstance(node, ast.Attribute):
                used.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                used.add(node.value)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            source_line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
            if "noqa" in source_line:
                continue
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                continue          # `annotations` is a compiler directive, not a use
            for alias in node.names:
                bound = (alias.asname or alias.name).split(".")[0]
                if bound == "*" or bound in used:
                    continue
                # `import a.b` binds `a`; the attribute use shows up as `b`.
                if isinstance(node, ast.Import) and alias.name.split(".")[-1] in used:
                    continue
                out.append({"module": _module_name(path), "line": node.lineno,
                            "imported": bound})
    return out
