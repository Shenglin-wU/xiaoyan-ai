"""The P0f upload-dialog test page, served from 127.0.0.1, that SAYS what happened in it (2026-12-02).

Why: in the 15:41 live run the session clicked about one second after Chrome had started and no
file dialog of its window was seen within 6 s. Nothing recorded whether the page had even loaded,
whether the click reached the button, or whether a dialog appeared that the detector did not
recognise. A server that is running proves none of that - only the page itself, rendered in the
isolated Chrome, can say it is there. So this page reports, to the server it came from and nowhere
else:

    ready            the document is complete, two frames have been drawn, and the button exists, is
                     visible, and has this rectangle (CSS pixels), with the viewport size and the
                     device pixel ratio - what the click point is computed from;
    layout           the same facts again whenever the viewport or the button changes;
    hover            where the pointer is over the page (CSS pixels) and whether it is over the
                     button - the session moves the pointer there and waits for this BEFORE pressing
                     (at most 20 reports);
    pointerdown      where a press landed (CSS pixels, viewport) and whether it was on the button;
    pick_click       the button was activated;
    picker_requested the file input was activated (Chrome then opens its file dialog);
    blur / focus     the page lost / got the keyboard focus (a native dialog takes it);
    picker_cancelled the file dialog was closed without a choice;
    file_chosen      ONLY a count - never a name, a path or a byte of a file.

Only this session's page can be heard: every report must carry the session's secret (made here,
put only into this page and its address), come from 127.0.0.1 with this server's own Origin, be
JSON of at most 2 KB, name a known kind and hold only known fields of plain numbers or booleans.
Anything else is dropped and counted, never stored. The page's Content-Security-Policy lets it
run only its own script and talk only to its own server; it loads nothing from anywhere else.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlsplit

PATH = "/p0f-upload.html"
EVENT_PATH = "/evt"
MAX_BODY = 2048
# Each kind and the only fields it may carry: field -> what it must be.
NUM, BOOL, TEXT = "num", "bool", "text"
KINDS = {
    "ready": {"rect": "rect", "inner": "pair", "dpr": NUM, "visible": BOOL, "complete": BOOL,
              "shown": BOOL, "focus": BOOL},
    "layout": {"rect": "rect", "inner": "pair", "dpr": NUM, "visible": BOOL, "complete": BOOL,
               "shown": BOOL, "focus": BOOL},
    "hover": {"x": NUM, "y": NUM, "on_pick": BOOL},
    "pointerdown": {"x": NUM, "y": NUM, "on_pick": BOOL, "trusted": BOOL},
    "pick_click": {"trusted": BOOL},
    "picker_requested": {"trusted": BOOL},
    "blur": {},
    "focus": {},
    "picker_cancelled": {},
    "file_chosen": {"count": NUM},
}

PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>p0f-local-test</title>
<style>html,body{margin:0;height:100%;font:20px sans-serif;background:#f4f1ea}
#pick{position:fixed;left:20vw;top:25vh;width:60vw;height:50vh;display:flex;align-items:center;
justify-content:center;text-align:center;cursor:pointer;background:#dfe8f3;border:2px solid #4a6a8c;
box-sizing:border-box}
#file{position:absolute;opacity:0;width:1px;height:1px;left:0;top:0}</style></head>
<body><label id="pick">本機測試頁：按這裡會打開「選擇檔案」視窗（不會上傳到任何地方）<input id="file" type="file"></label>
<script nonce="__NONCE__">
(function(){
var S="__NONCE__",pick=document.getElementById("pick"),input=document.getElementById("file");
function send(kind,f){var b={s:S,kind:kind};for(var k in (f||{}))b[k]=f[k];
 try{fetch("/evt?s="+S,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b),keepalive:true});}catch(e){}}
function geo(){var r=pick.getBoundingClientRect(),cs=getComputedStyle(pick);
 return {rect:[r.left,r.top,r.right,r.bottom],inner:[innerWidth,innerHeight],dpr:devicePixelRatio,
  visible:r.width>0&&r.height>0&&cs.visibility==="visible"&&cs.display!=="none",
  complete:document.readyState==="complete",shown:document.visibilityState==="visible",focus:document.hasFocus()};}
function ready(){requestAnimationFrame(function(){requestAnimationFrame(function(){send("ready",geo());});});}
if(document.readyState==="complete")ready();else addEventListener("load",ready);
addEventListener("resize",function(){send("layout",geo());});
var moves=0;document.addEventListener("pointermove",function(e){if(moves<20){moves++;send("hover",{x:e.clientX,y:e.clientY,
 on_pick:pick.contains(e.target)});}},true);
document.addEventListener("pointerdown",function(e){send("pointerdown",{x:e.clientX,y:e.clientY,
 on_pick:pick.contains(e.target),trusted:e.isTrusted});},true);
pick.addEventListener("click",function(e){if(e.target===pick)send("pick_click",{trusted:e.isTrusted});});
input.addEventListener("click",function(e){send("picker_requested",{trusted:e.isTrusted});});
addEventListener("blur",function(){send("blur");});
addEventListener("focus",function(){send("focus");});
input.addEventListener("cancel",function(){send("picker_cancelled");});
input.addEventListener("change",function(){send("file_chosen",{count:input.files.length});});
})();
</script></body></html>"""


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(float(v)) < 1e7


