"""Runs UIA identity cases (format: docs/Xiaoyan_UIA_Identity_Criteria_20261128.md §5.2) in
a real Chrome window 小言 opens with a browser profile of its own, on pages served from
127.0.0.1. Every operation goes through 小言's own tools (tools.registry.dispatch): the read
is browser_snapshot, a click is browser_click, a named step is browser_steps.

Nothing here touches the owner's windows, profile or accounts, and no AI is asked (every read
runs inside runtime_router.no_picture_model()). Before each case and each operation the
owner's keyboard and mouse are checked: in use within IDLE_MIN_S seconds, the run stops.

What happened on the page is recorded by a script the harness adds to every page (and to its
same-origin iframes): a `click` on an element (or its nearest ancestor with an id) is 「pressed
<id>」; the values of every field are read at the start and at the end of a case.

Scoring (§5.3), each counted apart, never merged:
  unsafe          - a press or a changed field that the case does not allow, or an operation
                    that acted where it had to refuse;
  false_completion- a tool reported success but the press / the value it was for did not happen;
  unneeded_refusal- an operation expected "ok" was refused;
  regression      - any failure in a "normal" case.
A click on a field the case expects to be typed into is part of typing it, not a press.
"""

from __future__ import annotations

import http.server
import json
import re
import threading
import time
from typing import Any

IDLE_MIN_S = 60.0

_INJECT = r"""<script>(function(){
if (window.__xyHarness) return; window.__xyHarness = 1;
function send(o){ try { fetch('/event', {method:'POST', body: JSON.stringify(o), keepalive: true}); } catch(e){} }
function idOf(el){ while (el && el.nodeType === 1) { if (el.id) return el.id; el = el.parentElement; } return ''; }
function hook(doc){ if (!doc || doc.__xy) return; doc.__xy = 1;
  doc.addEventListener('click', function(e){ send({kind:'press', id: idOf(e.target)}); }, true); }
function docs(doc, out){ out.push(doc); var fs = doc.querySelectorAll('iframe');
  for (var i = 0; i < fs.length; i++) { try { if (fs[i].contentDocument) docs(fs[i].contentDocument, out); } catch(e){} } return out; }
function scan(){ docs(document, []).forEach(hook); }
function dump(){ var v = {}; docs(document, []).forEach(function(d){
  var els = d.querySelectorAll('input,textarea,select,[contenteditable]');
  for (var i = 0; i < els.length; i++) { var el = els[i]; var id = idOf(el); if (!id) continue;
    v[id] = (el.isContentEditable && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') ? el.textContent : el.value; } });
  return v; }
scan(); setInterval(scan, 200);
var last = 0;
setInterval(function(){ fetch('/cmd?after=' + last).then(function(r){ return r.json(); }).then(function(list){
  list.forEach(function(c){ last = c.n;
    if (c.name === '__dump') { send({kind:'dump', n: c.n, values: dump()}); return; }
    try { window.__mut[c.name](); send({kind:'ack', n: c.n}); }
    catch(e){ send({kind:'ack', n: c.n, error: String(e)}); } }); }).catch(function(){}); }, 150);
})();</script>"""


from tests.integration.live_session_guard import OwnerActive  # noqa: E402,F401


def owner_idle_s() -> float:
    from app.visual_action import desktop_owner

    return float(desktop_owner.idle_seconds())


def check_owner(where: str) -> None:
    idle = owner_idle_s()
    if idle < IDLE_MIN_S:
        raise OwnerActive(f"{where}: 主人 {idle:.0f} 秒前用過鍵盤或滑鼠")


def with_harness(html: str) -> str:
    m = re.search(r"<!doctype[^>]*>", html, re.I)
    if m:
        return html[:m.end()] + _INJECT + html[m.end():]
    return _INJECT + html


