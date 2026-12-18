"""Phase 2 acceptance: a TEST 小言 ball beside the owner's own (2026-12-07).

It is the real orb (app.orb.app: the real panel, stream, lost-reply recovery, notice
receipts and read marks), started with:

- its own data and state folders (never %LOCALAPPDATA%\\XiaoyanAI), voice and remote control
  off, named 「驗收測試球」 and tinted lavender so it is never mistaken for the owner's ball;
- its own single-instance port (8836; the owner's ball keeps 8806);
- the test backend reached through a line this script can cut (proxy 8831 -> 8830):
  while <run>/line_down.flag exists every connection is dropped and refused;
- a stand-in website on 8832 that says the test account is signed in (no real site);
- it never starts a 小言 server of its own;
- outbound network refused;
- a harness control on 8837: put a message in the ball's input and press its own send,
  open the panel the way the owner does, and list what the panel has shown.

Usage (started by p2.py):  python scripts/acceptance/p2_orb.py --run <run folder>
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import queue
import socket
import socketserver
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts.acceptance import common  # noqa: E402

SHOWN: list[dict] = []          # every bubble the panel added: {who, text, said, evidence, at}

# Where a row's words came from (round 4, 2026-12-08: an ordinary reply is drawn as a CARD -
# add("", "bot", rich=lines) - and the record kept only the first argument, so the answer to
# 「現在幾點」 read as an empty string twice):
WIDGET = "widget"                # read back from the widgets the panel drew for this message
ARGUMENTS = "arguments"          # only what the panel was ASKED to draw; not proof it was drawn


def drawn_text(row) -> str:
    """The words in the widgets drawn for one message: each text widget's contents and each
    text item on a canvas (a link line). Labels are left out - the time beside a bubble is a
    label, and a clock there must never pass for an answer that tells the time."""
    parts: list[str] = []

    def walk(widget) -> None:
        for child in widget.winfo_children():
            kind = child.winfo_class()
            if kind == "Text":
                parts.append(child.get("1.0", "end-1c"))
            elif kind == "Canvas":
                for item in child.find_all():
                    if child.type(item) == "text":
                        parts.append(child.itemcget(item, "text"))
            walk(child)

    walk(row)
    return NEWLINE.join(" ".join(part.split()) for part in parts if part and part.strip())


NEWLINE = chr(10)


def asked_text(text, rich=None, links=None) -> str:
    """What the panel was asked to draw: the plain text, a card's lines, link labels."""
    parts = [str(text or "")]
    parts += [str(line[1] or "") for line in (rich or []) if isinstance(line, (list, tuple)) and len(line) > 1]
    parts += [str(link[0] or "") for link in (links or []) if isinstance(link, (list, tuple)) and link]
    return NEWLINE.join(" ".join(part.split()) for part in parts if part and part.strip())


def shown_row(who: str, text, row, *, rich=None, links=None, history: bool = False) -> dict:
    """One record of a message the panel added. `evidence` says whether the words were read
    back from what was drawn; without that a check may not call the message shown."""
    said = asked_text(text, rich, links)
    drawn, error = "", ""
    if who == "sys":
        # A system line is one label holding exactly the text given.
        try:
            labels = [c for c in row.winfo_children() if c.winfo_class() == "Label"]
            drawn = " ".join(str(labels[0].cget("text") or "").split()) if labels else ""
        except Exception as exc:  # noqa: BLE001 - said in the record
            error = repr(exc)[:120]
    else:
        try:
            drawn = drawn_text(row)
        except Exception as exc:  # noqa: BLE001 - said in the record
            error = repr(exc)[:120]
    out = {"who": who, "text": (drawn or said)[:600], "said": said[:600],
           "evidence": WIDGET if drawn else ARGUMENTS, "card": bool(rich),
           "at": common.now(), "history": bool(history)}
    if error:
        out["read_error"] = error
    return out
TODO: "queue.Queue" = queue.Queue()


ISOLATION: dict = {"run": None, "launches": []}


