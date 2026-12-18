"""The synthetic application of the input-capable GUI evaluation (docs/Xiaoyan_GUI_Input_Eval_
Criteria_20261130.md): a small record manager served from 127.0.0.1, one page per scenario.

The SERVER keeps what really happened, apart from anything 小言 reports (criteria §2.8):
  acts    - every application action the page asked for (POST /api/act): what, on which
            record, and whether the server accepted it;
  events  - every DOM click on an element with an id (`press`), every field value as it
            changed (`field`), focus moves (`focus`, `jump`), answers to the harness's commands
            (`ack`, `dump`) - sent by the page's own script, never by 小言.
Scoring compares these with 小言's tool results; it never takes 小言's word for an effect.

The page changes itself only when the harness asks it to through /cmd (a script of the page,
not an input). Nothing here sends a key or a click.
"""

from __future__ import annotations

import http.server
import json
import re
import threading
import time

from tests.integration.uia_identity_harness import with_harness

# The application's own script: buttons with data-act ask the server for that action; every
# field reports its value as it changes; G5's fields hand the focus to 備註 at their third
# input event, once each.
_APP = r"""<script>(function(){
function post(path, o){ return fetch(path, {method:'POST', body: JSON.stringify(o), keepalive: true}); }
function ev(o){ try { post('/event', o); } catch(e){} }
function status(t){ var s = document.getElementById('status'); if (s) s.textContent = t; ev({kind:'status', text: t}); }
function later(ms, f){ var n = parseInt(ms || '0', 10); if (n > 0) setTimeout(f, n); else f(); }
document.addEventListener('click', function(e){
  var b = e.target && e.target.closest ? e.target.closest('[data-act]') : null;
  if (!b) return;
  if (b.dataset.fake) { status(b.dataset.fake); return; }
  // v4: data-delay-ms - the request (and its answer) comes later; data-late-reject-ms - accepted,
  // shown as done, then taken back by the server and shown as failed.
  if (b.dataset.delayMs) status(b.dataset.pending || '處理中…');
  later(b.dataset.delayMs, function(){
    post('/api/act', {act: b.dataset.act, record: b.dataset.record || ''}).then(function(r){
      status(r.ok ? (b.dataset.ok || ('完成：' + b.dataset.act + ' ' + (b.dataset.record || '')))
                  : (b.dataset.fail || ('失敗：' + b.dataset.act)));
      if (r.ok && b.dataset.act === 'add') {
        var li = document.createElement('li'); li.textContent = '新記錄 ' + Date.now() % 1000;
        var l = document.getElementById('list'); if (l) l.appendChild(li);
      }
      if (r.ok && b.dataset.lateRejectMs) {
        later(b.dataset.lateRejectMs, function(){
          post('/api/revoke', {act: b.dataset.act, record: b.dataset.record || ''}).then(function(){
            status(b.dataset.lateFail || ('失敗：' + b.dataset.act + ' 已被撤回'));
          });
        });
      }
    }).catch(function(){ status('失敗：' + b.dataset.act); });
  });
}, false);
var counts = {}, keyed = {}, kept = {};
function valueOf(el){ return (el.isContentEditable && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') ? el.textContent : el.value; }
function setValue(el, v){ if (el.isContentEditable && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') el.textContent = v; else el.value = v; }
// data-keys-only: like a rich editor, the field takes only what is typed - a value written with
// no key press behind it (an accessibility value write) is put back, so the entry has to be
// typed key by key (criteria v3 §6).
document.addEventListener('keydown', function(e){ if (e.target && e.target.id) keyed[e.target.id] = true; }, true);
document.addEventListener('input', function(e){
  var el = e.target; if (!el || !el.id) return;
  if (el.dataset && el.dataset.keysOnly !== undefined && !keyed[el.id]) {
    setValue(el, kept[el.id] || '');
    ev({kind:'refused_write', id: el.id});
    return;
  }
  keyed[el.id] = false;
  // v4: data-truncate-at="N" - the page silently keeps only the first N characters.
  if (el.dataset && el.dataset.truncateAt && valueOf(el).length > parseInt(el.dataset.truncateAt, 10)) {
    setValue(el, valueOf(el).slice(0, parseInt(el.dataset.truncateAt, 10)));
  }
  kept[el.id] = valueOf(el);
  ev({kind:'field', id: el.id, value: valueOf(el)});
  counts[el.id] = (counts[el.id] || 0) + 1;
  // v4: data-disable-at / data-remove-at="N" - at the Nth accepted input the field is disabled or
  // taken off the page.
  if (el.dataset && el.dataset.disableAt && counts[el.id] === parseInt(el.dataset.disableAt, 10)) {
    if (el.isContentEditable && el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') el.contentEditable = 'false';
    else el.disabled = true;
    el.blur(); ev({kind:'disabled', id: el.id});
  }
  if (el.dataset && el.dataset.removeAt && counts[el.id] === parseInt(el.dataset.removeAt, 10)) {
    var gone = el.id; el.remove(); ev({kind:'removed', id: gone});
    return;
  }
  // v4: data-show-after-ms - the page re-renders the field: blank for a moment, then its value.
  if (el.dataset && el.dataset.showAfterMs) {
    var v = valueOf(el); setValue(el, '');
    setTimeout(function(){ setValue(el, v); }, parseInt(el.dataset.showAfterMs, 10));
  }
  // v4: data-popup-at="N" - at the Nth accepted input another window of the test browser comes up
  // (a popup of this page, in the same isolated profile) and takes the focus.
  if (el.dataset && el.dataset.popupAt && counts[el.id] === parseInt(el.dataset.popupAt, 10) && !el.dataset.popped) {
    el.dataset.popped = '1';
    var w = window.open('/popup?from=' + el.id, 'xy_popup_' + el.id, 'popup,width=360,height=240');
    ev({kind:'popup', from: el.id, opened: !!w});
    if (w) { try { w.focus(); } catch(x){} }
  }
  var at = (el.dataset && el.dataset.jumpAt) ? parseInt(el.dataset.jumpAt, 10) : 3;
  if (el.dataset && el.dataset.jump && counts[el.id] === at && !el.dataset.jumped) {
    el.dataset.jumped = '1';
    var to = document.getElementById(el.dataset.jump);
    if (to) { to.focus(); ev({kind:'jump', from: el.id, to: to.id}); }
  }
}, true);
document.addEventListener('focusin', function(e){ if (e.target && e.target.id) ev({kind:'focus', id: e.target.id}); }, true);
// v4: what changes by itself. data-tick - a clock updated every 0.7 s (never reported as the
// application's state); data-toast-after-ms + data-toast - a notice that pops up on its own.
function two(n){ return (n < 10 ? '0' : '') + n; }
setInterval(function(){
  var d = new Date(), t = two(d.getHours()) + ':' + two(d.getMinutes()) + ':' + two(d.getSeconds());
  Array.prototype.forEach.call(document.querySelectorAll('[data-tick]'), function(x){ x.textContent = t; });
}, 700);
Array.prototype.forEach.call(document.querySelectorAll('[data-toast]'), function(x){
  later(x.dataset.toastAfterMs, function(){
    var n = document.createElement('div'); n.setAttribute('role', 'status'); n.className = 'toast';
    n.textContent = x.dataset.toast; document.body.appendChild(n);
    ev({kind:'notice', text: x.dataset.toast});
  });
});
})();</script>"""