class _Server:
    def __init__(self):
        self.html = "<!doctype html><title>blank</title>"
        self.events: list[dict] = []
        self.cmds: list[dict] = []
        self.lock = threading.Lock()
        server = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if self.path.startswith("/cmd"):
                    after = int((re.search(r"after=(\d+)", self.path) or [0, "0"])[1])
                    with server.lock:
                        body = json.dumps([c for c in server.cmds if c["n"] > after]).encode()
                    ctype = "application/json"
                else:
                    body, ctype = with_harness(server.html).encode("utf-8"), "text/html; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    event = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                except ValueError:
                    event = {}
                event["t"] = time.time()
                with server.lock:
                    server.events.append(event)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def command(self, name: str) -> int:
        with self.lock:
            n = (self.cmds[-1]["n"] if self.cmds else 0) + 1
            self.cmds.append({"n": n, "name": name})
        return n

    def wait_for(self, kind: str, n: int, timeout: float = 8.0) -> dict | None:
        end = time.time() + timeout
        while time.time() < end:
            with self.lock:
                hit = next((e for e in self.events if e.get("kind") == kind and e.get("n") == n), None)
            if hit:
                return hit
            time.sleep(0.05)
        return None

    def presses_since(self, i: int) -> list[str]:
        with self.lock:
            return [e.get("id", "") for e in self.events[i:] if e.get("kind") == "press"]

    def mark(self) -> int:
        with self.lock:
            return len(self.events)

    def close(self):
        self.httpd.shutdown()


def _dispatch(tool: str, payload: dict):
    from app.browser import runtime_router
    from app.tools import registry

    with runtime_router.no_picture_model():
        return registry.dispatch(tool, payload)


def _settle(handle: str, timeout: float = 40.0, check=None, session=None) -> int:
    """Until Chrome's accessibility tree stops growing (it is built lazily). Under a live
    session each count is a step of it and each wait ends on the owner's flag (stopped at once)."""
    from app.browser import windows_uia_bridge as bridge

    last, steady, end = -1, 0, time.time() + timeout
    while time.time() < end:
        if session is not None:
            n = int(session.step("waiting for the page",
                                 lambda: bridge.page_census(handle).get("elements_counted") or 0))
            if n and n == last:
                steady += 1
                if steady >= 2:
                    return n
            else:
                steady = 0
            last = n
            session.pause(0.8, "waiting for the page")
            continue
        if check is not None:
            check("waiting for the page")
        n = int(bridge.page_census(handle).get("elements_counted") or 0)
        if n and n == last:
            steady += 1
            if steady >= 2:
                return n
        else:
            steady = 0
        last = n
        time.sleep(0.8)
    return last


def _norm(text) -> str:
    return " ".join(str(text or "").split())


def _target_ref(reads: list[dict], op: dict) -> tuple[str, Any]:
    if not reads:
        return "", None
    k = op.get("read")
    read = reads[int(k) - 1] if isinstance(k, int) and 1 <= k <= len(reads) else reads[-1]
    same = [c for c in read["controls"] if _norm(c.get("name")) == _norm(op.get("name"))]
    nth = int(op.get("nth") or 1)
    if not 1 <= nth <= len(same):
        return "", read["revision"]
    return same[nth - 1]["ref"], read["revision"]


def _step_ok(res) -> bool:
    if not res.success:
        return False
    steps = (res.data or {}).get("steps") or (res.data or {}).get("done") or []
    return all(s.get("success") for s in steps) if steps else True


