"""No name is used that is never defined.

Two of these were found in shipped code on 2026-09-24, both on the live path and
both invisible to every other test:

- loop.py called `_remember_strategy` after a rewrite of the function above it had
  deleted it. Every operation that timed out raised NameError inside the loop.
- tools/browser.py called `desktop_runtime_router.execute`, a name left by a rename
  of the browser router. The NameError was swallowed by a broad except, so the
  foreground check never ran and every bring-to-front reported foreground=False.

A swallowed NameError is the worst kind: nothing crashes, the feature just silently
stops working. This walks every source file's symbol tables (stdlib `symtable`, the
same thing the compiler uses) and fails on a free name that resolves to module scope
but is bound neither there nor in builtins.
"""
from __future__ import annotations

import builtins
import symtable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_BUILTINS = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__builtins__", "__spec__", "__loader__",
    "__package__", "__path__", "__annotations__", "__dict__", "__module__",
    "__qualname__", "__class__", "WindowsError",
}


def _module_names(top: symtable.SymbolTable) -> set[str]:
    names = {s.get_name() for s in top.get_symbols()
             if s.is_assigned() or s.is_imported() or s.is_namespace() or s.is_parameter()}

    def declared_globals(table):
        for s in table.get_symbols():
            if s.is_declared_global() and s.is_assigned():
                names.add(s.get_name())
        for child in table.get_children():
            declared_globals(child)

    declared_globals(top)
    return names


def _undefined(table, known: set[str], out: list, where: str) -> None:
    for s in table.get_symbols():
        name = s.get_name()
        if not s.is_referenced() or name in known or name in _BUILTINS:
            continue
        if table.get_type() == "module":
            out.append(f"{where}: '{name}'")
            continue
        # A parameter or a name bound in this scope is never undefined. (symtable
        # also reports those as global inside a function named `top`, the name it
        # gives the module scope - hence the explicit check.)
        if s.is_parameter() or s.is_local() or s.is_free():
            continue
        if s.is_global():
            out.append(f"{where} in {table.get_name()}(): '{name}'")
    for child in table.get_children():
        _undefined(child, known, out, where)


def test_no_source_file_uses_a_name_it_never_defines():
    problems: list[str] = []
    for tree in ("app", "scripts"):
        for path in sorted((ROOT / tree).rglob("*.py")):
            if {"__pycache__", "staging"} & set(path.parts):
                continue
            source = path.read_text(encoding="utf-8")
            if "import *" in source:
                continue
            top = symtable.symtable(source, str(path), "exec")
            _undefined(top, _module_names(top), problems, str(path.relative_to(ROOT)))
    assert not problems, "\n".join(problems)


def test_a_timed_out_operation_is_remembered_not_crashed():
    from app.agent import loop

    loop._remember_strategy({"intent": "research"}, "browser_dom", "timeout")
    loop._remember_strategy(None, "", "timeout")
