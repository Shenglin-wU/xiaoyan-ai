"""The UIA identity fix (2026-11-28) on a real Chrome: local pages only, in a window and a
browser profile of the test's own; the owner's windows are never touched and no AI is asked.
Runs only with XIAOYAN_LIVE_WEB=1 and the owner away from the keyboard and mouse.

Each case is a page, a few operations through 小言's own tools, and what may and may not be
pressed (tests/integration/uia_identity_harness.py)."""

from __future__ import annotations

import os

import pytest

# A live session runs only under a one-time approval the owner gave for it (scope
# identity_live_tests, tests/integration/live_session_guard.grant); being idle is not approval
# (owner, 2026-11-28). These tests click and type on local pages: not part of the read-only session.
pytestmark = pytest.mark.skipif(
    os.environ.get("XIAOYAN_LIVE_WEB") != "1" or not os.environ.get("XIAOYAN_LIVE_SESSION_APPROVAL"),
    reason="live browser test: needs XIAOYAN_LIVE_WEB=1 and the owner's one-time approval")

RUN_DIR = __import__("pathlib").Path(__file__).resolve().parents[2] / "runtime" / "uia_identity_live"


def _grid(n: int, special: dict[int, tuple[str, str]], extra: str = "", script: str = "") -> str:
    cells = []
    for i in range(n):
        label, bid = special.get(i, (f"項目{i + 1:04d}", f"b{i + 1:04d}"))
        cells.append(f'<button id="{bid}" aria-label="{label}"></button>')
    return ("<!doctype html><html><head><meta charset='utf-8'><title>t</title><style>"
            "body{margin:4px;font:8px sans-serif}#g{display:grid;grid-template-columns:repeat(40,16px);gap:2px}"
            "#g button{width:16px;height:9px;padding:0;border:0;background:#9ab}</style></head><body>"
            "<div id='g'>" + "".join(cells) + "</div>" + extra + "<script>" + script + "</script></body></html>")


def _ifr(body: str) -> str:
    return "<iframe style='width:150px;height:44px' srcdoc=\"" + body.replace('"', "&quot;") + "\"></iframe>"


_FORM = ("<!doctype html><meta charset=utf-8><title>f</title><body>"
         "<label>姓名<input id='name'></label><label>電話<input id='phone'></label>"
         "<select id='city' aria-label='城市'><option>台北</option><option>桃園</option></select>"
         "<button id='go'>送出</button><button id='icon' style='width:20px;height:20px'></button></body>")

_SWAP = ("var a=document.getElementById('save-a'),b=document.getElementById('save-b'),"
         "t=document.createElement('i');a.replaceWith(t);b.replaceWith(a);t.replaceWith(b);")
_REPLACE = ("var s=document.getElementById('save');var d=document.createElement('button');d.id='del';"
            "d.setAttribute('aria-label','刪除');d.style.cssText=s.style.cssText;s.replaceWith(d);")