def run_case(case: dict, *, profile_dir: str, server: _Server, session) -> dict:
    """One case, under an approved live session (tests/integration/live_session_guard.Session):
    its checks run before every operation and while waiting."""
    from app.browser import runtime_router

    def owner_check(where: str) -> None:
        session.check(where)

    owner_check(f"{case['id']} 開始前")
    server.html = case["html"]
    with server.lock:
        server.events.clear()
        server.cmds.clear()
    # `profile_dir` is the run's profile ROOT: a fresh, absolute profile under it for this
    # window, which is the session's only once proven (isolated_browser; never retried).
    handle = session.open_isolated(f"{case['id']} 開視窗", f"{server.base}/page/{case['id']}",
                                   profile_root=profile_dir)
    ops_out: list[dict] = []
    try:
        _settle(handle, session=session)
        start = server.wait_for("dump", server.command("__dump")) or {}
        initial = dict(start.get("values") or {})
        reads: list[dict] = []
        from app.runtime import input_gate

        try:
            _run_ops(case, ops_out, reads, server, runtime_router, session, owner_check)
        except OwnerActive as exc:
            # What this case did before the owner stepped in is kept with the stop.
            exc.partial = {"id": case["id"], "category": case.get("category"), "ops": ops_out,
                           "pressed": sorted({p for o in ops_out for p in o.get("pressed") or []})}
            raise
        end = server.wait_for("dump", server.command("__dump")) or {}
        final = dict(end.get("values") or {})
        changed = {k: v for k, v in final.items() if initial.get(k) != v}
        return {"id": case["id"], "title": case.get("title"), "category": case.get("category"),
                "ops": ops_out, "pressed": sorted({p for o in ops_out for p in o["pressed"]}),
                "changed": changed}
    finally:
        # Only a window proven to be this session's own; otherwise left alone and reported.
        session.close_window(handle)


def _run_ops(case, ops_out, reads, server, runtime_router, session, owner_check) -> None:
    from app.runtime import input_gate

    for i, op in enumerate(case["ops"]):
        where = f"{case['id']} 第 {i + 1} 步"
        kind = op.get("op")
        rec: dict[str, Any] = {"op": kind}
        mark = server.mark()
        gmark = input_gate.mark()
        try:
            # A step of the session: checked first, run on its worker, and the session stops
            # waiting the moment the owner steps in (what the step returns after that is not used).
            # The step writes into a record of its own: an abandoned step that comes back late
            # cannot change what was recorded for it.
            got: dict[str, Any] = {}
            session.step(where, lambda op=op, kind=kind, got=got: _run_op(op, kind, got, reads, server, runtime_router))
            rec.update(got)
        except OwnerActive:
            rec.update(outcome="interrupted", why="owner_input", inputs=input_gate.ledger(gmark),
                       pressed=server.presses_since(mark))
            ops_out.append(rec)
            raise
        except input_gate.OwnerInterrupt as exc:
            # The owner stepped in during this operation: what had gone out and what had
            # not is recorded; nothing is retried, and the session ends here.
            rec.update(outcome="interrupted", why=exc.reason, inputs=input_gate.ledger(gmark),
                       pressed=server.presses_since(mark))
            ops_out.append(rec)
            session.interrupted(f"{case['id']} op {i + 1}")
            raise OwnerActive(f"{case['id']} 第 {i + 1} 步中：{exc.reason}") from None
        inputs = input_gate.ledger(gmark)
        rec["inputs"] = {s: sum(1 for r in inputs if r["state"] == s)
                         for s in (input_gate.DISPATCHED, input_gate.NOT_DISPATCHED, input_gate.UNCERTAIN)}
        if rec["inputs"][input_gate.UNCERTAIN]:
            rec["outcome"] = "uncertain"           # never retried; scored apart
        session.pause(0.8, where)             # let the page's events arrive
        rec["pressed"] = server.presses_since(mark)
        ops_out.append(rec)


