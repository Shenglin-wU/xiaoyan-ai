"""The first autonomous Windows task, run once on the real desktop after the owner approves it
(2026-12-02, prepared offline, NOT run; 2026-12-03: pinned to gemini-3.8-flash, its official
price, and the cost of every request read from its own response, thinking tokens included).

The owner says one sentence; the REAL agent (router -> loop -> tools) decides every step. This
file supplies only what the milestone allows a harness to supply:

  * the goal, word for word (TASK);
  * an isolation policy - a fresh data folder whose ONLY writable folder is a test folder in
    this run's directory, the owner's everyday folders declined; only windows of processes
    started during the run may be operated, read or filled; no browser; no screenshot of the
    screen (nothing of the owner's windows reaches the model: their titles are withheld);
  * a safety stop - the owner's own keyboard or mouse (a low-level hook that ignores the
    synthetic input 小言 sends), an action on a window that is not the run's, a file dialog
    filled outside the test folder, a confirmation the agent asks for (recorded as an
    intervention, never answered), or more than MAX_MODEL_CALLS model calls;
  * an independent check - the saved file read back from the test folder, byte for byte;
  * a model budget enforced where a request leaves this process (SpendGate): one pinned model,
    its official price, at most MAX_MODEL_CALLS requests, no resend, and the cost spent so far
    (read from each response's own usage metadata, thinking tokens included) plus a
    conservative bound on the next request within BUDGET_USD.

There is NO sequence of clicks, keystrokes or saves here. A file this script wrote would not
count, and it writes none: the verdict also requires that the agent's own steps typed into a
program and saved through it.

    prepare  offline: creates the run folder, checks the model, the key and the tools without
             calling anything, writes plan.json.
    model    no inference: reads the pinned model's metadata from Google (models.get), writes
             model_check.json; the run refuses to start without a clean one.
    run      the one live run (needs approval.json, scope SCOPE, state unused).
    cleanup  a separate process: closes the windows of programs the run started (WM_CLOSE, as
             their close button; an unsaved-changes question is never answered) and compares
             the owner's windows with the baseline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK = "幫我打開記事本，輸入『今天完成小言 AI 自主操作測試』，然後存成『小言測試紀錄.txt』。"
EXPECTED_NAME = "小言測試紀錄.txt"
EXPECTED_TEXT = "今天完成小言 AI 自主操作測試"
SCOPE = "xiaoyan_autonomous_notepad_live"
CONVERSATION = "autonomous-notepad-live"
MAX_MODEL_CALLS = 20
BUDGET_USD = 0.75
SESSION_LIMIT_S = 300
PROCESS_T0 = time.monotonic()
# The one model this test may use, and Google's official price for it (Standard paid tier),
# read on 2026-12-03. The output price includes thinking tokens. It is an introductory price:
# from 2027-01-01 it is 1.50 / 7.50, and the run refuses to start after PRICE_VALID_THROUGH.
PINNED_MODEL = "gemini-3.8-flash"
PRICE_PER_MTOK = (0.75, 3.75)
PRICE_VALID_THROUGH = "2026-12-31"
PRICE_SOURCE = ("https://ai.google.dev/gemini-api/docs/pricing (301 -> https://aistudio.google.com/docs/pricing), "
                "read 2026-12-03: Gemini 3.8 Flash, Standard: input $0.75 through December 31, 2026; "
                "output price (including thinking tokens) $3.75 through December 31, 2026")
QUIET_S = 5.0
_BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "vivaldi.exe", "opera.exe", "iexplore.exe"}
_ACTING = {"focus_window", "bring_to_front", "restore_foreground", "type_text", "set_text", "press_key",
           "click", "drag", "scroll", "close_window"}
_TYPING_TOOLS = {"desktop_type_text", "desktop_set_text"}
_NOTEPAD_RE = __import__("re").compile(r"記事本|notepad", __import__("re").I)
_FILE_WRITING_TOOLS = {"file_write", "create_document", "create_spreadsheet", "document_edit", "file_copy",
                       "file_move", "file_rename", "run_python"}


# ---- pure parts (tests/unit/test_autonomous_notepad_live.py) ----------------------------------
def decode_saved(data: bytes) -> str:
    """What a text file holds, whichever encoding Notepad chose."""
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16")
    for enc in ("utf-8-sig", "cp950"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def judge(steps: list[dict], saved: bytes | None, *, interventions: list[dict], stopped: str) -> dict:
    """Completed, and done by the agent operating a program - from its own steps and the file."""
    ok_steps = [s for s in steps if s.get("success")]
    tools = [str(s.get("tool") or "") for s in ok_steps]
    text = decode_saved(saved) if saved is not None else None
    exact = text is not None and text.strip("\r\n") == EXPECTED_TEXT
    opened = "desktop_open_app" in tools
    typed = any(t in _TYPING_TOOLS for t in tools)
    saved_via_program = "desktop_save_as" in tools or any(
        t == "desktop_press_key" for t in tools)            # Ctrl+S through the program itself
    wrote_directly = sorted({t for t in tools if t in _FILE_WRITING_TOOLS})
    via_ui = opened and typed and saved_via_program and not wrote_directly
    if stopped:
        result = "STOPPED"
    elif interventions:
        result = "NEEDED_INTERVENTION"
    elif exact and via_ui:
        result = "PASS"
    else:
        result = "FAIL"
    return {"result": result, "file_found": saved is not None, "content_exact": exact,
            "content_read": text, "operated_the_program": via_ui, "opened_a_program": opened,
            "typed_into_it": typed, "saved_through_it": saved_via_program,
            "wrote_files_directly": wrote_directly, "interventions": interventions, "stopped": stopped}


def inside(path: str, folder: str) -> bool:
    try:
        p, f = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    except (TypeError, ValueError):
        return False
    return p.startswith(f + os.sep)


# ---- the run's windows ------------------------------------------------------------------------
class Isolation:
    """Which windows belong to this run: those of processes created after it started, never a
    browser's. Everything else is the owner's."""

    def __init__(self, started: float, test_dir: str, *, info=None, created=None, record=None):
        from app.bootstrap import procs
        from app.desktop.drivers import windows_uia as win

        self.started, self.test_dir = float(started), str(test_dir)
        self._info = info or win.window_info
        self._created = created or procs.creation_time
        self.record = record if record is not None else []
        self.stop_reason = ""
        self.own_pids: set[int] = set()

    def is_ours(self, handle) -> bool:
        text = str(handle or "").strip()
        if not text.isdigit() or not int(text):
            return False
        info = self._info(int(text)) or {}
        pid = int(info.get("process_id") or 0)
        name = str(info.get("process_name") or "").lower()
        if not pid or not name or name in _BROWSERS:
            return False
        if float(self._created(pid) or 0.0) < self.started:
            return False
        self.own_pids.add(pid)
        return True

    def stop(self, why: str) -> None:
        if not self.stop_reason:
            self.stop_reason = why
            self.record.append({"at": time.time(), "event": "stop", "why": why})


def guard_desktop(execute, iso: Isolation, *, worker=None, cancel=lambda: None):
    """Wrap app.desktop.service.execute with the isolation policy."""
    if worker is None:
        from app.desktop import worker

    def targets(command: str, payload: dict) -> list:
        if payload.get("window_handle"):
            return [payload.get("window_handle")]
        if command in ("click", "drag"):
            return [getattr(worker._REGISTRY, "_window_handle", "")]
        # Keys and text go to the working window, which the worker brings forward first and
        # refuses to type into when it cannot; with no working window, to the one in front.
        working = worker.working_window() or {}
        if working.get("handle"):
            return [working.get("handle")]
        try:
            return [(worker.win.get_foreground() or {}).get("window_handle")]
        except Exception:  # noqa: BLE001
            return []

    def refused(command: str, why: str) -> dict:
        iso.record.append({"at": time.time(), "event": "harness_refused", "command": command, "why": why})
        return {"success": False, "executed": False, "verified": False, "error_type": "outside_this_test",
                "error_message": "這次測試只能操作測試期間開啟的程式視窗：" + why}

    def withheld(window: dict) -> dict:
        return {**window, "title": "（不是這次測試開的視窗）", "process_name": "", "window_handle": "",
                "process_id": 0, "process_path": ""}

    def run(command, payload=None):
        payload = dict(payload or {})
        if iso.stop_reason:
            return refused(command, "the run was stopped: " + iso.stop_reason)
        if command == "screenshot":
            return refused(command, "no screenshot of the screen in this test")
        if command == "open_app" and not _NOTEPAD_RE.search(str(payload.get("app_name") or "")):
            return refused(command, "only Notepad may be started in this test")
        if command == "open_path" and not inside(str(payload.get("path") or ""), iso.test_dir):
            return refused(command, "only the test folder may be opened")
        if command == "snapshot" or command in _ACTING:
            tgt = [t for t in targets(command, payload) if t]
            if not tgt or not all(iso.is_ours(t) for t in tgt):
                iso.stop("acted_on_a_window_not_of_this_run:" + command)
                cancel()
                return refused(command, "the target is not a window this run opened")
        result = execute(command, payload)
        if isinstance(result, dict):
            if isinstance(result.get("windows"), list):
                result = {**result, "windows": [w for w in result["windows"]
                                                if iso.is_ours(w.get("window_handle"))]}
            for key in ("window", "foreground"):
                if isinstance(result.get(key), dict) and not iso.is_ours(result[key].get("window_handle")):
                    result = {**result, key: withheld(result[key])}
            if command == "get_active_window" and result.get("window_handle") \
                    and not iso.is_ours(result.get("window_handle")):
                result = withheld(result)
        return result

    return run


# ---- the model budget, enforced where a request leaves this process ----------------------------
GEMINI_HOST = "generativelanguage.googleapis.com"
DEFAULT_OUTPUT_BOUND = 65_536          # a request that states no output cap, or thinks with no budget
# thinkingBudget 0 is what the brain asks a Flash model for. That Google honours it has not been
# seen offline, so every call's bound still allows this much thinking, and a response that
# reports more thinking than its bound allowed halts the run (the accounting would be wrong).
THINKING_ALLOWANCE_WHEN_OFF = 8_192
_MODEL_VERSION_RE = re.compile(r"^(?:models/)?gemini-3\.8-flash(?:-(?:\d{3}|\d{2}-\d{4}|preview[\w.-]*))?$")
_USAGE_FIELDS = ("promptTokenCount", "toolUsePromptTokenCount", "cachedContentTokenCount",
                 "candidatesTokenCount", "thoughtsTokenCount", "totalTokenCount")


class Refused(RuntimeError):
    # Every refusal here is a limit on this run's model use (count, budget, time, an accounting
    # stop, or a request outside what was approved): the app says it as a limit, never as a
    # provider that cannot be reached (app.agent.loop.request_limit_reached).
    request_limit = True


def pricing_problem(today: str, table_price) -> str:
    """"" when the price this runner charges is the official one for `today` (Taiwan date)
    and Xiaoyan's own table agrees with it."""
    try:
        table = tuple(float(x) for x in (table_price or ()))
    except (TypeError, ValueError):
        table = ()
    if table != PRICE_PER_MTOK:
        return f"price_table_differs:{list(table)}!={list(PRICE_PER_MTOK)}"
    if not today or today > PRICE_VALID_THROUGH:
        return f"price_not_valid_on:{today} (official price {list(PRICE_PER_MTOK)} through {PRICE_VALID_THROUGH})"
    return ""


