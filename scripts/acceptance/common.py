"""Shared pieces of the Phase 1 / Phase 2 acceptance runs (2026-12-07).

Everything here is for TEST processes only:
- every run lives in its own folder under <project>/runtime/acceptance_<date>/ (never the
  installed 小言's %LOCALAPPDATA%\\XiaoyanAI data, never the dev tree's runtime/ data);
- a process is stopped only when it is one this run started AND its command line still
  names this run's folder (a recycled PID is never someone else's program);
- outbound network is refused inside the test processes (no AI, no website).
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The second round (2026-12-08) runs in a folder of its own: the first round's records in
# runtime/acceptance_20261207 are evidence and lie outside RUN_DIR, so nothing here can
# write into them (ensure_isolated refuses any folder outside RUN_DIR).
# A later round names its own folder (XIAOYAN_ACCEPTANCE_ROUND=round3_20261209): a folder a
# round has claimed is evidence and never runs again, so every round needs a new one.
import re as _re

RUN_DAY = os.environ.get("XIAOYAN_ACCEPTANCE_ROUND", "") or "round2_20261208"
if not _re.fullmatch(r"round\d+_\d{8}", RUN_DAY):
    raise SystemExit(f"refused: acceptance round name {RUN_DAY!r} must look like round3_20261209")
RUN_DIR = ROOT / "runtime" / f"acceptance_{RUN_DAY}"
REAL_DATA = Path(os.environ.get("LOCALAPPDATA", "")) / "XiaoyanAI"

# Ports of the isolated Phase 2 set-up (the installed 小言 uses 8800 / 8806).
BACKEND_PORT = 8830      # isolated test backend
PROXY_PORT = 8831        # orb -> proxy -> backend (cut to simulate the ball losing the line)
SITE_PORT = 8832         # stand-in website (login check, version) - nothing real
ORB_INSTANCE_PORT = 8836  # the test orb's single-instance lock (the real one is 8806)
ORB_CONTROL_PORT = 8837   # the test orb's harness control (send a message, read the panel)

LOOPBACK = {"127.0.0.1", "localhost", "::1"}

# The ONLY things the harness may ever put into the test ball. Nothing else is sent - not a
# yes, not a go-ahead, not an answer of any wording: a question the ball asks is the owner's
# to answer in person (owner, 2026-12-07). An allow-list, not a list of forbidden words.
# The second one was 「請你慢慢整理一下今天的事」 in round 1: 整理 made it a research task, the
# loop's completion checks asked the model three more times, and the line-cut test never saw
# the work still running when the line went down. Plain requests now; WHEN the work finishes
# is set by the test backend's hold (p2_backend), never by how the model reads the words.
TEST_MESSAGES = ("現在幾點", "請你慢慢想一下今天晚餐吃什麼", "請你慢慢核對一下這週的帳")


def refuse_existing_record(stage_dir: Path) -> Path:
    """A stage runs once in a folder: a record already there is evidence, never overwritten."""
    record = Path(stage_dir) / "record.json"
    if record.exists():
        raise SystemExit(f"refused: {record} already exists - a finished run is evidence, "
                         "start the next round in a new folder")
    return record


def claim_run(stage_dir: Path) -> Path:
    """A stage runs ONCE in a folder, never retried (owner, 2026-12-08).

    refuse_existing_record looked only for a finished record.json: a run that died half-way
    left record.json.partial and could have been started a second time. The claim is an
    O_EXCL marker written before anything starts and never removed - its presence is the
    run having begun, whatever came of it."""
    stage_dir = Path(stage_dir)
    refuse_existing_record(stage_dir)
    if (stage_dir / "record.json.partial").exists():
        raise SystemExit(f"refused: {stage_dir} holds a partial record - this stage already ran")
    claim = stage_dir / "run.claim"
    try:
        fd = os.open(str(claim), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise SystemExit(f"refused: {claim} exists - this stage already began once; "
                         "a new round needs a new folder") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps({"at": now(), "pid": os.getpid()}))
    return claim


# ---- the code the run is pinned to -------------------------------------------------------

PIN_FILE = RUN_DIR / "pin.json"
PINNED_PATHS = ("app", "scripts/acceptance")


def _git(*args: str) -> str:
    import subprocess

    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True,
                          encoding="utf-8").stdout


def code_fingerprint() -> dict:
    """sha256 over the bytes ON DISK of every tracked file under app/ and scripts/acceptance/,
    plus whether anything there differs from HEAD or is untracked .py (pycache excluded)."""
    import hashlib

    h = hashlib.sha256()
    files = sorted(f for f in _git("ls-files", *PINNED_PATHS).splitlines() if f)
    for rel in files:
        p = ROOT / rel
        h.update(rel.encode("utf-8") + b"\0")
        h.update(p.read_bytes() if p.exists() else b"<missing>")
        h.update(b"\0")
    untracked = [f for f in _git("ls-files", "--others", "--exclude-standard", *PINNED_PATHS).splitlines()
                 if f.endswith(".py")]
    changed = [f for f in _git("diff", "--name-only", "HEAD", "--", *PINNED_PATHS).splitlines() if f]
    return {"commit": _git("rev-parse", "HEAD").strip(), "sha256": h.hexdigest(), "files": len(files),
            "uncommitted": changed, "untracked_py": untracked}


def write_pin() -> dict:
    fp = code_fingerprint()
    if fp["uncommitted"] or fp["untracked_py"]:
        raise SystemExit(f"refused to pin: uncommitted {fp['uncommitted']} untracked {fp['untracked_py']}")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    write_json(PIN_FILE, {**fp, "pinned_at": now()})
    return fp


def verify_pin() -> dict:
    """The run starts only on exactly the pinned code (commit AND bytes on disk)."""
    if not PIN_FILE.exists():
        raise SystemExit("refused: no pin.json - prepare the round first")
    pin = json.loads(PIN_FILE.read_text(encoding="utf-8"))
    fp = code_fingerprint()
    problems = []
    if fp["commit"] != pin.get("commit"):
        problems.append(f"commit {fp['commit'][:8]} != pinned {str(pin.get('commit'))[:8]}")
    if fp["sha256"] != pin.get("sha256"):
        problems.append("code on disk differs from the pinned fingerprint")
    if fp["uncommitted"] or fp["untracked_py"]:
        problems.append(f"uncommitted {fp['uncommitted']} untracked {fp['untracked_py']}")
    if problems:
        raise SystemExit("refused: " + "; ".join(problems))
    return fp


def isolation_problem(path: Path) -> str:
    """Why this folder may not hold test data ("" when it may). Nothing is created."""
    p = Path(path).resolve()
    if not str(p).startswith(str(RUN_DIR.resolve())):
        return f"{p} is not inside {RUN_DIR}"
    real = REAL_DATA.resolve() if str(REAL_DATA) else None
    if real and (str(p).startswith(str(real)) or str(real).startswith(str(p))):
        return f"{p} touches the installed 小言's data"
    return ""


def inside(path, folder) -> bool:
    """Is `path` this folder or a folder under it? (False for an empty path.)"""
    if not str(path or "").strip():
        return False
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def ensure_isolated(path: Path) -> Path:
    """Refuse any folder that is, holds or lies inside real 小言 data."""
    p = Path(path).resolve()
    why = isolation_problem(p)
    if why:
        raise SystemExit(f"refused: {why}")
    p.mkdir(parents=True, exist_ok=True)
    return p


def block_outbound_network(log: list | None = None) -> None:
    """Refuse every connection that is not to this computer (no AI, no website)."""
    real_connect = socket.socket.connect
    real_create = socket.create_connection

    def _host(address) -> str:
        try:
            return str(address[0])
        except Exception:  # noqa: BLE001
            return str(address)

    def connect(self, address):
        host = _host(address)
        if self.family in (socket.AF_INET, socket.AF_INET6) and host not in LOOPBACK:
            if log is not None:
                log.append(host)
            raise ConnectionRefusedError(f"acceptance run: outbound connection to {host} refused")
        return real_connect(self, address)

    def create_connection(address, *a, **kw):
        host = _host(address)
        if host not in LOOPBACK:
            if log is not None:
                log.append(host)
            raise ConnectionRefusedError(f"acceptance run: outbound connection to {host} refused")
        return real_create(address, *a, **kw)

    connect._acceptance_block = True
    create_connection._acceptance_block = True
    socket.socket.connect = connect
    socket.create_connection = create_connection


# TEST-NET-1 (RFC 5737): an address that is never anyone's. The block answers before any
# packet is made, and the self-test below asks only when the block is known to be in place.
SELF_TEST_HOST = "192.0.2.1"
_REFUSED_BY_BLOCK = "acceptance run: outbound connection"


def outbound_block_self_test() -> dict:
    """In a process that called block_outbound_network: are both ways of connecting to an
    outside address refused by the block itself? Without the block nothing is tried."""
    installed = bool(getattr(socket.socket.connect, "_acceptance_block", False)
                     and getattr(socket.create_connection, "_acceptance_block", False))
    out: dict = {"installed": installed}
    if not installed:
        out["ok"] = False
        return out

    def by_create():
        socket.create_connection((SELF_TEST_HOST, 9), timeout=0.2).close()

    def by_connect():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.settimeout(0.2)
            s.connect((SELF_TEST_HOST, 9))
        finally:
            s.close()

    for name, attempt in (("create_connection", by_create), ("socket_connect", by_connect)):
        try:
            attempt()
            out[name] = "connected"
        except ConnectionRefusedError as exc:
            out[name] = "refused_by_block" if _REFUSED_BY_BLOCK in str(exc) else "refused_by_something_else"
        except OSError as exc:
            out[name] = "not_refused_by_block:" + type(exc).__name__
    out["ok"] = out["create_connection"] == out["socket_connect"] == "refused_by_block"
    return out


def outbound_block_works() -> dict:
    """Before anything starts: does the block refuse an outside address? The block is put on
    this process only for the question and taken off again."""
    real_connect, real_create = socket.socket.connect, socket.create_connection
    try:
        block_outbound_network([])
        return outbound_block_self_test()
    finally:
        socket.socket.connect, socket.create_connection = real_connect, real_create


def refuse_browser_launch(log: list) -> None:
    """A test process opens no browser and no file with its program: the standard ways of
    doing so answer 「no」 and are written down (what was asked for is not kept)."""
    import webbrowser

    def refused(kind: str):
        def _refuse(*a, **kw):
            log.append({"kind": kind, "at": now()})
            return False
        _refuse._acceptance_refusal = True
        return _refuse

    for name in ("open", "open_new", "open_new_tab"):
        setattr(webbrowser, name, refused("webbrowser." + name))
    if hasattr(os, "startfile"):
        os.startfile = refused("os.startfile")


def port_free(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


# ---- processes this run started ----------------------------------------------------

def _pids_file(folder: Path) -> Path:
    return folder / "pids.json"


def note_process(folder: Path, name: str, pid: int) -> None:
    from app.bootstrap import procs

    f = _pids_file(folder)
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    data[name] = {"pid": int(pid), "created": procs.creation_time(int(pid)),
                  "cmd": procs.command_line(int(pid))[:400]}
    f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def recorded(folder: Path) -> dict:
    f = _pids_file(folder)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def still_ours(folder: Path, name: str) -> int:
    """The PID of a process this run started, only while it is still that process."""
    from app.bootstrap import procs

    rec = recorded(folder).get(name) or {}
    pid = int(rec.get("pid") or 0)
    if not pid:
        return 0
    if abs(procs.creation_time(pid) - float(rec.get("created") or 0)) > 1.0:
        return 0
    if str(folder.resolve()).lower() not in procs.command_line(pid).lower():
        return 0
    return pid


def stop_ours(folder: Path, name: str) -> str:
    from app.bootstrap import procs

    pid = still_ours(folder, name)
    if not pid:
        return "not_running"
    ended = procs.terminate_tree(pid)
    return f"stopped {len(ended)} process(es)"


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def python_exe() -> str:
    venv = ROOT / ".venv" / "Scripts" / "python.exe"
    return str(venv if venv.exists() else Path(sys.executable))