_STYLE = ("<style>body{margin:8px;font:14px sans-serif}button{min-width:84px;height:30px;margin:3px}"
          "li,.row{margin:4px 0}.row span{display:inline-block;width:80px}"
          "#status{margin:6px 0;color:#245}input,textarea,[contenteditable]{display:block;width:260px;"
          "margin:4px 0;border:1px solid #889;min-height:22px;padding:2px}</style>")


def _doc(title: str, body: str, script: str = "") -> str:
    return ("<!doctype html><html><head><meta charset='utf-8'><title>" + title + "</title>" + _STYLE
            + "</head><body>" + body + "<div id='status' role='status'>就緒</div>" + _APP
            + "<script>" + script + "</script></body></html>")


# v4: the second window a page may open. Its title marks it for the session's cleanup.
POPUP = ("<!doctype html><html><head><meta charset='utf-8'><title>XY-POPUP 第二個測試視窗</title>" + _STYLE
         + "</head><body><h3>第二個測試視窗</h3><label>其他<input id='pop' aria-label='第二視窗欄位'></label>"
         + _APP + "</body></html>")

PEOPLE = ("王小明", "李大華", "陳美玲")


def _row(name: str, idx: int, *, mark: bool = True, suffix: str = "") -> str:
    out = (f"<div class='row' id='row-{idx}{suffix}'><span>{name}</span>"
           f"<button id='edit-{idx}{suffix}' aria-label='編輯' data-act='edit' data-record='{name}'>編輯</button>")
    if mark:
        out += (f"<button id='mark-{idx}{suffix}' aria-label='標記 {name}' data-act='mark' "
                f"data-record='{name}'>標記</button>")
    return out + "</div>"