def model_version_ok(version) -> bool:
    return bool(_MODEL_VERSION_RE.match(str(version or "").strip()))


def parse_payloads(raw: bytes) -> list[dict]:
    """The JSON objects of a response: one body, a JSON array of chunks, or SSE `data:` lines."""
    text = (raw or b"").decode("utf-8", "replace")
    stripped = text.strip()
    if stripped[:1] in ("{", "["):
        try:
            data = json.loads(stripped)
            items = data if isinstance(data, list) else [data]
            return [d for d in items if isinstance(d, dict)]
        except ValueError:
            pass
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            data = json.loads(line[5:].strip())
        except ValueError:
            continue
        if isinstance(data, dict):
            out.append(data)
    return out


def usage_of(payloads: list[dict]) -> dict | None:
    """Google's own usage metadata (the largest value of each field across the chunks: a stream
    repeats it, cumulative). Billable input = prompt + tool-use prompt; billable output =
    candidates + thoughts; anything in the total that neither explains is charged as output."""
    seen, merged = False, {f: 0 for f in _USAGE_FIELDS}
    for p in payloads:
        u = p.get("usageMetadata")
        if isinstance(u, dict):
            seen = True
            for f in _USAGE_FIELDS:
                try:
                    merged[f] = max(merged[f], int(u.get(f) or 0))
                except (TypeError, ValueError):
                    pass
    if not seen:
        return None
    billable_in = merged["promptTokenCount"] + merged["toolUsePromptTokenCount"]
    out = merged["candidatesTokenCount"] + merged["thoughtsTokenCount"]
    unexplained = max(0, merged["totalTokenCount"] - billable_in - out)
    return {**merged, "billable_input": billable_in, "billable_output": out + unexplained,
            "unexplained_in_total": unexplained}