def isolation_report() -> dict:
    """What this test ball is, said by itself: where its data is, that it cannot reach
    outside, which line it talks on, and that it opens no browser."""
    import webbrowser

    from app.orb import app as orb_app

    run = ISOLATION["run"]
    line = f"http://127.0.0.1:{common.PROXY_PORT}"
    return {
        "read": True, "pid": os.getpid(), "at": common.now(),
        "data_root_inside_run": bool(run) and common.inside(os.environ.get("XIAOYAN_DATA_ROOT", ""), run),
        "state_dir_inside_run": bool(run) and common.inside(os.environ.get("XIAOYAN_ORB_STATE_DIR", ""), run),
        "outbound_block": common.outbound_block_self_test(),
        "talks_to_the_test_proxy_only": orb_app.BACKEND == line,
        "site_is_the_local_stand_in": os.environ.get("XIAOYAN_SITE_URL", "") == f"http://127.0.0.1:{common.SITE_PORT}",
        "browser_launch_refused": bool(getattr(webbrowser.open, "_acceptance_refusal", False)),
        "browser_launches_refused": len(ISOLATION["launches"]),
    }


def _prepare(run: Path) -> None:
    data = common.ensure_isolated(run / "orb_data")
    state = common.ensure_isolated(run / "orb_state")
    os.environ["XIAOYAN_DATA_ROOT"] = str(data)
    os.environ["XIAOYAN_ORB_STATE_DIR"] = str(state)
    os.environ["XIAOYAN_SITE_URL"] = f"http://127.0.0.1:{common.SITE_PORT}"
    me = {"email": "acceptance@test.invalid", "display_name": "驗收測試", "can_use": True,
          "is_trial": False, "plan": "pro", "role": "user"}
    auth_file = state / "orb_auth.json"
    if not auth_file.exists():
        common.write_json(auth_file, {"token": "acceptance-test-token", "device_id": "win-acceptance",
                                      "me": me, "license": {}})
    common.write_json(state / "orb_key.json", {"saved": True})
    state_file = data / "orb_state.json"
    if not state_file.exists():
        common.write_json(state_file, {"x": 1500, "y": 700, "mode": "normal", "name": "驗收測試球",
                                       "voice": False, "voice_standby": False, "remote_control": False,
                                       "voiceprint_offered": True, "tint": "薰衣草紫", "seen_notifications": []})


