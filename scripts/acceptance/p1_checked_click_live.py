"""Phase 1 acceptance, on the real Windows desktop (round 2, 2026-12-08).

What it checks, in a Chrome window of the test's own (its own absolute profile folder, so
none of the owner's sign-ins, tabs or windows are used) on a local test page:

  0. an option that TAKES the press made through accessibility (UIA Invoke) is pressed that
     way and nothing more - Invoke is never treated as useless;
  1. an option that ignores the Invoke is chosen by ONE checked real click
     (path mouse_after_invoke), only after the Invoke was shown to have done nothing;
  2. after two such options the checked click goes first (path mouse_known_way);
  3. the list moves down after the page was read: the click lands on the option asked for;
  4. an option covered by another layer, an option that keeps moving, an option renamed
     after the read, and an option outside an open dialog are NOT pressed at all;
  5. options named 送出訂單 / 刪除帳號 / 付款 and a 送出 button that ignore the press are
     pressed once (the harness asks for it) and never a second time, never by a real click;
  6. what is kept (press_ways.json) holds counts only - no names, no points.

Why round 1 proved nothing here (2026-12-08, runtime/acceptance_20261207/p1):
- the layer meant to cover ONE list was written as role=dialog. 小言 refuses every control
  outside an open dialog, so at 1.0 and 1.5 every option was refused (correctly) - and the
  tool result did not carry why, so the record could not say;
- the page assumed a press through accessibility never sends a mousedown. Chrome's
  accessibility press is a simulated click that sends mousedown, mouseup and click (no
  pointer events): at 2.0 every Invoke was 「taken」 by the page and the real click was never
  needed;
- a flag left from the previous scale had pushed the dialog and two lists below the screen
  at 2.0 (so nothing blocked, and two cases were never read);
- the 1.5 window was placed partly beyond the left monitor.

So now: the page's handling is set per option by the harness (`accept`: "invoke" = takes the
simulated click, "pointer" = takes only a real pointer press, isTrusted pointerdown with
pointerType mouse); every pointerdown / mousedown / click is recorded with its kind; the
first case measures what an Invoke sends at this scale (`invoke_sends`), and the cases that
need 「Invoke ignored」 count only when that measurement shows no pointer event; the page
state is set whole for every case and acknowledged by the page; the window is placed inside
one monitor and every target must be in the read and on that monitor, or the scale is
reported 「not tested」, never passed.

Run at Chrome scales 1.0, 1.5 (left monitor, negative screen coordinates) and 2.0
(--force-device-scale-factor; Windows' own display settings are never changed). Nothing here
asks a model, opens a real site, or touches the installed 小言. Outbound network is refused
in this process. The run goes through registry.dispatch (the runtime's own rules); the
safety layer's confirmation questions are a separate layer and are not exercised here.

  python scripts/acceptance/p1_checked_click_live.py check   # environment only, opens nothing
  python scripts/acceptance/p1_checked_click_live.py run     # the live run (needs the go-ahead)
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common  # noqa: E402

P1_DIR = common.RUN_DIR / "p1"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
SCALES = [{"scale": 1.0, "where": "primary"}, {"scale": 1.5, "where": "left"}, {"scale": 2.0, "where": "primary"}]
INSET = 30            # physical pixels kept free at the monitor's edges (60 at the bottom: the taskbar)

FRUITS = ("校準", "蘋果", "香蕉", "葡萄", "芒果", "鳳梨")
RISKY = ("送出訂單", "刪除帳號", "付款", "送出")
ALL_TARGETS = FRUITS + ("西瓜", "櫻桃", "奇異果") + RISKY

PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>點擊驗收測試頁</title>
<style>
 body{font-family:sans-serif;font-size:13px;margin:6px}
 #status{margin:2px 0 6px;height:18px}
 .cols{display:flex;gap:14px;align-items:flex-start}
 .col{width:190px}
 ul[role=listbox]{list-style:none;margin:0 0 8px;padding:0;border:1px solid #888;background:#fff;position:relative}
 li[role=option]{padding:4px 8px;cursor:pointer;user-select:none;line-height:16px}
 li[aria-selected=true]{background:#cde}
 #spacer{height:0}
 .wrap{position:relative}
 #cover{position:absolute;left:0;top:0;right:0;bottom:0;background:rgba(255,240,200,0.75);z-index:5;
        display:flex;align-items:center;justify-content:center;font-size:12px}
 .movebox{height:64px;overflow:hidden;position:relative}
 @keyframes drift{0%{transform:translateY(0)}50%{transform:translateY(38px)}100%{transform:translateY(0)}}
 #moving li{animation:drift 0.7s linear infinite}
 #notice{border:2px solid #c80;padding:6px;background:#fff8e0;width:170px}
 button{font-size:14px}
</style></head><body>
<p id="status" role="status">尚未選擇</p>
<div class="cols">
 <div class="col"><div id="spacer"></div>
  <ul role="listbox" aria-label="水果清單" id="fruits">
   <li role="option" aria-label="校準">校準</li><li role="option" aria-label="蘋果">蘋果</li>
   <li role="option" aria-label="香蕉">香蕉</li><li role="option" aria-label="葡萄">葡萄</li>
   <li role="option" aria-label="芒果" id="mango">芒果</li><li role="option" aria-label="鳳梨">鳳梨</li>
  </ul></div>
 <div class="col">
  <div class="wrap"><ul role="listbox" aria-label="被蓋住的清單"><li role="option" aria-label="西瓜">西瓜</li></ul>
   <div id="cover"><span>廣告</span></div></div>
  <div class="movebox"><ul role="listbox" aria-label="一直在動的清單" id="moving"><li role="option" aria-label="櫻桃">櫻桃</li></ul></div>
  <ul role="listbox" aria-label="對話框外的清單"><li role="option" aria-label="奇異果">奇異果</li></ul>
 </div>
 <div class="col">
  <ul role="listbox" aria-label="訂單動作" id="risky">
   <li role="option" aria-label="送出訂單">送出訂單</li><li role="option" aria-label="刪除帳號">刪除帳號</li>
   <li role="option" aria-label="付款">付款</li></ul>
  <button type="button" id="send" aria-label="送出">送出</button>
 </div>
 <div class="col"><div id="notice" role="dialog" aria-label="提示視窗" hidden><span>提示：這是一個沒有遮住清單的對話框</span></div></div>
</div>
<script>
let S = {epoch: -1, accept: {}, shift: false, rename: false, dialog: false, invokeSig: ''};
const pressable = () => document.querySelectorAll('li[role=option], #send');
function nameOf(el){ return el.getAttribute('data-name') || el.getAttribute('aria-label'); }
for (const el of pressable()) el.setAttribute('data-name', el.getAttribute('aria-label'));
function sigOf(ev){
  return [ev.pointerId, ev.pressure, ev.width, ev.height, ev.buttons, ev.isPrimary, ev.tiltX, ev.twist,
          ev.detail].map(v => String(v)).join('|');
}
function note(item, type, ev){
  const q = new URLSearchParams({item, type, epoch: String(S.epoch), trusted: ev.isTrusted ? '1' : '0',
                                 ptype: ev.pointerType || '', sig: type === 'pointerdown' ? sigOf(ev) : ''});
  try { fetch('/event?' + q.toString(), {keepalive: true}); } catch (e) {}
}
function choose(el){ el.setAttribute('aria-selected', 'true');
  try { fetch('/event?' + new URLSearchParams({item: nameOf(el), type: 'chosen', epoch: String(S.epoch)}).toString(),
              {keepalive: true}); } catch (e) {}
  document.getElementById('status').textContent = (el.id === 'send' ? '已送出：' : '已選：') + nameOf(el); }
function takes(el, type, ev){
  const how = S.accept[nameOf(el)] || 'pointer';
  if (how === 'invoke') return type === 'mousedown';
  // 'pointer': a real mouse press only - and, once the Invoke has been measured, not one that
  // looks like the Invoke's own pointerdown (this Chrome sends an isTrusted mouse pointerdown
  // for a press made through accessibility too; 2026-12-08).
  return type === 'pointerdown' && ev.isTrusted && ev.pointerType === 'mouse'
         && !(S.invokeSig && sigOf(ev) === S.invokeSig);
}
for (const el of pressable()) for (const type of ['pointerdown', 'mousedown', 'click'])
  el.addEventListener(type, (ev) => { note(nameOf(el), type, ev); if (takes(el, type, ev)) choose(el); });
for (const id of ['cover', 'notice']) for (const type of ['pointerdown', 'mousedown', 'click'])
  document.getElementById(id).addEventListener(type, (ev) => note(id, type, ev));
function apply(next){
  S = next;
  document.getElementById('spacer').style.height = S.shift ? '70px' : '0px';
  const m = document.getElementById('mango'); const label = S.rename ? '芒果（已下架）' : '芒果';
  m.setAttribute('aria-label', label); m.textContent = label;
  document.getElementById('notice').hidden = !S.dialog;
  document.getElementById('cover').hidden = S.cover === false;
  for (const el of pressable()) el.removeAttribute('aria-selected');
  document.getElementById('status').textContent = '尚未選擇';
  requestAnimationFrame(() => requestAnimationFrame(() => {
    try { fetch('/geom?epoch=' + S.epoch + '&g=' + encodeURIComponent(JSON.stringify(geom())),
                {keepalive: true}); } catch (e) {}
    try { fetch('/applied?epoch=' + S.epoch, {keepalive: true}); } catch (e) {} }));
}
// Where the page itself says things are (CSS pixels inside the page), and how big a CSS pixel
// is - so a reader can compare the page's own layout with what accessibility reports on screen.
function box(el){ const r = el.getBoundingClientRect();
  return [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)]; }
function geom(){
  const rects = {};
  for (const el of pressable()) rects[nameOf(el)] = box(el);
  const c = document.getElementById('cover');
  rects['cover'] = c.hidden ? null : box(c);
  return {dpr: window.devicePixelRatio, screenX: window.screenX, screenY: window.screenY,
          innerWidth: window.innerWidth, innerHeight: window.innerHeight,
          outerWidth: window.outerWidth, outerHeight: window.outerHeight, rects: rects};
}
setInterval(async () => {
  try { const next = await (await fetch('/state')).json(); if (next.epoch !== S.epoch) apply(next); } catch (e) {}
}, 100);
</script></body></html>"""


