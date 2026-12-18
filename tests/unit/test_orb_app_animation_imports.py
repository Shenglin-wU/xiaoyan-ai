import ast
from pathlib import Path


def test_orb_app_imports_time_for_voice_animation_clock():
    source = Path("app/orb/app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported_names = {
        alias.name
        for node in tree.body
        if isinstance(node, ast.Import)
        for alias in node.names
    }

    assert "time" in imported_names
    assert "time.time()" in source