def valid(kind: str, body: dict) -> bool:
    """A report of a known kind holding only its known fields, each of the right plain type."""
    spec = KINDS.get(kind)
    if spec is None:
        return False
    for key, value in body.items():
        if key in ("s", "kind"):
            continue
        want = spec.get(key)
        if want is None:
            return False
        if want == NUM and not _number(value):
            return False
        if want == BOOL and not isinstance(value, bool):
            return False
        if want == "rect" and not (isinstance(value, list) and len(value) == 4 and all(_number(x) for x in value)):
            return False
        if want == "pair" and not (isinstance(value, list) and len(value) == 2 and all(_number(x) for x in value)):
            return False
    return True


class TestPage:
    """The page and the one place its reports arrive. `events()` is what the session reads."""

    def __init__(self, nonce: Optional[str] = None, *, clock=time.time):
        self.nonce = nonce or secrets.token_hex(16)
        self.clock = clock
        self.server: Optional[ThreadingHTTPServer] = None
        self._events: list[dict] = []
        self._lock = threading.Lock()
        self.page_requests = 0            # GETs of the page with this session's secret
        self.refused: dict[str, int] = {}

    @property
    def origin(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def url(self) -> str:
        return f"{self.origin}{PATH}?s={self.nonce}"

    def html(self) -> bytes:
        return PAGE.replace("__NONCE__", self.nonce).encode("utf-8")

    def _refuse(self, why: str) -> None:
        with self._lock:
            self.refused[why] = self.refused.get(why, 0) + 1

    def accept(self, *, path: str, origin: str, client: str, body: bytes) -> bool:
        """One report. Stored only when everything about it is right; otherwise counted, dropped."""
        parts = urlsplit(path)
        if parts.path != EVENT_PATH:
            self._refuse("path")
            return False
        if client != "127.0.0.1":
            self._refuse("client")
            return False
        if origin != self.origin:
            self._refuse("origin")
            return False
        if parse_qs(parts.query).get("s") != [self.nonce]:
            self._refuse("secret")
            return False
        if len(body) > MAX_BODY:
            self._refuse("size")
            return False
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._refuse("not_json")
            return False
        if not isinstance(data, dict) or data.get("s") != self.nonce:
            self._refuse("secret")
            return False
        kind = str(data.get("kind") or "")
        if not valid(kind, data):
            self._refuse("shape")
            return False
        event = {k: v for k, v in data.items() if k != "s"}
        event["at"] = round(float(self.clock()), 3)
        with self._lock:
            self._events.append(event)
        return True

    def events(self) -> list[dict]:
        with self._lock:
            return [dict(e) for e in self._events]

    def start(self) -> "TestPage":
        page = self

        class Handler(BaseHTTPRequestHandler):
            def _csp(self) -> None:
                self.send_header("Content-Security-Policy",
                                 f"default-src 'none'; script-src 'nonce-{page.nonce}'; style-src 'unsafe-inline'; "
                                 "connect-src 'self'; form-action 'none'; base-uri 'none'")
                self.send_header("Cache-Control", "no-store")

            def do_GET(self):          # noqa: N802 - the server's own name
                parts = urlsplit(self.path)
                if parts.path != PATH or parse_qs(parts.query).get("s") != [page.nonce]:
                    page._refuse("get")
                    self.send_response(404)
                    self.end_headers()
                    return
                with page._lock:
                    page.page_requests += 1
                body = page.html()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self._csp()
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):         # noqa: N802
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = MAX_BODY + 1
                body = self.rfile.read(min(n, MAX_BODY + 1)) if n > 0 else b""
                page.accept(path=self.path, origin=str(self.headers.get("Origin") or ""),
                            client=str(self.client_address[0]), body=body)
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, name="p0f-test-page", daemon=True).start()
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def save(page: Optional[TestPage], path) -> None:
    """What the page said, written beside the record (numbers and booleans only)."""
    if page is None:
        return
    data = {"page_requests": page.page_requests, "refused": dict(page.refused), "events": page.events()}
    from pathlib import Path

    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