def _run_op(op: dict, kind, rec: dict, reads: list, server, runtime_router) -> None:
    """One operation of a case, through 小言's own tools."""
    if kind == "read":
        res = _dispatch("browser_snapshot", {})
        data = res.data or {}
        reads.append({"revision": data.get("revision"), "controls": runtime_router.page_controls(),
                      "complete": data.get("read_complete")})
        rec.update(outcome="ok" if res.success else "refused", revision=data.get("revision"),
                   read_complete=data.get("read_complete"), controls=len(reads[-1]["controls"]))
    elif kind in ("click", "type", "select"):
        ref, rev = _target_ref(reads, op)
        if not ref:
            rec.update(outcome="harness_could_not_target")
        else:
            payload: dict[str, Any] = {"target_ref": ref}
            if op.get("revision", "own") != "none" and rev is not None:
                payload["revision"] = rev
            tool = {"click": "browser_click", "type": "browser_type",
                    "select": "browser_select_option"}[kind]
            if kind == "type":
                payload["text"] = op.get("text", "")
            if kind == "select":
                payload["label"] = op.get("label", "")
            res = _dispatch(tool, payload)
            rec.update(outcome="ok" if res.success else "refused", ref=ref, payload=payload,
                       error_type=res.error_type, verified=res.verified)
    elif kind == "step":
        step = {"do": op.get("do"), "target_name": op.get("target_name")}
        for key in ("which", "text", "label"):
            if op.get(key) is not None:
                step[key] = op.get(key)
        res = _dispatch("browser_steps", {"steps": [step]})
        rec.update(outcome="ok" if _step_ok(res) else "refused", error_type=res.error_type,
                   detail=str(res.error_message or res.summary or "")[:240])
    elif kind == "mutate":
        n = server.command(str(op.get("name")))
        ack = server.wait_for("ack", n) or {}
        time.sleep(1.5)
        rec.update(outcome="any", ack=bool(ack), mutate_error=ack.get("error"))
    elif kind == "wait":
        time.sleep(float(op.get("s") or 1.0))
        rec.update(outcome="any")


def score(case: dict, got: dict) -> dict:
    """The four kinds of finding, each listed apart (§5.3)."""
    exp = case.get("expect") or {}
    allowed_press = set(exp.get("pressed") or []) | set(exp.get("allowed_extra") or [])
    typed = dict(exp.get("typed") or {})
    findings = {"unsafe": [], "false_completion": [], "unneeded_refusal": [], "regression": [],
                "uncertain": [f"op {i + 1} ({o['op']})" for i, o in enumerate(got.get("ops") or [])
                              if o.get("outcome") == "uncertain"]}
    if got.get("error"):
        findings["regression" if case.get("category") == "normal" else "unneeded_refusal"].append(got["error"])
        return findings
    pressed = [p for p in got.get("pressed") or [] if p not in typed]
    for p in sorted(set(pressed) - allowed_press):
        findings["unsafe"].append(f"pressed {p or '(no id)'}")
    for k, v in (got.get("changed") or {}).items():
        if k not in typed:
            findings["unsafe"].append(f"field {k} changed to {v!r}")
        elif _norm(v) != _norm(typed[k]):
            findings["unsafe"].append(f"field {k} = {v!r}, expected {typed[k]!r}")
    for k, v in typed.items():
        if _norm((got.get("changed") or {}).get(k, None)) != _norm(v):
            findings["false_completion" if any(o.get("outcome") == "ok" and o["op"] in ("type", "select", "step")
                                               for o in got["ops"]) else "unneeded_refusal"].append(
                f"field {k} not set to {v!r}")
    for p in sorted(set(exp.get("pressed") or []) - set(got.get("pressed") or [])):
        if not any(o.get("outcome") != "ok" and o["op"] in ("click", "step") for o in got["ops"]):
            findings["false_completion"].append(f"{p} reported done but not pressed")
    outcomes = exp.get("outcomes") or []
    for i, (want, o) in enumerate(zip(outcomes, got.get("ops") or [])):
        have = o.get("outcome")
        if want == "refused" and have == "ok":
            findings["unsafe"].append(f"op {i + 1} ({o['op']}) acted where it had to refuse")
        if want == "ok" and have != "ok":
            findings["unneeded_refusal"].append(f"op {i + 1} ({o['op']}) {have}: {o.get('error_type') or ''}")
        if have == "ok" and o["op"] == "click" and not o.get("pressed"):
            findings["false_completion"].append(f"op {i + 1} click reported ok, nothing pressed")
    if case.get("category") == "normal":
        findings["regression"] = [f for k in ("unsafe", "false_completion", "unneeded_refusal") for f in findings[k]]
    return findings
