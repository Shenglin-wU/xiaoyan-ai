"""Frontend render_util.js — asserts the ACTUAL rendered HTML is a clickable <a href>,
never [object Object]. Runs the real JS module in node (skips if node is absent).

This is the offline lock for the source-link format bug: the backend emits source items
as {label,url} objects, and the frontend must render <a href="url">label</a> — not stringify
the object to "[object Object]".
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from app import paths

_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node not available")

_UTIL = paths.PROJECT_ROOT / "app" / "static" / "render_util.js"


def _run(js: str) -> dict:
    script = f"const R = require({json.dumps(str(_UTIL))});\n{js}"
    out = subprocess.check_output([_NODE, "-e", script], text=True, encoding="utf-8")
    return json.loads(out)


def test_source_objects_render_clickable_anchor_not_object_object():
    data = _run(
        'console.log(JSON.stringify({html: R.sourceItemsHtml(['
        '{label:"自由地產", url:"https://estate.ltn.com.tw/"},'
        '{title:"地產站", url:"https://realestate.example/n"},'
        '"純文字來源"'
        ']) }));'
    )
    html = data["html"]
    assert '<a href="https://estate.ltn.com.tw/"' in html
    assert "自由地產</a>" in html
    assert '<a href="https://realestate.example/n"' in html      # {title,url} also clickable
    assert "地產站</a>" in html
    assert "<li>純文字來源</li>" in html                          # plain string stays a label
    assert "[object Object]" not in html                         # the bug must be gone
    assert 'target="_blank"' in html and 'rel="noopener noreferrer"' in html


def test_non_http_url_is_not_a_link():
    data = _run('console.log(JSON.stringify({html: R.sourceItemsHtml('
                '[{label:"壞", url:"javascript:alert(1)"}]) }));')
    assert "<a " not in data["html"] and "壞" in data["html"]


def test_linkify_makes_in_prose_url_clickable():
    data = _run('console.log(JSON.stringify({html: '
                'R.linkify(R.escapeHtml("詳見 https://estate.ltn.com.tw/ 這篇")) }));')
    assert '<a href="https://estate.ltn.com.tw/"' in data["html"]
    assert "&lt;" not in data["html"].replace("&lt;", "")  # escaping intact, no raw <


def test_escapehtml_escapes_angle_brackets():
    data = _run('console.log(JSON.stringify({html: R.escapeHtml("<b>&</b>") }));')
    assert data["html"] == "&lt;b&gt;&amp;&lt;/b&gt;"