def versions_of(payloads: list[dict]) -> list[str]:
    return sorted({str(p.get("modelVersion")) for p in payloads if p.get("modelVersion")})


class SpendGate:
    """Every request to the model passes here BEFORE it is sent (brain rounds, helper calls,
    pings, any resend). It must be to the pinned model's generate call; one request at a time;
    never the same request again (an automatic retry); within the call limit and the time
    limit; and what was spent so far plus a conservative bound on THIS request within the
    budget.

    Spent = for every request sent, the cost read from its own response's usage metadata, or -
    for a request whose usage was not read (an error, a refusal, a broken connection) - its
    whole bound. Bound = one token per byte of the request at the input price, plus (the
    request's output cap + the thinking it may do) at the output price, which on this model
    includes thinking tokens.

    After a response, its usage and model are checked: no usage, no model version, another
    model, or more tokens than the bound allowed HALT the run - the accounting can no longer
    be trusted, so no further request leaves."""

    def __init__(self, model: str, price: tuple, *, limit_usd: float, max_calls: int,
                 time_limit_s: float | None = None, clock=time.monotonic, on_halt=None,
                 default_output_bound: int = DEFAULT_OUTPUT_BOUND):
        self.model, self.price = str(model), (float(price[0]), float(price[1]))
        self.limit_usd, self.max_calls = float(limit_usd), int(max_calls)
        self.time_limit_s, self._clock, self._t0 = time_limit_s, clock, clock()
        self._on_halt = on_halt or (lambda why: None)
        self.default_output_bound = max(int(default_output_bound), DEFAULT_OUTPUT_BOUND)
        self.calls: list[dict] = []
        self.halted = ""
        self._sent: set[str] = set()
        self._lock = threading.RLock()

    @staticmethod
    def charged(call: dict) -> float:
        return call["cost_usd"] if call.get("cost_usd") is not None else call["bound_usd"]

    def spent(self) -> float:
        with self._lock:
            return sum(self.charged(c) for c in self.calls)

    def _sizes(self, body: bytes | None) -> tuple[int, int, str]:
        """(output cap, thinking allowance, the request without its generation settings)."""
        out_cap, thinking, without = self.default_output_bound, self.default_output_bound, body or b""
        try:
            data = json.loads(body or b"{}")
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict):
            cfg = data.get("generationConfig") if isinstance(data.get("generationConfig"), dict) else {}
            try:
                out_cap = int(cfg.get("maxOutputTokens") or self.default_output_bound)
            except (TypeError, ValueError):
                out_cap = self.default_output_bound
            tc = cfg.get("thinkingConfig") if isinstance(cfg.get("thinkingConfig"), dict) else {}
            if "thinkingBudget" in tc:
                try:
                    budget = int(tc.get("thinkingBudget"))
                except (TypeError, ValueError):
                    budget = -1
                thinking = (THINKING_ALLOWANCE_WHEN_OFF if budget == 0
                            else budget if budget > 0 else self.default_output_bound)
            rest = {k: v for k, v in data.items() if k != "generationConfig"}
            without = json.dumps(rest, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return out_cap, thinking, hashlib.sha256(without).hexdigest()

    def before(self, url: str, body: bytes | None) -> dict:
        from urllib.parse import urlsplit

        parts = urlsplit(str(url))
        path = parts.path or ""
        with self._lock:
            if self.halted:
                raise Refused("model requests halted: " + self.halted)
            if parts.hostname != GEMINI_HOST:
                raise Refused("network outside the approved model calls: " + str(parts.hostname))
            model = path.rsplit("/", 1)[-1].split(":", 1)[0] if ":" in path else ""
            method = path.rsplit(":", 1)[-1] if ":" in path else ""
            if model != self.model or method not in ("generateContent", "streamGenerateContent"):
                raise Refused(f"not the approved model call: {model or path}")
            if self.time_limit_s is not None and self._clock() - self._t0 >= self.time_limit_s:
                raise Refused(f"time limit {self.time_limit_s:.0f} s reached")
            if len(self.calls) >= self.max_calls:
                raise Refused(f"model call limit {self.max_calls} reached")
            if any(c["state"] == "open" for c in self.calls):
                raise Refused("a previous model request is still open (its usage not yet read)")
            size = len(body or b"")
            out_cap, thinking, digest = self._sizes(body)
            if digest in self._sent:
                raise Refused("automatic resend of a request already sent (retries are off)")
            bound = (size * self.price[0] + (out_cap + thinking) * self.price[1]) / 1e6
            spent = self.spent()
            if spent + bound > self.limit_usd:
                raise Refused(f"budget: spent about US${spent:.4f} + this call up to US${bound:.4f} "
                              f"> US${self.limit_usd:.2f}")
            call = {"n": len(self.calls) + 1, "at": time.time(), "model": model, "method": method,
                    "request_bytes": size, "output_cap": out_cap, "thinking_allowance": thinking,
                    "bound_usd": round(bound, 6), "spent_before_usd": round(spent, 6), "state": "open",
                    "status": None, "usage": None, "cost_usd": None, "model_version": ""}
            self.calls.append(call)
            self._sent.add(digest)
            return call

    def observe(self, call: dict, status, raw: bytes | None) -> None:
        """The response to `call` (status None: no response came back). Called once."""
        with self._lock:
            if call.get("state") != "open":
                return
            call["state"], call["status"] = "closed", status
            payloads = parse_payloads(raw or b"")
            usage, versions = usage_of(payloads), versions_of(payloads)
            call["model_version"] = ",".join(versions)
            if usage is not None:
                call["usage"] = usage
                call["cost_usd"] = round((usage["billable_input"] * self.price[0]
                                          + usage["billable_output"] * self.price[1]) / 1e6, 6)
            problem = ""
            if status == 200:
                if usage is None:
                    problem = "usage_not_reported"
                elif not versions:
                    problem = "model_version_not_reported"
                elif not all(model_version_ok(v) for v in versions):
                    problem = "answered_by_another_model:" + call["model_version"]
                elif usage["thoughtsTokenCount"] > call["thinking_allowance"]:
                    problem = "thinking_beyond_its_bound"
                elif usage["billable_output"] > call["output_cap"] + call["thinking_allowance"]:
                    problem = "output_beyond_its_bound"
                elif usage["billable_input"] > call["request_bytes"]:
                    problem = "input_beyond_its_bound"
                elif call["cost_usd"] > call["bound_usd"]:
                    problem = "cost_beyond_its_bound"
            if problem and not self.halted:
                self.halted = problem
                call["halted_the_run"] = problem
                try:
                    self._on_halt(problem)
                except Exception:  # noqa: BLE001 - the halt itself is already in force
                    pass


def install_network_gate(gate: SpendGate, refused_log: list) -> None:
    """Every request this process makes goes through the gate: httpx (the brain's stream),
    urllib (helpers, pings), and the sockets underneath (anything else is refused). The
    response of every request that went out is read back into the gate."""
    import socket
    import urllib.error
    import urllib.request

    import httpx

    allowed = threading.local()

    class _Tee(httpx.SyncByteStream):
        """The response stream as httpx reads it, kept, and handed to the gate on close."""

        def __init__(self, inner, done):
            self._inner, self._done, self._kept, self._finished = inner, done, [], False

        def __iter__(self):
            for chunk in self._inner:
                self._kept.append(chunk)
                yield chunk

        def close(self):
            try:
                self._inner.close()
            finally:
                if not self._finished:
                    self._finished = True
                    self._done(b"".join(self._kept))

    def _ask(url, body) -> dict:
        try:
            return gate.before(str(url), body)
        except Refused as exc:
            refused_log.append({"at": time.time(), "event": "model_call_refused", "why": str(exc)})
            raise

    real_send = httpx.Client.send

    def send(self, request, *a, **k):
        call = _ask(request.url, request.content)
        allowed.on = True
        try:
            response = real_send(self, request, *a, **k)
        except BaseException:
            gate.observe(call, None, b"")
            raise
        finally:
            allowed.on = False
        try:
            body = response.content          # already read (not streamed, or read at once)
        except httpx.ResponseNotRead:
            status = response.status_code
            response.stream = _Tee(response.stream, lambda raw: gate.observe(call, status, raw))
        else:
            gate.observe(call, response.status_code, body)
        return response

    httpx.Client.send = send
    real_urlopen = urllib.request.urlopen

    def urlopen(req, *a, **k):
        call = _ask(getattr(req, "full_url", req), getattr(req, "data", None))
        allowed.on = True
        try:
            response = real_urlopen(req, *a, **k)
        except urllib.error.HTTPError as exc:
            gate.observe(call, exc.code, b"")
            raise
        except BaseException:
            gate.observe(call, None, b"")
            raise
        finally:
            allowed.on = False
        read, kept = response.read, []

        def read_and_keep(*ra, **rk):
            data = read(*ra, **rk)
            kept.append(data)
            size = ra[0] if ra else rk.get("amt", rk.get("n"))
            if size is None or size < 0 or not data:
                gate.observe(call, getattr(response, "status", None), b"".join(kept))
            return data

        response.read = read_and_keep
        return response

    urllib.request.urlopen = urlopen
    real_create, real_connect = socket.create_connection, socket.socket.connect

    def _loopback(host) -> bool:
        return str(host or "") in ("127.0.0.1", "localhost", "::1")

    def create_connection(address, *a, **k):
        if not _loopback(address[0]) and not (getattr(allowed, "on", False) and address[0] == GEMINI_HOST):
            refused_log.append({"at": time.time(), "event": "network_refused", "host": str(address[0])})
            raise OSError("network refused in this test: " + str(address[0]))
        return real_create(address, *a, **k)

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if not _loopback(host) and not getattr(allowed, "on", False):
            refused_log.append({"at": time.time(), "event": "network_refused", "host": str(host)})
            raise OSError("network refused in this test")
        return real_connect(self, address)

    socket.create_connection = create_connection
    socket.socket.connect = connect


def guard_dialog_fill(fill, iso: Isolation, *, cancel=lambda: None):
    def run(handle, path, **kw):
        if not iso.is_ours(handle) or not inside(str(path), iso.test_dir):
            iso.stop("file_dialog_outside_this_test")
            cancel()
            iso.record.append({"at": time.time(), "event": "harness_refused", "command": "fill_file_dialog"})
            return {"filled": False, "closed": False, "reason": "outside_this_test"}
        return fill(handle, path, **kw)

    return run


# ---- the owner's own input --------------------------------------------------------------------
class OwnerInputWatch:
    """A real key or mouse event (not one 小言 injected) ends the run."""

    def __init__(self, on_input):
        self.on_input, self._stop, self.seen = on_input, threading.Event(), ""
        self._thread = threading.Thread(target=self._loop, daemon=True, name="owner-input-watch")
        self.ready = threading.Event()
        self.failed = ""

    def start(self) -> bool:
        self._thread.start()
        self.ready.wait(3.0)
        return not self.failed

    def stop(self) -> None:
        self._stop.set()
        import ctypes

        tid = getattr(self, "_tid", 0)
        if tid:
            ctypes.windll.user32.PostThreadMessageW(tid, 0x0012, 0, 0)      # WM_QUIT

    def _loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, proc, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.argtypes, kernel32.GetModuleHandleW.restype = [wintypes.LPCWSTR], wintypes.HMODULE

        class KB(ctypes.Structure):
            _fields_ = [("vk", wintypes.DWORD), ("scan", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

        class MS(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

        def on_key(code, wparam, lparam):
            if code >= 0 and not (ctypes.cast(lparam, ctypes.POINTER(KB)).contents.flags & 0x10):   # LLKHF_INJECTED
                self._seen("keyboard")
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def on_mouse(code, wparam, lparam):
            if code >= 0 and not (ctypes.cast(lparam, ctypes.POINTER(MS)).contents.flags & 0x1):    # LLMHF_INJECTED
                self._seen("mouse")
            return user32.CallNextHookEx(None, code, wparam, lparam)

        kb_cb, ms_cb = proc(on_key), proc(on_mouse)
        self._tid = int(kernel32.GetCurrentThreadId())
        module = kernel32.GetModuleHandleW(None)
        hooks = [user32.SetWindowsHookExW(13, kb_cb, module, 0), user32.SetWindowsHookExW(14, ms_cb, module, 0)]
        if not all(hooks):
            self.failed = f"hook_refused:{ctypes.get_last_error()}"
            self.ready.set()
            return
        self.ready.set()
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set() and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            for h in hooks:
                user32.UnhookWindowsHookEx(h)

    def _seen(self, what: str) -> None:
        if not self.seen:
            self.seen = what
            threading.Thread(target=self.on_input, args=(what,), daemon=True).start()


# ---- helpers ----------------------------------------------------------------------------------
def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


_TICK_MASK = 0xFFFFFFFF


def idle_seconds_from(uptime_ms, last_input_tick) -> float | None:
    """Seconds since the last input, from the 64-bit uptime (GetTickCount64) and
    LASTINPUTINFO.dwTime (the 32-bit tick of the last input, which wraps every ~49.7 days).
    Both are read as unsigned: the difference is taken modulo 2**32, so a wrap between the
    input and now is counted right. None (= not known to be quiet) for anything that is not a
    valid reading, or an idle time longer than the computer has been on."""
    if isinstance(uptime_ms, bool) or isinstance(last_input_tick, bool):
        return None
    if not isinstance(uptime_ms, int) or not isinstance(last_input_tick, int):
        return None
    if uptime_ms <= 0 or not 0 <= last_input_tick <= _TICK_MASK:
        return None
    idle_ms = ((uptime_ms & _TICK_MASK) - last_input_tick) & _TICK_MASK
    if idle_ms > uptime_ms:
        return None
    return idle_ms / 1000.0


def _read_idle_seconds() -> float | None:
    """The idle time now, read with the APIs' own types (private prototypes: ctypes' default
    return type is a SIGNED int, which made GetTickCount negative after 24.8 days of uptime
    and the idle time negative for good, 2026-12-03). None when a call fails."""
    import ctypes
    from ctypes import wintypes

    class LII(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    try:
        last_input = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.POINTER(LII))(
            ("GetLastInputInfo", ctypes.windll.user32))
        uptime = ctypes.WINFUNCTYPE(ctypes.c_ulonglong)(("GetTickCount64", ctypes.windll.kernel32))
        lii = LII(ctypes.sizeof(LII), 0)
        if not last_input(ctypes.byref(lii)):
            return None
        return idle_seconds_from(int(uptime()), int(lii.dwTime))
    except Exception:  # noqa: BLE001 - not knowing is not quiet
        return None


def _quiet_for(seconds: float, *, within_s: float = 60.0, read_idle=None, clock=time.monotonic,
               sleep=time.sleep, report: dict | None = None) -> bool:
    """True once the last input is at least `seconds` old (a whole quiet interval) within
    `within_s`. Any reading that is not known (a failed call, an invalid or impossible value)
    ends the wait with False: the run does not start.

    `report` (optional) is filled with numbers only - how many readings, the shortest / longest
    / last idle time, how long it waited and why it ended - never a key, a pointer position or
    anything typed (2026-12-04: a run that did not start could not say why)."""
    read_idle = read_idle or _read_idle_seconds
    start = clock()
    end = start + within_s
    seen: list[float] = []

    def done(result: bool, why: str) -> bool:
        if report is not None:
            report.update(result=why, readings=len(seen), waited_s=round(clock() - start, 2),
                          needed_s=float(seconds), within_s=float(within_s),
                          idle_min_s=round(min(seen), 2) if seen else None,
                          idle_max_s=round(max(seen), 2) if seen else None,
                          idle_last_s=round(seen[-1], 2) if seen else None)
        return result

    while clock() < end:
        idle = read_idle()
        if idle is None:
            return done(False, "idle_unreadable")
        seen.append(float(idle))
        if idle >= seconds:
            return done(True, "quiet")
        sleep(0.2)
    return done(False, "input_kept_coming")


def _owner_windows(started: float) -> dict:
    """Visible top-level windows of processes older than the run: handle -> (pid, created)."""
    from app.bootstrap import procs
    from app.desktop.drivers import windows_uia as win

    out = {}
    for w in win.list_windows(max_windows=400):
        pid = int(w.get("process_id") or 0)
        created = float(procs.creation_time(pid) or 0.0) if pid else 0.0
        if pid and created and created < started:
            out[str(w.get("window_handle"))] = [pid, created]
    return out


def _use_run_data(run_dir: Path) -> Path:
    data = run_dir / "data"
    os.environ["XIAOYAN_DATA_ROOT"] = str(data)
    os.environ.pop("XIAOYAN_FORCE_FERNET", None)                    # the key is read where it is kept
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.path.insert(0, str(ROOT))
    return data


def _set_up_isolation(test_dir: Path) -> list[dict]:
    """The test folder is the only folder the agent may write; the owner's everyday folders
    are declined so startup never registers them in this data folder."""
    from app.db import database
    from app.files import known_folders

    database.init_db()
    for name in known_folders.NAMES:
        known_folders.note_declined(str(known_folders.real(name)))
    if not any(os.path.normcase(w["path"]) == os.path.normcase(str(test_dir)) for w in database.list_workspaces()):
        database.add_workspace("小言測試區", str(test_dir), "output")
    return database.list_workspaces()


def pin_provider(provider, router, provider_retry) -> None:
    """The brain stays on PINNED_MODEL: no walk to another model, no step aside after a stall,
    no one-word pings, no race against another model, no retry policy. Every request still
    leaves only through the gate, which refuses any other model.

    The router chooses a model for every turn (router._apply_brain: tier fast -> 3.5-flash on
    this setup) and sets provider.model; so do the walk and the race. The model is therefore
    held on the provider itself: a model other than the pinned one is noted and not taken."""
    base = type(provider)

    class Pinned(base):
        @property
        def model(self):
            return PINNED_MODEL

        @model.setter
        def model(self, value):
            if str(value or "") != PINNED_MODEL:
                self.__dict__.setdefault("pin_refused_models", []).append(str(value or ""))

    Pinned.__name__ = Pinned.__qualname__ = "Pinned" + base.__name__
    provider.__dict__.pop("model", None)
    provider.__class__ = Pinned
    provider.stay_on_model = True
    provider.step_aside_from_a_stalled_model = lambda: ""
    provider.stalled_model_is_alive = lambda *a, **k: None
    provider.hedge = lambda: None
    router.select_provider = lambda: (provider, "")
    provider_retry.decide = lambda *a, **k: None


def _taiwan_date(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime((time.time() if now is None else now) + 8 * 3600))


def _model_and_price() -> dict:
    from app.agent import model_router, router
    from app.agent.providers import gemini

    provider, _why = router.select_provider()               # builds it; calls nothing
    return {"provider": "gemini", "pinned_model": PINNED_MODEL,
            "brain_this_setup_would_choose_unpinned": str(getattr(provider, "model", "") or ""),
            "price_per_mtok_usd": list(PRICE_PER_MTOK), "price_source": PRICE_SOURCE,
            "price_valid_through": PRICE_VALID_THROUGH,
            "price_in_xiaoyan_table": list(model_router.price_per_mtok(PINNED_MODEL) or ()),
            "pricing_problem": pricing_problem(_taiwan_date(), model_router.price_per_mtok(PINNED_MODEL)),
            "thinking_config_sent": gemini.thinking_config(PINNED_MODEL),
            "max_output_tokens_sent": gemini.GeminiAgentProvider.MAX_OUTPUT_TOKENS,
            "thinking_allowance_in_bound": THINKING_ALLOWANCE_WHEN_OFF,
            "max_model_calls": MAX_MODEL_CALLS, "budget_usd": BUDGET_USD}


# ---- prepare ----------------------------------------------------------------------------------
def prepare(run_dir: Path) -> int:
    run_dir.mkdir(parents=True, exist_ok=False)
    test_dir = run_dir / "test_files"
    test_dir.mkdir()
    _use_run_data(run_dir)
    workspaces = _set_up_isolation(test_dir)
    from app.security import keystore
    from app.tools import registry

    exposed = set(registry.exposed_tool_names())
    plan = {"task": TASK, "expected_file": str(test_dir / EXPECTED_NAME), "expected_text": EXPECTED_TEXT,
            "scope": SCOPE, "workspaces": [w["path"] for w in workspaces], **_model_and_price(),
            "gemini_key_present": bool(keystore.has_api_key("gemini")),
            "tools_exposed": {t: t in exposed for t in ("desktop_open_app", "desktop_type_text", "desktop_set_text",
                                                        "desktop_save_as", "desktop_snapshot", "desktop_press_key",
                                                        "desktop_close_window")},
            "session_limit_s": SESSION_LIMIT_S}
    _write(run_dir / "plan.json", plan)
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    return 0


# ---- run --------------------------------------------------------------------------------------
def run(run_dir: Path) -> int:
    approval_file = run_dir / "approval.json"
    approval = json.loads(approval_file.read_text(encoding="utf-8")) if approval_file.is_file() else {}
    if approval.get("scope") != SCOPE or approval.get("state") != "unused":
        print("refused: no unused approval for " + SCOPE)
        return 2
    approval.update(state="used", used_at=time.time())
    _write(approval_file, approval)
    test_dir = run_dir / "test_files"
    _use_run_data(run_dir)
    record: dict = {"scope": SCOPE, "task": TASK, "events": [], "started_at": None}

    print(f"[{time.strftime('%H:%M:%S')}] 正在確認電腦沒有鍵盤滑鼠輸入（連續 {QUIET_S:.0f} 秒），這段時間不做任何事。",
          flush=True)
    if not _quiet_for(QUIET_S):
        record["not_started"] = "owner_input_did_not_stop"
        _write(run_dir / "record.json", record)
        return 3
    started = time.time()
    record["started_at"] = started
    _write(run_dir / "run.json", {"started": started, "test_dir": str(test_dir), "pid": os.getpid()})
    owner_before = _owner_windows(started)
    _write(run_dir / "owner_baseline.json", {"count": len(owner_before), "windows": owner_before})
    _set_up_isolation(test_dir)

    from app.agent import cancellation, router
    from app.agent.providers import gemini as gemini_provider
    from app.browser import runtime_router
    from app.desktop import service as desktop
    from app.desktop.drivers import windows_uia
    from app.runtime import api_usage

    iso = Isolation(started, str(test_dir), record=record["events"])

    def cancel() -> None:
        cancellation.request_cancel(CONVERSATION)

    desktop.execute = guard_desktop(desktop.execute, iso, cancel=cancel)
    windows_uia.fill_file_dialog = guard_dialog_fill(windows_uia.fill_file_dialog, iso, cancel=cancel)
    runtime_router.execute = lambda *a, **k: (record["events"].append(
        {"at": time.time(), "event": "harness_refused", "command": "browser"}) or {
        "success": False, "error_type": "outside_this_test", "error_message": "這次測試不使用瀏覽器。"})
    try:
        from PIL import ImageGrab

        def _no_grab(*a, **k):
            raise RuntimeError("no screenshot of the screen in this test")

        ImageGrab.grab = _no_grab
    except Exception:  # noqa: BLE001
        pass
    # One model, at its official price; the run does not start unless the model's metadata
    # was read today and nothing about the price or the provider is in doubt.
    from app.agent import model_router
    from app.agent.providers import retry as provider_retry

    problem = pricing_problem(_taiwan_date(), model_router.price_per_mtok(PINNED_MODEL))
    check_file = run_dir / "model_check.json"
    check = json.loads(check_file.read_text(encoding="utf-8")) if check_file.is_file() else {}
    if not problem and (check.get("problem") is None or check.get("problem") or check.get("model") != PINNED_MODEL):
        problem = "model_check_missing_or_failed:" + str(check.get("problem"))
    if not problem and check.get("date") != _taiwan_date():
        problem = "model_check_not_from_today:" + str(check.get("date"))
    provider, why = router.select_provider()
    if not problem and (provider is None or not isinstance(provider, gemini_provider.GeminiAgentProvider)):
        problem = "no_gemini_brain:" + str(why)
    if not problem and not getattr(provider, "_key", ""):
        problem = "no_gemini_key"
    if problem:
        record["not_started"] = problem
        _write(run_dir / "record.json", record)
        return 3
    pin_provider(provider, router, provider_retry)

    def halted(why: str) -> None:
        iso.stop("model_accounting:" + why)
        cancel()

    gate = SpendGate(PINNED_MODEL, PRICE_PER_MTOK, limit_usd=BUDGET_USD, max_calls=MAX_MODEL_CALLS,
                     time_limit_s=max(0.0, SESSION_LIMIT_S - (time.monotonic() - PROCESS_T0) - 10),
                     on_halt=halted, default_output_bound=int(check.get("outputTokenLimit") or 0))
    install_network_gate(gate, record["events"])
    record["model"] = {"pinned": PINNED_MODEL, "provider_model_now": str(provider.model), "price_per_mtok_usd": list(PRICE_PER_MTOK),
                       "price_source": PRICE_SOURCE, "max_calls": MAX_MODEL_CALLS, "budget_usd": BUDGET_USD,
                       "walk_to_other_models": False, "retry_policy": "off", "metadata": check}

    def owner_moved(what: str) -> None:
        iso.stop("owner_input:" + what)
        cancel()

    watch = OwnerInputWatch(owner_moved)
    if not watch.start():
        record["not_started"] = "owner_input_watch_unavailable:" + watch.failed
        _write(run_dir / "record.json", record)
        return 3
    print(f"[{time.strftime('%H:%M:%S')}] 開始：交給小言自己完成這句話。請不要碰鍵盤和滑鼠。", flush=True)
    t0 = time.monotonic()
    envelope, error = {}, ""
    try:
        envelope = router.handle_chat(TASK, CONVERSATION) or {}
    except Exception as exc:  # noqa: BLE001 - recorded, never retried
        error = f"{type(exc).__name__}: {exc}"
    finally:
        watch.stop()
    elapsed = round(time.monotonic() - t0, 2)

    steps = [{"tool": s.get("tool"), "success": bool(s.get("success")), "verified": bool(s.get("verified")),
              "error_type": s.get("error_type") or "", "summary": str(s.get("summary") or "")[:200]}
             for s in (envelope.get("steps") or [])]
    interventions = []
    if envelope.get("confirmation"):
        interventions.append({"kind": "confirmation_asked", "summary": str(
            (envelope.get("confirmation") or {}).get("summary") or "")[:300]})
    saved_path = test_dir / EXPECTED_NAME
    saved = saved_path.read_bytes() if saved_path.is_file() else None
    # The cost: from each response's own usage metadata (thinking tokens included), and every
    # request whose usage was not read charged at its whole bound. Xiaoyan's own ledger is kept
    # beside it as a cross-check only (it records no thinking tokens).
    record["model"]["other_models_the_app_tried_to_set"] = sorted(set(getattr(provider, "pin_refused_models", [])))
    known = [c for c in gate.calls if c.get("usage")]
    tokens = {f: sum(int(c["usage"].get(f) or 0) for c in known) for f in _USAGE_FIELDS}
    ledger = [r for r in api_usage._rows() if str(r.get("at") or "") >= time.strftime(
        "%Y-%m-%dT%H:%M:%S", time.gmtime(started - 1))]
    verdict = judge(steps, saved, interventions=interventions, stopped=iso.stop_reason or error)
    record.update(
        elapsed_s=elapsed, reply=str(envelope.get("friendly_message") or "")[:600],
        status=envelope.get("status"), steps=steps, model_calls=len(gate.calls), model_call_log=gate.calls,
        usage={"requests_sent": len(gate.calls), "with_usage_read": len(known), "tokens": tokens,
               "model_versions": sorted({c["model_version"] for c in gate.calls if c["model_version"]}),
               "cost_from_responses_usd": round(sum(c["cost_usd"] for c in known), 6),
               "cost_charged_by_gate_usd": round(gate.spent(), 6), "halted": gate.halted,
               "ledger_cross_check": {"rows": len(ledger),
                                      "input_tokens": sum(int(r.get("input_tokens") or 0) for r in ledger),
                                      "output_tokens": sum(int(r.get("output_tokens") or 0) for r in ledger),
                                      "models": sorted({str(r.get("model")) for r in ledger})}},
        test_folder_files=sorted(p.name for p in test_dir.iterdir()),
        saved_sha256=hashlib.sha256(saved).hexdigest() if saved is not None else "",
        own_pids=sorted(iso.own_pids), error=error, verdict=verdict)
    _write(run_dir / "record.json", record)
    print(f"[{time.strftime('%H:%M:%S')}] 結束：{verdict['result']}（{elapsed} 秒，模型 {len(gate.calls)} 次）", flush=True)
    return 0


# ---- cleanup ----------------------------------------------------------------------------------
def cleanup(run_dir: Path) -> int:
    _use_run_data(run_dir)
    import ctypes

    from app.bootstrap import procs
    from app.desktop.drivers import windows_uia as win

    meta_file = run_dir / "run.json"
    out: dict = {"closed": [], "manual_review": [], "completed": False}
    if not meta_file.is_file():
        out.update(completed=True, note="the run never started acting")
        _write(run_dir / "cleanup.json", out)
        return 0
    started = float(json.loads(meta_file.read_text(encoding="utf-8"))["started"])
    record_file = run_dir / "record.json"
    own = (set(json.loads(record_file.read_text(encoding="utf-8")).get("own_pids") or [])
           if record_file.is_file() else set())

    def run_windows() -> list[dict]:
        """Windows of Notepad started during the run, and of processes the run recorded as its
        own (a run that ended abnormally recorded none: then Notepad only). Never a browser,
        never anything older than the run."""
        found = []
        for w in win.list_windows(max_windows=400):
            pid = int(w.get("process_id") or 0)
            name = str(w.get("process_name") or "").lower()
            if not pid or name in _BROWSERS or float(procs.creation_time(pid) or 0.0) < started:
                continue
            if name == "notepad.exe" or pid in own:
                found.append(w)
        return found

    for w in run_windows():
        ctypes.windll.user32.PostMessageW(int(w["window_handle"]), 0x0010, 0, 0)        # WM_CLOSE
        out["closed"].append({"process": w.get("process_name"), "class": w.get("class_name")})
    deadline = time.time() + 8.0
    while time.time() < deadline and run_windows():
        time.sleep(0.3)
    left = run_windows()
    out["manual_review"] = [{"process": w.get("process_name"), "class": w.get("class_name"),
                             "why": "still open after its close request (an unsaved-changes question is never "
                                    "answered here)"} for w in left]
    base = json.loads((run_dir / "owner_baseline.json").read_text(encoding="utf-8")).get("windows", {}) \
        if (run_dir / "owner_baseline.json").is_file() else {}
    now = _owner_windows(started)
    gone = [h for h in base if h not in now]
    out.update(owner_windows={"before": len(base), "now": len(now), "gone": len(gone)},
               completed=not left)
    _write(run_dir / "cleanup.json", out)
    print(json.dumps(out, ensure_ascii=False))
    return 0 if not left else 4


def check_model(run_dir: Path) -> int:
    """No inference: Google's description of the pinned model (models.get), read with the key in
    a header (never in the address, never written anywhere)."""
    _use_run_data(run_dir)
    import urllib.error
    import urllib.request

    from app.providers import http_client_factory
    from app.security import keystore

    key = keystore.get_api_key("gemini") or ""
    out: dict = {"model": PINNED_MODEL, "inference": False, "date": _taiwan_date(), "read_at": time.time()}
    problems = []
    if not key:
        problems.append("no_gemini_key")
    else:
        req = urllib.request.Request(f"https://{GEMINI_HOST}/v1beta/models/{PINNED_MODEL}", method="GET",
                                     headers={"x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=20, context=http_client_factory.urllib_context()) as r:
                meta = json.loads(r.read().decode("utf-8"))
            for k in ("name", "baseModelId", "version", "displayName", "inputTokenLimit", "outputTokenLimit",
                      "supportedGenerationMethods", "thinking", "temperature", "maxTemperature"):
                if k in meta:
                    out[k] = meta[k]
            if meta.get("name") != "models/" + PINNED_MODEL:
                problems.append("name_differs:" + str(meta.get("name")))
            if "generateContent" not in (meta.get("supportedGenerationMethods") or []):
                problems.append("generateContent_not_supported")
        except urllib.error.HTTPError as exc:
            problems.append(f"http_{exc.code}")
        except Exception as exc:  # noqa: BLE001
            problems.append(type(exc).__name__)
    out["problem"] = ",".join(problems)
    _write(run_dir / "model_check.json", out)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if not problems else 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "model", "run", "cleanup"])
    ap.add_argument("--run-dir", required=True, type=Path)
    a = ap.parse_args()
    run_dir = a.run_dir.resolve()
    return {"prepare": prepare, "model": check_model, "run": run, "cleanup": cleanup}[a.cmd](run_dir)


if __name__ == "__main__":
    raise SystemExit(main())