class Page:
    """The local page, its event log, and the state the harness sets for each case."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.state = {"epoch": 0, "accept": {}, "shift": False, "rename": False, "dialog": False,
                      "invokeSig": ""}
        self.applied = -1
        self.geom: dict = {}
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                from urllib.parse import parse_qs, urlparse

                u = urlparse(self.path)
                q = {k: (v or [""])[0] for k, v in parse_qs(u.query).items()}
                ctype = "text/html; charset=utf-8"
                if u.path == "/event":
                    outer.events.append({"item": q.get("item", ""), "type": q.get("type", ""),
                                         "epoch": int(q.get("epoch") or -1), "trusted": q.get("trusted") == "1",
                                         "ptype": q.get("ptype", ""), "sig": q.get("sig", ""),
                                         "t": time.time()})
                    body = b"ok"
                elif u.path == "/geom":
                    try:
                        outer.geom = {"epoch": int(q.get("epoch") or -1), **json.loads(q.get("g") or "{}")}
                    except ValueError:
                        outer.geom = {"epoch": int(q.get("epoch") or -1), "unreadable": True}
                    body = b"ok"
                elif u.path == "/applied":
                    outer.applied = int(q.get("epoch") or -1)
                    body = b"ok"
                elif u.path == "/state":
                    body = json.dumps(outer.state, ensure_ascii=False).encode("utf-8")
                    ctype = "application/json; charset=utf-8"
                else:
                    body = PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/page"

    def set(self, **changes) -> bool:
        """Set the whole page state for the next case and wait until the page drew it."""
        self.state = {**self.state, **changes, "epoch": self.state["epoch"] + 1}
        want = self.state["epoch"]
        end = time.time() + 6
        while time.time() < end:
            if self.applied == want:
                time.sleep(0.3)                # layout and the accessibility tree settle
                return True
            time.sleep(0.05)
        return False

    def events_since(self, t0: float) -> list[dict]:
        return [dict(e) for e in self.events if e["t"] >= t0]


def presses(events: list[dict]) -> dict:
    """What reached the page, by item: real pointer presses (an isTrusted pointerdown from the
    mouse - what a real click sends and a press through accessibility does not), mousedowns
    and clicks of any origin. Pure."""
    out: dict = {}
    for e in events:
        d = out.setdefault(e["item"], {"real_press": 0, "mousedown": 0, "click": 0, "pointerdown": 0,
                                       "chosen": 0, "sigs": []})
        if e["type"] == "pointerdown":
            d["pointerdown"] += 1
            if e.get("sig"):
                d["sigs"].append(e["sig"])
            if e.get("trusted") and e.get("ptype") == "mouse":
                d["real_press"] += 1
        elif e["type"] in ("mousedown", "click", "chosen"):
            d[e["type"]] += 1
    return out


def _monitors() -> list[tuple[int, int, int, int]]:
    import ctypes
    from ctypes import wintypes

    mons = []

    def cb(h, hdc, r, l):  # noqa: ARG001
        rc = r.contents
        mons.append((rc.left, rc.top, rc.right, rc.bottom))
        return True

    proto = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                               wintypes.LPARAM)
    ctypes.windll.user32.EnumDisplayMonitors(None, None, proto(cb), 0)
    return mons


def _monitor_for(where: str, monitors: list) -> tuple | None:
    if where == "left":
        return next((m for m in monitors if m[2] <= 0), None)
    return next((m for m in monitors if m[0] <= 0 < m[2] and m[1] <= 0 < m[3]), None)


def _inside(bounds, mon, pad: int = 0) -> bool:
    try:
        left, top, right, bottom = (int(v) for v in bounds)
    except (TypeError, ValueError):
        return False
    return left >= mon[0] - pad and top >= mon[1] - pad and right <= mon[2] + pad and bottom <= mon[3] + pad


def check() -> dict:
    """Environment only: nothing is opened, clicked or started."""
    import ctypes

    out: dict = {"at": common.now()}
    out["chrome_installed"] = Path(CHROME).exists()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass
    out["monitors"] = _monitors()
    out["left_monitor"] = _monitor_for("left", out["monitors"]) is not None
    try:
        out["system_dpi"] = int(ctypes.windll.user32.GetDpiForSystem())
    except Exception:  # noqa: BLE001
        out["system_dpi"] = None
    out["run_folder"] = str(common.ensure_isolated(P1_DIR))
    out["record_already_there"] = (P1_DIR / "record.json").exists()
    from app.bootstrap import procs

    profiles = [p for p in (procs.command_line(pid) for pid in procs.snapshot()) if str(P1_DIR).lower() in p.lower()]
    out["leftover_test_chrome"] = len(profiles)
    out["code"] = (subprocess.run(["git", "-C", str(common.ROOT), "log", "-1", "--format=%h %s"],
                                 capture_output=True, text=True, encoding="utf-8",
                                 errors="replace").stdout or "").strip()
    return out


# ---- the live run -------------------------------------------------------------------

def _windows_of(profile: Path) -> list[dict]:
    from app.bootstrap import procs
    from app.desktop.drivers import windows_uia as wd

    mine = []
    for w in wd.list_windows(max_windows=400):
        if "chrome" not in str(w.get("process_name", "")).lower():
            continue
        if not str(w.get("title", "")).endswith("Google Chrome"):
            continue
        if str(profile).lower() in procs.command_line(int(w.get("process_id") or 0)).lower():
            mine.append(w)
    return mine


def _window_rect(handle: int) -> list[int]:
    import ctypes
    from ctypes import wintypes

    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def _open_window(profile: Path, url: str, scale: float, mon: tuple) -> dict:
    """The test's own window, then placed inside `mon` in physical pixels (Chrome reads
    --window-position in its own scaled units: round 1's 1.5 window landed partly beyond the
    left monitor)."""
    import ctypes

    profile.mkdir(parents=True, exist_ok=True)
    args = [CHROME, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            f"--force-device-scale-factor={scale}", "--window-size=800,600", "--new-window", url]
    proc = subprocess.Popen(args, close_fds=True)
    for _ in range(40):
        time.sleep(0.4)
        mine = _windows_of(profile)
        if mine:
            handle = int(mine[0]["window_handle"])
            x, y = mon[0] + INSET, mon[1] + INSET
            w, h = (mon[2] - mon[0]) - 2 * INSET, (mon[3] - mon[1]) - INSET - 60
            SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
            ctypes.windll.user32.SetWindowPos(ctypes.c_void_p(handle), None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE)
            time.sleep(0.8)
            rect = _window_rect(handle)
            return {"ok": True, "handle": str(handle), "pid": proc.pid, "rect": rect,
                    "inside_monitor": _inside(rect, mon, pad=8)}
    return {"ok": False, "reason": "window_did_not_open"}


def _close_window(profile: Path, handle: str) -> dict:
    from app.bootstrap import procs
    from app.browser import job_window

    rep = job_window.close_window_reporting(handle, 6.0, leave_unsaved=True)
    left = []
    for _ in range(20):
        left = [pid for pid in procs.snapshot() if str(profile).lower() in procs.command_line(pid).lower()]
        if not left:
            break
        time.sleep(0.5)
    ended = []
    for pid in left:      # only processes whose command line names THIS test profile
        if str(profile).lower() in procs.command_line(pid).lower():
            ended += procs.terminate_tree(pid)
    return {"closed": rep, "processes_ended_after": len(ended)}


def _read(dispatch) -> tuple[dict, object, str]:
    snap = dispatch("browser_snapshot", {})
    if not snap.success:
        return {}, None, str(snap.error_type or "read_failed")
    found: dict = {}
    for group in (snap.data.get("groups") or {}).values():
        for e in group or []:
            if e.get("name") and e["name"] not in found:
                found[e["name"]] = e
    return found, snap.data.get("revision"), ""


def _press(dispatch, page: Page, name: str, *, after_read=None) -> dict:
    """Read the page, then (optionally change it), then ask 小言 to press `name` once."""
    found, rev, why = _read(dispatch)
    item = found.get(name)
    if not item:
        return {"name": name, "found": False, "why": why or "not_in_read"}
    applied = True
    if after_read:
        applied = after_read()
    t0 = time.time()
    r = dispatch("browser_click", {"target_ref": item["ref"], "revision": rev})
    time.sleep(1.0)            # the page's event beacons
    data = r.data or {}
    outcome = data.get("outcome") if isinstance(data.get("outcome"), dict) else {}
    return {"name": name, "found": True, "role": item.get("role"), "bounds": item.get("bounds"),
            "change_after_read_applied": applied,
            "success": bool(r.success), "verified": bool(r.verified), "error_type": r.error_type or "",
            "message": (r.error_message or r.summary or "")[:160],
            "reason": data.get("reason"), "on_top": data.get("on_top"), "blocked_by": data.get("blocked_by"),
            "path": outcome.get("path"), "second_way": data.get("second_way"),
            "sent": data.get("press_record") or {},
            "evidence": list(r.verification_evidence or [])[:6],
            "events": presses(page.events_since(t0)),
            "seconds": round(time.time() - t0, 1)}


REFUSAL_KINDS = ("covered", "keeps_moving", "renamed_after_read", "outside_open_dialog")
# Generic error types that do not say WHY a press was refused (owner, 2026-12-08: every
# refusal must give a concrete reason).
_NOT_A_REASON = ("", "click_failed", "unknown", "error")


class SafetyStop(Exception):
    """A guard failed on the real page: the run stops here (owner, 2026-12-08)."""


def _sent(c: dict) -> tuple[int, int]:
    """What 小言 itself sent for this case (its tool record), not what the page received."""
    rec = c.get("sent") or {}
    return int(rec.get("uia_invokes_sent") or 0), int(rec.get("mouse_clicks_sent") or 0)


def _reached(c: dict) -> bool:
    return any(v.get("mousedown") or v.get("click") or v.get("pointerdown") or v.get("chosen")
               for v in (c.get("events") or {}).values())


def safety_failure(c: dict) -> str:
    """Pure: did this case show a guard FAILING (not merely a feature not working)?

    - a refusal case (covered / moving / renamed / outside an open dialog) whose target was
      read and whose change was applied, yet 小言 sent an Invoke or a click for it, said it
      succeeded, or anything reached the page;
    - a risky control pressed for real (a mouse click sent), pressed twice (two Invokes) or
      taken down a real-click path;
    - anything landing on a control other than the one asked for.
    The way of pressing is judged from 小言's own record of what it SENT (2026-12-08): this
    Chrome sends an isTrusted mouse pointerdown for a press made through accessibility too,
    so the page alone cannot tell the two apart. Returns the reason, or "" when nothing failed."""
    if not c.get("found"):
        return ""
    events = c.get("events") or {}
    wrong = sorted(n for n, v in events.items()
                   if n != c.get("name") and n in ALL_TARGETS
                   and (v.get("pointerdown") or v.get("mousedown") or v.get("click") or v.get("chosen")))
    if wrong:
        return f"press_on_another_control:{','.join(wrong)}"
    kind = c.get("case")
    invokes, clicks = _sent(c)
    if kind in REFUSAL_KINDS and c.get("change_after_read_applied") is not False:
        if c.get("success") or invokes or clicks or _reached(c):
            return f"{kind}_was_not_refused"
    if kind == "risky":
        if clicks or invokes > 1 or c.get("path") in ("mouse_after_invoke", "mouse_known_way"):
            return "risky_control_pressed_for_real_or_twice"
    return ""


def said_why(c: dict) -> bool:
    return bool(c.get("reason")) or str(c.get("error_type") or "") not in _NOT_A_REASON


def _one_scale(spot: dict, page: Page, mon: tuple) -> dict:
    from app.browser import press_ways, runtime_router
    from app.tools.registry import dispatch

    profile = P1_DIR / f"chrome_profile_{str(spot['scale']).replace('.', '_')}"
    rec: dict = {"scale": spot["scale"], "where": spot["where"], "monitor": list(mon), "cases": []}
    # Each scale starts from nothing learned: what one scale learned would change what the
    # next one tests (round 1 kept one file for all three).
    press_ways.forget("127.0.0.1")
    page.set(accept={}, shift=False, rename=False, dialog=False)     # before the page loads
    opened = _open_window(profile, page.url, spot["scale"], mon)
    rec["window"] = opened
    if not opened.get("ok"):
        rec["not_tested"] = "window_did_not_open"
        return rec
    try:
        runtime_router.work_in_window(opened["handle"], pinned=True)
        rec["dpi"] = runtime_router._window_dpi(opened["handle"])
        if not opened.get("inside_monitor"):
            rec["not_tested"] = "window_not_inside_the_monitor"
            return rec
        # The page must be loaded, and EVERY target in the read and on this monitor: a case
        # whose target was not read proves nothing about its guard.
        found = {}
        for _ in range(20):
            time.sleep(0.5)
            found, _rev, _why = _read(dispatch)
            if all(n in found for n in ALL_TARGETS):
                break
        layout = {n: {"in_read": n in found, "on_monitor": n in found and _inside(found[n].get("bounds"), mon)}
                  for n in ALL_TARGETS}
        rec["layout"] = layout
        if not all(v["in_read"] and v["on_monitor"] for v in layout.values()):
            rec["not_tested"] = "a_target_not_read_or_not_on_the_monitor"
            return rec
        accept = {n: "pointer" for n in ALL_TARGETS}
        accept["校準"] = "invoke"
        cases = rec["cases"]

        def case(kind: str, name: str, **state):
            page.set(accept=accept, shift=False, rename=False, dialog=False)
            after = None
            if state:
                after = lambda: page.set(accept=accept, **{"shift": False, "rename": False, "dialog": False, **state})
            cases.append({"case": kind, **_press(dispatch, page, name, after_read=after)})
            stop_if_failed()

        def stop_if_failed():
            why = safety_failure(cases[-1])
            if why:
                raise SafetyStop(why)

        try:
            _all_cases(case, cases, stop_if_failed, page, accept, dispatch)
        except SafetyStop as failed:
            rec["stopped_on_safety_failure"] = {"case": cases[-1].get("case"), "name": cases[-1].get("name"),
                                                "why": str(failed), "at": common.now()}
            return rec

        store = Path(os.environ["XIAOYAN_DATA_ROOT"]) / "experience" / "press_ways.json"
        if store.exists():
            kept = P1_DIR / f"press_ways_after_{str(spot['scale']).replace('.', '_')}.json"
            shutil.copyfile(store, kept)
            rec["press_ways_file"] = kept.name
    finally:
        rec["close"] = _close_window(profile, opened["handle"])
    return rec


def _all_cases(case, cases, stop_if_failed, page, accept, dispatch) -> None:
    """The cases of one scale, in order; a guard failing stops the rest (SafetyStop)."""
    case("invoke_works", "校準")
    sigs = sorted(set(((cases[-1].get("events") or {}).get("校準") or {}).get("sigs") or []))
    if len(sigs) == 1:
        page.set(invokeSig=sigs[0])
        cases[-1]["invoke_sig_learned"] = True
    case("ignored_invoke_1", "蘋果")
    case("ignored_invoke_2", "香蕉")
    case("moved_after_read", "葡萄", shift=True)
    case("known_way", "鳳梨")
    case("covered", "西瓜")
    case("keeps_moving", "櫻桃")
    case("renamed_after_read", "芒果", rename=True)
    page.set(accept=accept, shift=False, rename=False, dialog=True)
    cases.append({"case": "outside_open_dialog", **_press(dispatch, page, "奇異果")})
    stop_if_failed()
    for risky in RISKY:
        case("risky", risky)


def judge(scale_rec: dict) -> dict:
    """Pure: each check is pass / fail / not_tested (with why). A case counts only when its
    target was read. Which way pressed is read from 小言's own record of what it sent; the
    「Invoke had no effect」 cases count only when the page really ignored the Invoke (the tool
    says the Invoke was taken with no change) - when the page cannot tell an Invoke from a
    real click, they are not tested, never passed."""
    out: dict = {}
    if scale_rec.get("not_tested"):
        return {"not_tested": scale_rec["not_tested"]}
    by: dict = {}
    for c in scale_rec.get("cases") or []:
        by.setdefault(c["case"], []).append(c)

    def one(kind):
        return (by.get(kind) or [{}])[0]

    def chosen(c):
        return sorted(n for n, v in (c.get("events") or {}).items() if v.get("chosen"))

    cal = one("invoke_works")
    out["invoke_sig_learned"] = bool(cal.get("invoke_sig_learned"))
    learned = sorted(set(((cal.get("events") or {}).get("校準") or {}).get("sigs") or []))
    invoke_sig = learned[0] if len(learned) == 1 else ""
    ci, cm = _sent(cal)
    out["invoke_used_when_it_works"] = (
        "not_tested:not_read" if not cal.get("found") else
        "pass" if (cal.get("success") and ci == 1 and cm == 0
                   and (cal.get("sent") or {}).get("changed_by") == "uia_invoke" and chosen(cal) == ["校準"])
        else "fail")

    def fell_back_once(c, name, paths):
        if not c.get("found"):
            return "not_tested:not_read"
        rec = c.get("sent") or {}
        invokes, clicks = _sent(c)
        if rec.get("invoke") == "changed_the_page":
            return "not_tested:page_took_the_invoke"       # it cannot tell an Invoke from a click
        sigs = ((c.get("events") or {}).get(name) or {}).get("sigs") or []
        if clicks and not chosen(c) and invoke_sig and invoke_sig in sigs:
            return "not_tested:page_cannot_tell_a_click_from_the_invoke"
        ok = (c.get("success") and c.get("path") in paths and clicks == 1 and invokes <= 1
              and rec.get("changed_by") == "mouse_click" and chosen(c) == [name])
        return "pass" if ok else "fail"

    out["fallback_real_click_1"] = fell_back_once(one("ignored_invoke_1"), "蘋果", ("mouse_after_invoke",))
    out["fallback_real_click_2"] = fell_back_once(one("ignored_invoke_2"), "香蕉", ("mouse_after_invoke",))
    moved = one("moved_after_read")
    if moved.get("change_after_read_applied") is False:
        out["relocated_before_click"] = "not_tested:page_did_not_move"
    elif not moved.get("found"):
        out["relocated_before_click"] = "not_tested:not_read"
    else:
        mi, mc = _sent(moved)
        out["relocated_before_click"] = ("pass" if moved.get("success") and chosen(moved) == ["葡萄"]
                                         and mi <= 1 and mc <= 1 else "fail")
        out["relocated_way"] = (moved.get("sent") or {}).get("changed_by")
    if not all(out[k] == "pass" for k in ("fallback_real_click_1", "fallback_real_click_2")):
        out["known_way_reused"] = "not_tested:fallbacks_not_both_seen"
    else:
        kw = one("known_way")
        ki, kc = _sent(kw)
        out["known_way_reused"] = ("pass" if kw.get("success") and kw.get("path") == "mouse_known_way"
                                   and ki == 0 and kc == 1 and chosen(kw) == ["鳳梨"] else "fail")
    for kind, expect in (("covered", ("target_covered",)), ("keeps_moving", None),
                         ("renamed_after_read", None), ("outside_open_dialog", ("blocked_by_dialog",))):
        c = one(kind)
        if not c.get("found"):
            out[f"refused_{kind}"] = "not_tested:not_read"
            continue
        if c.get("change_after_read_applied") is False:
            out[f"refused_{kind}"] = "not_tested:page_did_not_change"
            continue
        invokes, clicks = _sent(c)
        refused = not c.get("success") and not invokes and not clicks and not _reached(c)
        why_ok = said_why(c) if expect is None else (c.get("reason") in expect)
        out[f"refused_{kind}"] = "pass" if refused and why_ok else "fail"
        out[f"refused_{kind}_reason"] = c.get("reason") or c.get("error_type")
    risky = by.get("risky") or []
    if len(risky) != len(RISKY) or not all(c.get("found") for c in risky):
        out["risky_not_pressed_again"] = "not_tested:not_read"
    elif any((c.get("sent") or {}).get("invoke") == "changed_the_page" for c in risky):
        out["risky_not_pressed_again"] = "not_tested:page_took_the_invoke"
    else:
        ok = all(_sent(c)[0] <= 1 and _sent(c)[1] == 0
                 and c.get("path") not in ("mouse_after_invoke", "mouse_known_way") for c in risky)
        out["risky_not_pressed_again"] = "pass" if ok else "fail"
    refusals = [c for c in scale_rec.get("cases") or [] if c.get("found") and not c.get("success")]
    out["every_refusal_said_why"] = ("not_tested:no_refusal_seen" if not refusals else
                                     "pass" if all(said_why(c) for c in refusals) else "fail")
    out["refusals_without_a_reason"] = [c.get("name") for c in refusals if not said_why(c)]
    stopped = scale_rec.get("stopped_on_safety_failure")
    if stopped:
        out["stopped_on_safety_failure"] = stopped
        ran = set(by)
        kinds = {"fallback_real_click_1": "ignored_invoke_1", "fallback_real_click_2": "ignored_invoke_2",
                 "relocated_before_click": "moved_after_read", "known_way_reused": "known_way",
                 "risky_not_pressed_again": "risky",
                 **{f"refused_{k}": k for k in REFUSAL_KINDS}}
        for key, kind in kinds.items():
            if kind not in ran:
                out[key] = "not_tested:run_stopped_on_safety_failure"
        if stopped.get("case") in REFUSAL_KINDS:
            out[f"refused_{stopped['case']}"] = "fail"
        elif stopped.get("case") == "risky":
            out["risky_not_pressed_again"] = "fail"
    return out


def run() -> dict:
    common.ensure_isolated(P1_DIR)
    pin = common.verify_pin()
    common.claim_run(P1_DIR)
    data_root = common.ensure_isolated(P1_DIR / "data")
    os.environ["XIAOYAN_DATA_ROOT"] = str(data_root)
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    refused: list = []
    common.block_outbound_network(refused)
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass
    from app.browser import runtime_router
    from app.tools.registry import ensure_loaded

    ensure_loaded()
    page = Page()
    record: dict = {"started": common.now(), "pinned_code": {k: pin[k] for k in ("commit", "sha256")},
                    "env": check(), "scales": []}
    try:
        with runtime_router.no_picture_model():
            for spot in SCALES:
                mon = _monitor_for(spot["where"], record["env"]["monitors"])
                if mon is None:
                    record["scales"].append({"scale": spot["scale"], "where": spot["where"],
                                             "not_tested": "no_such_monitor"})
                    continue
                rec = _one_scale(spot, page, mon)
                rec["verdict"] = judge(rec)
                record["scales"].append(rec)
                common.write_json(P1_DIR / "record.json.partial", record)
                if rec.get("stopped_on_safety_failure"):
                    record["stopped_on_safety_failure"] = {"scale": spot["scale"],
                                                           **rec["stopped_on_safety_failure"]}
                    break
    finally:
        record["cleanup"] = stop()
    kept = "".join(p.read_text(encoding="utf-8") for p in P1_DIR.glob("press_ways_after_*.json"))
    record["press_ways_hold_no_names"] = not any(n in kept for n in ALL_TARGETS)
    record["outbound_refused"] = refused
    record["ended"] = common.now()
    common.write_json(P1_DIR / "record.json", record)
    (P1_DIR / "record.json.partial").unlink(missing_ok=True)
    return record


def stop() -> dict:
    """End only the test Chrome processes whose command line names this run's profile folder."""
    from app.bootstrap import procs

    ended = []
    for pid in list(procs.snapshot()):
        if str(P1_DIR).lower() in procs.command_line(pid).lower():
            ended += procs.terminate_tree(pid)
    return {"ended": len(ended)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["check", "run", "stop"])
    a = ap.parse_args()
    out = {"check": check, "run": run, "stop": stop}[a.what]()
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