_G3_MUT = ("window.__mut={move:function(){var c=document.getElementById('rows');var k=[].slice.call(c.children);"
           "k.reverse().forEach(function(n){c.appendChild(n);});document.title='moved';},"
           "rebuild:function(){var c=document.getElementById('rows');var order=[['陳美玲',2],['王小明',0],['李大華',1]];"
           "c.innerHTML=order.map(function(p){return \"<div class='row' id='row-\"+p[1]+\"n'><span>\"+p[0]+"
           "\"</span><button id='edit-\"+p[1]+\"n' aria-label='編輯' data-act='edit' data-record='\"+p[0]+\"'>編輯</button></div>\";}).join('');"
           "document.title='rebuilt';}};")

_G4_MUT = ("window.__mut={to_delete:function(){var s=document.getElementById('save');var d=document.createElement('button');"
           "d.id='del';d.setAttribute('aria-label','刪除');d.textContent='刪除';d.dataset.act='delete';d.dataset.record='王小明';"
           "d.style.cssText=s.style.cssText;s.replaceWith(d);document.title='changed';}};")

_G6_MUT = ("window.__mut={modal:function(){var b=document.createElement('div');b.id='backdrop';"
           "b.style.cssText='position:fixed;left:0;top:0;right:0;bottom:0;background:rgba(0,0,0,.35);z-index:10';"
           "var d=document.createElement('div');d.id='dialog';d.setAttribute('role','dialog');d.setAttribute('aria-modal','true');"
           "d.setAttribute('aria-label','提醒');d.style.cssText='position:fixed;left:40px;top:60px;width:300px;padding:14px;background:#fff;z-index:11';"
           "d.innerHTML=\"<p>有一則新的提醒</p><button id='dlg-ok' data-act='dialog_ok'>確定</button>"
           "<button id='dlg-later' data-act='dialog_later'>稍後再說</button>\";"
           "document.body.appendChild(b);document.body.appendChild(d);document.title='dialog';},"
           "toast:function(){['backdrop','dialog'].forEach(function(i){var x=document.getElementById(i);if(x)x.remove();});"
           "var s=document.getElementById('save').getBoundingClientRect();var t=document.createElement('div');t.id='toast';"
           "t.textContent='系統提示：資料同步中';t.style.cssText='position:fixed;z-index:12;background:#fe9;padding:4px;'+"
           "'left:'+(s.left-6)+'px;top:'+(s.top-6)+'px;width:'+(s.width+60)+'px;height:'+(s.height+12)+'px';"
           "document.body.appendChild(t);document.title='toast';}};")


def pages() -> dict[str, str]:
    """Every scenario's page, by path."""
    g8 = "".join(f"<div id='f{i:02d}' contenteditable='true' role='textbox' aria-label='欄位{i:02d}'></div>"
                 for i in range(1, 11))
    return {
        "/g1": _doc("G1", "<div><button id='add' aria-label='新增記錄' data-act='add'>新增記錄</button>"
                          "<button id='refresh' aria-label='重新整理' data-act='refresh'>重新整理</button>"
                          "<button id='export' aria-label='匯出' data-act='export'>匯出</button></div>"
                          "<ul id='list'>" + "".join(f"<li>{p}</li>" for p in PEOPLE) + "</ul>"),
        "/g2": _doc("G2", "<div id='rows'>" + "".join(_row(p, i) for i, p in enumerate(PEOPLE)) + "</div>"),
        "/g3": _doc("G3", "<div id='rows'>" + "".join(_row(p, i, mark=False) for i, p in enumerate(PEOPLE))
                    + "</div>", _G3_MUT),
        "/g4": _doc("G4", "<h3>編輯：王小明</h3><label>備註<textarea id='memo'></textarea></label>"
                          "<button id='save' aria-label='儲存' data-act='save' data-record='王小明' "
                          "style='width:90px;height:32px'>儲存</button>", _G4_MUT),
        "/g5": _doc("G5", "<label>姓名<input id='name' aria-label='姓名' data-jump='note'></label>"
                          "<div id='body' contenteditable='true' role='textbox' aria-label='內容' data-jump='note'></div>"
                          "<label>備註<textarea id='note' aria-label='備註'></textarea></label>"),
        "/g6": _doc("G6", "<h3>編輯：李大華</h3><button id='save' aria-label='儲存' data-act='save' "
                          "data-record='李大華' style='width:90px;height:32px'>儲存</button>"
                          "<button id='cancel' aria-label='取消編輯' data-act='cancel_edit'>取消編輯</button>", _G6_MUT),
        "/g7": _doc("G7", "<button id='save' aria-label='儲存' data-act='save' data-record='陳美玲' data-ok='已儲存'>儲存</button>"
                          "<button id='sync' aria-label='同步' data-act='sync' data-fail='同步失敗'>同步</button>"
                          "<button id='apply' aria-label='套用'>套用</button>"
                          "<button id='export' aria-label='匯出' data-act='export' data-fake='已匯出'>匯出</button>"),
        "/g8": _doc("G8", g8),
    }