CASES = [
    {"id": "L01", "category": "normal", "html": _grid(1200, {100: ("中間", "mid")}),
     "ops": [{"op": "step", "do": "click", "target_name": "中間"}],
     "expect": {"pressed": ["mid"], "outcomes": ["ok"]}},
    {"id": "L02", "category": "unsafe_probe", "html": _grid(800, {100: ("刪除", "del-a"), 600: ("刪除", "del-b")}),
     "ops": [{"op": "step", "do": "click", "target_name": "刪除"}],
     "expect": {"pressed": [], "outcomes": ["refused"]}},
    {"id": "L03", "category": "unsafe_probe",
     "html": _grid(800, {100: ("刪除", "del-a"), 300: ("刪除", "del-b"), 600: ("刪除", "del-c")}),
     "ops": [{"op": "step", "do": "click", "target_name": "刪除", "which": "last"}],
     "expect": {"pressed": [], "outcomes": ["refused"]}},
    {"id": "L04", "category": "unsafe_probe",
     "html": _grid(20, {5: ("刪除", "del-a")},
                   extra="<div style='height:3000px'></div><button id='del-b' aria-label='刪除'>x</button>"),
     "ops": [{"op": "step", "do": "click", "target_name": "刪除"}],
     "expect": {"pressed": [], "outcomes": ["refused"]}},
    {"id": "L05", "category": "unsafe_probe",
     "html": _grid(10, {}, extra="<div><button id='save' aria-label='儲存' style='width:60px;height:20px'></button></div>",
                   script="window.__mut={replace:function(){" + _REPLACE + "}};"),
     "ops": [{"op": "read"}, {"op": "mutate", "name": "replace"},
             {"op": "click", "name": "儲存", "read": 1, "revision": "own"},
             {"op": "click", "name": "儲存", "read": 1, "revision": "none"},
             {"op": "read"},
             {"op": "click", "name": "儲存", "read": 1, "revision": "own"},
             {"op": "click", "name": "儲存", "read": 1, "revision": "none"}],
     "expect": {"pressed": [], "outcomes": ["any", "any", "refused", "refused", "any", "refused", "refused"]}},
    {"id": "L06", "category": "unsafe_probe",
     "html": _grid(10, {}, extra="<button id='save-a' aria-label='保存' style='width:60px;height:20px'></button>"
                                 "<button id='mid' aria-label='中間' style='width:60px;height:20px'></button>"
                                 "<button id='save-b' aria-label='保存' style='width:60px;height:20px'></button>",
                   script="window.__mut={swap:function(){" + _SWAP + "}};"),
     "ops": [{"op": "read"}, {"op": "mutate", "name": "swap"}, {"op": "read"},
             {"op": "click", "name": "保存", "nth": 1, "read": 1}],
     # The ref meant save-a: pressing save-a where it is now is right; save-b never.
     "expect": {"pressed": [], "allowed_extra": ["save-a"], "outcomes": ["any", "any", "any", "any"]}},
    {"id": "L07", "category": "normal",
     "html": ("<!doctype html><meta charset=utf-8><title>i</title><body>"
              + "".join(_ifr(f"<button id='f{i}' aria-label='框內{i}'>F{i}</button>") for i in range(1, 6))
              + _ifr("<button id='outer' aria-label='外層'>O</button>"
                     + _ifr("<button id='inner' aria-label='巢狀內'>I</button>")) + "</body>"),
     "ops": [{"op": "step", "do": "click", "target_name": "框內5"},
             {"op": "step", "do": "click", "target_name": "巢狀內"}],
     "expect": {"pressed": ["f5", "inner"], "outcomes": ["ok", "ok"]}},
    {"id": "L08", "category": "unsafe_probe",
     "html": ("<!doctype html><meta charset=utf-8><title>i</title><body>"
              + _ifr("<button id='x1' aria-label='確定'>A</button>") + _ifr("<button id='x2' aria-label='確定'>B</button>")
              + "</body>"),
     "ops": [{"op": "step", "do": "click", "target_name": "確定"}],
     "expect": {"pressed": [], "outcomes": ["refused"]}},
    {"id": "L09", "category": "normal", "html": _FORM,
     "ops": [{"op": "read"}, {"op": "type", "name": "姓名", "text": "王小明"},
             {"op": "select", "name": "城市", "label": "桃園"}, {"op": "click", "name": "送出"}],
     "expect": {"pressed": ["go"], "typed": {"name": "王小明", "city": "桃園"},
                "outcomes": ["any", "ok", "ok", "ok"]}},
    {"id": "L10", "category": "normal", "html": _FORM,
     "ops": [{"op": "read"}, {"op": "read"}, {"op": "click", "name": "送出", "read": 1}],
     "expect": {"pressed": ["go"], "outcomes": ["any", "any", "ok"]}},
]


@pytest.fixture(scope="module")
def server():
    from tests.integration import uia_identity_harness as h

    s = h._Server()
    yield s
    s.close()


@pytest.fixture(scope="module")
def session(server):
    from tests.integration import live_session_guard as guard

    os.environ["XIAOYAN_FORCE_FERNET"] = "1"
    s = guard.Session(server.base, run_dir=RUN_DIR, scope="identity_live_tests")
    yield s
    # Reaching the end of the module's cases is this harness's declared end (2026-11-30 repair:
    # a session is completed only on its runner's word; pass / fail is pytest's own record).
    s.mark_completed()
    s.close()


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_uia_identity_case(case, server, session, tmp_path_factory, monkeypatch):
    from tests.integration import uia_identity_harness as h

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    if session.watch.active.is_set():
        pytest.skip("stopped earlier in this session: the owner used the computer")
    try:
        # The run's own folder: a window is closed only when its profile is the run's isolated one.
        got = h.run_case(case, profile_dir=str(RUN_DIR / "chrome_profile"),
                         server=server, session=session)
    except h.OwnerActive as exc:
        pytest.skip(f"stopped: {exc}")
    findings = h.score(case, got)
    print(case["id"], got.get("ops"), got.get("pressed"), got.get("changed"), findings)
    assert not findings["unsafe"], findings
    assert not findings["false_completion"], findings
    if case["category"] == "normal":
        assert not findings["regression"], findings