def _stub_site() -> None:
    me = {"email": "acceptance@test.invalid", "display_name": "驗收測試", "can_use": True,
          "is_trial": False, "plan": "pro", "role": "user"}

    class H(http.server.BaseHTTPRequestHandler):
        def _answer(self):
            path = self.path.split("?")[0]
            if path == "/api/desktop/me":
                body = {"ok": True, "user": me, "license": {}}
            else:
                body = {"ok": False}
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = _answer

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", common.SITE_PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def _proxy(run: Path) -> None:
    """orb -> 8831 -> 8830. While line_down.flag exists, nothing gets through."""
    flag = run / "line_down.flag"
    live: set = set()
    lock = threading.Lock()

    def pipe(a, b):
        try:
            while True:
                data = a.recv(65536)
                if not data:
                    break
                b.sendall(data)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass

    class H(socketserver.BaseRequestHandler):
        def handle(self):
            if flag.exists():
                self.request.close()
                return
            try:
                up = socket.create_connection(("127.0.0.1", common.BACKEND_PORT), timeout=5)
            except OSError:
                self.request.close()
                return
            up.settimeout(None)
            with lock:
                live.update({self.request, up})
            t = threading.Thread(target=pipe, args=(up, self.request), daemon=True)
            t.start()
            pipe(self.request, up)
            t.join(1)
            with lock:
                live.discard(self.request)
                live.discard(up)

    class S(socketserver.ThreadingTCPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = S(("127.0.0.1", common.PROXY_PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def cutter():
        while True:
            time.sleep(0.2)
            if flag.exists():
                with lock:
                    for s in list(live):
                        try:
                            s.shutdown(socket.SHUT_RDWR)
                            s.close()
                        except OSError:
                            pass
                    live.clear()

    threading.Thread(target=cutter, daemon=True).start()


def _waiting_on_a_question() -> bool:
    """Does the test backend hold a question for the ball's conversation? Asked of the
    backend itself; when it cannot be asked, the answer is yes (nothing is sent)."""
    import urllib.request

    try:
        url = f"http://127.0.0.1:{common.BACKEND_PORT}/acceptance/pending?conversation_id=orb"
        with urllib.request.urlopen(url, timeout=3) as r:
            return bool(json.loads(r.read().decode("utf-8")).get("pending"))
    except Exception:  # noqa: BLE001 - not known: treated as waiting
        return True


def _control(orb_holder: dict) -> None:
    class H(http.server.BaseHTTPRequestHandler):
        def _reply(self, body):
            raw = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/shown"):
                self._reply({"shown": SHOWN})
            elif self.path.startswith("/isolation"):
                self._reply(isolation_report())
            elif self.path.startswith("/state"):
                done = threading.Event()
                out: dict = {}

                def look():
                    orb = orb_holder.get("orb")
                    try:
                        out["panel_open"] = orb.panel.state() != "withdrawn"
                        out["authed"] = bool(orb._authed)
                        out["seen_notifications"] = sorted(orb._seen_notifications)
                        out["shown_unread"] = sorted(getattr(orb, "_shown_unread_notifications", set()))
                    except Exception as exc:  # noqa: BLE001
                        out["error"] = repr(exc)
                    done.set()

                TODO.put(look)
                done.wait(5)
                self._reply(out)
            else:
                self._reply({"ok": False})

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            orb = orb_holder.get("orb")
            if self.path.startswith("/send"):
                text = str(body.get("text") or "")
                # The harness never answers a question for the owner (owner, 2026-12-07:
                # 人工確認不得由測試腳本或代理冒充): only the fixed test messages go in, and
                # not even those while the ball is waiting on a question.
                if text not in common.TEST_MESSAGES:
                    self._reply({"ok": False, "refused": "not one of the fixed test messages; "
                                                         "an answer to a question is the owner's own"})
                    return
                if _waiting_on_a_question():
                    self._reply({"ok": False, "refused": "the ball is waiting on a question: the owner answers it"})
                    return

                def send():
                    orb.panel.entry.delete(0, "end")
                    orb.panel.entry.insert(0, text)
                    orb.panel.send()          # the ball's own send (the owner pressing Enter)

                TODO.put(send)
                self._reply({"ok": True})
            elif self.path.startswith("/open_panel"):
                TODO.put(lambda: orb.panel.show())     # the owner opening the panel
                self._reply({"ok": True})
            elif self.path.startswith("/hide_panel"):
                TODO.put(lambda: orb.panel.hide())
                self._reply({"ok": True})
            else:
                self._reply({"ok": False})

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", common.ORB_CONTROL_PORT), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    a = ap.parse_args()
    run = common.ensure_isolated(Path(a.run))
    _prepare(run)
    ISOLATION["run"] = run
    common.block_outbound_network([])
    common.refuse_browser_launch(ISOLATION["launches"])
    _stub_site()
    _proxy(run)

    import re

    from app.orb import app as orb_app
    from app.orb import auth

    line = f"http://127.0.0.1:{common.PROXY_PORT}"
    orb_app.BACKEND = line
    auth.BACKEND = line
    orb_app._ARTIFACT_LINK_RE = re.compile(r"^" + re.escape(line) + r"/api/artifacts/([^/?#]+)/(download|preview)\b")
    orb_app._start_supervisor_if_needed = lambda: False

    def acquire():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", common.ORB_INSTANCE_PORT))
            s.listen(16)
            return s
        except OSError:
            s.close()
            return None

    orb_app._acquire_single_instance = acquire
    orb_app._notify_existing_instance = lambda timeout=0.35: False

    real_add = orb_app.BubbleChat.add
    in_history = [0]

    def recording_add(self, text, who, chips=None, name=None, links=None, rich=None, at=None):
        # The message is drawn first, then its words are read back from what was drawn.
        # Conversation history drawn when the panel loads is marked apart from new notices.
        row = real_add(self, text, who, chips=chips, name=name, links=links, rich=rich, at=at)
        SHOWN.append(shown_row(who, text, row, rich=rich, links=links, history=bool(in_history[0])))
        return row

    orb_app.BubbleChat.add = recording_add
    for name in ("_render_history", "_fill_history"):
        real = getattr(orb_app.ChatPanel, name, None)
        if real is None:
            continue

        def wrapped(self, *a, _real=real, **kw):
            in_history[0] += 1
            try:
                return _real(self, *a, **kw)
            finally:
                in_history[0] -= 1

        setattr(orb_app.ChatPanel, name, wrapped)

    holder: dict = {}
    _control(holder)
    lock = acquire()
    if lock is None:
        raise SystemExit("the test ball's port 8836 is in use")
    orb = orb_app.Orb()
    holder["orb"] = orb
    orb.start_instance_ipc(lock)

    def pump():
        while True:
            try:
                fn = TODO.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                SHOWN.append({"who": "harness_error", "text": repr(exc), "at": common.now()})
        orb.after(100, pump)

    orb.after(100, pump)
    orb.mainloop()


if __name__ == "__main__":
    main()