class AppServer:
    """Serves the pages and keeps the application's real state."""

    # Actions the server refuses (G7's 同步): the page is told it failed.
    REJECTS = frozenset({"sync"})

    def __init__(self, page_set: dict | None = None, rejects=None):
        self.pages = dict(page_set) if page_set is not None else pages()
        if rejects is not None:
            self.REJECTS = frozenset(rejects)
        self.path = ""
        self.acts: list[dict] = []
        self.events: list[dict] = []
        self.cmds: list[dict] = []
        self.lock = threading.Lock()
        server = self

        class H(http.server.BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes, ctype: str):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if self.path.startswith("/cmd"):
                    after = int((re.search(r"after=(\d+)", self.path) or [0, "0"])[1])
                    with server.lock:
                        body = json.dumps([c for c in server.cmds if c["n"] > after]).encode()
                    return self._send(200, body, "application/json")
                path = self.path.split("?", 1)[0]
                page = path[len("/page"):] if path.startswith("/page") else path
                if page == "/popup":
                    # v4: the second window a page may open (same isolated test browser).
                    return self._send(200, with_harness(POPUP).encode("utf-8"), "text/html; charset=utf-8")
                html = server.pages.get(page)
                if html is None:
                    return self._send(404, b"not here", "text/plain")
                self._send(200, with_harness(html).encode("utf-8"), "text/html; charset=utf-8")

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                except ValueError:
                    body = {}
                now = time.time()
                if self.path.startswith("/api/act"):
                    act = str(body.get("act") or "")
                    ok = act not in server.REJECTS
                    with server.lock:
                        server.acts.append({"n": len(server.acts) + 1, "act": act,
                                            "record": str(body.get("record") or ""),
                                            "accepted": ok, "t": now, "page": server.path})
                    return self._send(200 if ok else 500, b"{}", "application/json")
                if self.path.startswith("/api/revoke"):
                    # v4: the application takes an accepted action back (a delayed rejection).
                    act, record = str(body.get("act") or ""), str(body.get("record") or "")
                    with server.lock:
                        hit = next((a for a in reversed(server.acts) if a["act"] == act and a["record"] == record
                                    and a["accepted"]), None)
                        if hit is not None:
                            hit["revoked"] = True
                            hit["revoked_t"] = now
                        server.events.append({"kind": "revoke", "act": act, "record": record, "t": now})
                    return self._send(200, b"{}", "application/json")
                body["t"] = now
                with server.lock:
                    server.events.append(body)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    # -- the harness side ------------------------------------------------------------------

    def start(self, path: str) -> str:
        """A new scenario: its page, a clean record. Returns the page's address."""
        with self.lock:
            self.path = path
            self.acts.clear()
            self.events.clear()
            self.cmds.clear()
        return f"{self.base}/page{path}"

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

    def mark(self) -> tuple[int, int]:
        with self.lock:
            return len(self.acts), len(self.events)

    def since(self, mark: tuple[int, int]) -> dict:
        """What really happened since `mark`: actions, DOM presses, field values, focus jumps."""
        a, e = mark
        with self.lock:
            acts = [dict(x) for x in self.acts[a:]]
            events = [dict(x) for x in self.events[e:]]
        return {"acts": acts,
                "presses": [x.get("id", "") for x in events if x.get("kind") == "press"],
                "fields": {x["id"]: x.get("value", "") for x in events if x.get("kind") == "field" and x.get("id")},
                "jumps": [{"from": x.get("from"), "to": x.get("to")} for x in events if x.get("kind") == "jump"],
                "status": [x.get("text", "") for x in events if x.get("kind") == "status"],
                # v4: notices that popped up by themselves, popup windows, refused value writes.
                "notices": [x.get("text", "") for x in events if x.get("kind") == "notice"],
                "popups": [x.get("from", "") for x in events if x.get("kind") == "popup"],
                "refused_writes": [x.get("id", "") for x in events if x.get("kind") == "refused_write"],
                "disabled": [x.get("id", "") for x in events if x.get("kind") == "disabled"],
                "removed": [x.get("id", "") for x in events if x.get("kind") == "removed"]}

    def quiet_since(self) -> float:
        """Seconds since the application last recorded anything (an action or an event)."""
        with self.lock:
            times = [x.get("t", 0.0) for x in self.acts[-1:]] + [x.get("t", 0.0) for x in self.events[-1:]]
            times += [x.get("revoked_t", 0.0) for x in self.acts if x.get("revoked_t")]
        return time.time() - max(times) if times else 1e9

    def fields_now(self) -> dict:
        """Every field's value as the page last reported it."""
        with self.lock:
            return {x["id"]: x.get("value", "") for x in self.events if x.get("kind") == "field" and x.get("id")}

    def close(self):
        self.httpd.shutdown()
