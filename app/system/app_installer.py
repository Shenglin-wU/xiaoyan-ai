"""Find and install Windows programs through winget, the package manager Windows ships.

Owner (2026-10-09): 「假如要做一件任務但需要另外一個程式才能正確完成，小言會問使用者需要
哪些程式，使用者同意後小言自己下載安裝使用」. A program is fetched from ONE place only -
the winget community repository Microsoft runs (`--source winget`), never a download
link found on a web page - and only after the owner said yes (safety: `install_app`,
high risk, asked every time). The installer's own Windows permission prompt (UAC) is
the owner's to answer; nothing here goes around it.

Output is read the way winget prints it on this machine: a table aligned by DISPLAY
width (a CJK character is two columns), and `key: value` lines in the Windows display
language - both the Chinese and the English keys are read.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
import unicodedata
from typing import Any, Callable, Optional

_COMMON = ["--accept-source-agreements", "--disable-interactivity"]
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_+]{1,120}$")
# winget's "no package found" (APPINSTALLER_CLI_ERROR_NO_APPLICATIONS_FOUND).
_NOT_FOUND = (-1978335212, 0x8A150014)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def valid_id(package_id: str) -> bool:
    return bool(_ID_RE.match(package_id or ""))


_AVAILABLE: dict[str, object] = {"value": None, "at": 0.0}
_AVAILABLE_FOR_S = 600.0


def available() -> bool:
    """winget is there. Asked once per ten minutes: three tools check it whenever the
    tool list is built, and each `winget --version` took ~125 ms, so every turn waited
    0.4-0.8 s for it before the model started (review, 2026-10-21)."""
    import time

    if _AVAILABLE["value"] is not None and time.monotonic() - float(_AVAILABLE["at"]) < _AVAILABLE_FOR_S:
        return bool(_AVAILABLE["value"])
    try:
        ok = _run(["--version"], timeout=20)[0] == 0
    except Exception:  # noqa: BLE001 - no winget is "not available", never a crash
        ok = False
    _AVAILABLE.update(value=ok, at=time.monotonic())
    return ok


def _run(args: list[str], timeout: int = 90) -> tuple[int, str]:
    p = subprocess.run(["winget", *args], capture_output=True, timeout=timeout,
                       creationflags=_NO_WINDOW)
    text = p.stdout.decode("utf-8", errors="replace")
    if not text.strip():
        text = p.stderr.decode("utf-8", errors="replace")
    return p.returncode, text


def _width(ch: str) -> int:
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _cut(line: str, start: int, end: Optional[int]) -> str:
    """The part of a line between two DISPLAY columns."""
    out, col = [], 0
    for ch in line:
        w = _width(ch)
        if col >= start and (end is None or col + w <= end):
            out.append(ch)
        col += w
    return "".join(out).strip()


def _columns(header: str) -> list[int]:
    """Display columns where the header's words start."""
    starts, col, prev_space = [], 0, True
    for ch in header:
        if not ch.isspace() and prev_space:
            starts.append(col)
        prev_space = ch.isspace()
        col += _width(ch)
    return starts


def _table(text: str) -> list[list[str]]:
    lines = text.replace("\r", "").split("\n")
    for i, line in enumerate(lines):
        if set(line.strip()) == {"-"} and i > 0:
            cols = _columns(lines[i - 1])
            rows = []
            for row in lines[i + 1:]:
                if not row.strip():
                    continue
                cells = [_cut(row, a, b) for a, b in zip(cols, cols[1:] + [None])]
                rows.append(cells)
            return rows
    return []


def search(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Packages in the winget repository that match the words."""
    code, text = _run(["search", query, "--source", "winget", *_COMMON], timeout=90)
    if code != 0:
        return []
    out = []
    for cells in _table(text):
        if len(cells) < 3 or not valid_id(cells[1]):
            continue
        out.append({"name": cells[0], "id": cells[1], "version": cells[2],
                    "match": cells[3] if len(cells) > 3 else ""})
        if len(out) >= limit:
            break
    return out


def is_installed(package_id: str, name: str = "") -> bool:
    """On this machine already? By the package id, and by the program's NAME: a program
    installed outside winget is often matched to another id (this machine's Chrome is
    listed as Google.Chrome.Beta.EXE), and installing it a second time is the mistake
    the check exists to prevent."""
    if valid_id(package_id):
        code, _ = _run(["list", "--id", package_id, "--exact", *_COMMON], timeout=90)
        if code == 0:
            return True
    if name and len(name.strip()) >= 2:
        code, _ = _run(["list", "--name", name.strip(), "--exact", *_COMMON], timeout=90)
        return code == 0
    return False


_KEYS = {
    "publisher": ("發行者", "Publisher"),
    "description": ("描述", "Description"),
    "homepage": ("首頁", "Homepage"),
    "license": ("授權", "License"),
    "version": ("版本", "Version"),
}
_FOUND_RE = re.compile(r"^(?:找到|Found)\s+(.+?)\s+\[([^\]]+)\]\s*$", re.M)


def details(package_id: str) -> Optional[dict[str, str]]:
    """What the owner should hear before saying yes: name, publisher, licence, page."""
    if not valid_id(package_id):
        return None
    code, text = _run(["show", "--id", package_id, "--exact", "--source", "winget", *_COMMON],
                      timeout=90)
    if code != 0:
        return None
    found = _FOUND_RE.search(text)
    info = {"name": found.group(1) if found else package_id,
            "id": found.group(2) if found else package_id}
    lines = text.replace("\r", "").split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^(\S[^:：]*?)\s*[:：]\s*(.*)$", line)
        if not m:
            continue
        key, value = m.group(1).strip(), m.group(2).strip()
        for field, names in _KEYS.items():
            if key in names and field not in info:
                if not value and field == "description":
                    nxt = [x.strip() for x in lines[i + 1:i + 4] if x.startswith("  ") and x.strip()]
                    value = " ".join(nxt)
                info[field] = value[:300]
    url = re.search(r"https?://\S+?\.(?:exe|msi|msix|msixbundle|appx|zip)\b", text, re.I)
    if url:
        info["installer_url"] = url.group(0)
    return info


def installer_mb(url: str, timeout: float = 6.0) -> int:
    """The installer's size in MB from its own server's headers (nothing is downloaded);
    0 when the server does not say."""
    if not url:
        return 0
    try:
        import urllib.request

        from app.providers import http_client_factory

        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout,
                                    context=http_client_factory.urllib_context()) as r:
            return int(int(r.headers.get("Content-Length") or 0) / (1024 * 1024))
    except Exception:  # noqa: BLE001 - the size is a courtesy, never a reason to stop
        return 0


# An install that runs on after the reply. 2026-11-02, another computer: 「幫我安裝」
# CapCut (a 560 MB installer) held the whole turn with nothing on screen, and the owner
# read it as stuck. A short install still answers in the turn; a long one keeps going
# here and says when it is done.
_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()


def start_install(package_id: str, on_done: Optional[Callable[[dict], None]] = None) -> dict[str, Any]:
    """Begin installing in a thread; returns the job ({done: Event, result, started_at}).
    The same package asked again while it installs gets the running job."""
    with _JOBS_LOCK:
        job = _JOBS.get(package_id)
        if job and not job["done"].is_set():
            return job
        job = {"package_id": package_id, "done": threading.Event(), "result": None,
               "started_at": time.time(), "on_done": on_done}
        _JOBS[package_id] = job

    def run() -> None:
        try:
            job["result"] = install(package_id)
        except Exception as exc:  # noqa: BLE001 - a crash is a failed install, said so
            job["result"] = {"ok": False, "reason": f"install_error:{type(exc).__name__}"}
        job["done"].set()
        hook = job.get("on_done")
        if hook:
            try:
                hook(job["result"])
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=run, name=f"xiaoyan-install-{package_id}", daemon=True).start()
    return job


def running_install(package_id: str) -> Optional[dict[str, Any]]:
    job = _JOBS.get(package_id)
    return job if job and not job["done"].is_set() else None


def install(package_id: str, timeout: int = 900) -> dict[str, Any]:
    """Install one package from the winget repository, then check it is really there."""
    if not valid_id(package_id):
        return {"ok": False, "reason": "invalid_package_id"}
    info = details(package_id) or {}
    name = info.get("name", "")
    if is_installed(package_id, name):
        return {"ok": True, "already": True, "verified": True, "name": name}
    try:
        code, text = _run(["install", "--id", package_id, "--exact", "--source", "winget",
                           "--silent", "--accept-package-agreements", *_COMMON], timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "install_timeout"}
    verified = is_installed(package_id, name)
    if verified:
        try:
            from app.desktop import installed_apps

            installed_apps.scan(force=True)      # so 「打開它」 finds it right away
        except Exception:  # noqa: BLE001
            pass
    tail = " ".join(text.replace("\r", "").split("\n")[-4:]).strip()[:300]
    return {"ok": verified, "verified": verified, "exit_code": code, "output_tail": tail, "name": name,
            "reason": "" if verified else _reason(code, text)}


def installed_matches(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Programs on this machine whose name or id matches the words (winget list sees
    programs installed any way, not only through winget)."""
    q = (query or "").strip()
    if len(q) < 2:
        return []
    code, text = _run(["list", "--query", q, *_COMMON], timeout=90)
    if code != 0:
        return []
    out = []
    for cells in _table(text):
        if len(cells) >= 2 and cells[1]:
            out.append({"name": cells[0], "id": cells[1], "version": cells[2] if len(cells) > 2 else ""})
        if len(out) >= limit:
            break
    return out


def uninstall(package_id: str, name: str = "", timeout: int = 900) -> dict[str, Any]:
    """Remove one installed program, then check it is really gone."""
    if not package_id or len(package_id) > 200 or any(c in package_id for c in "\"&|<>^%\n"):
        return {"ok": False, "reason": "invalid_package_id"}
    try:
        code, text = _run(["uninstall", "--id", package_id, "--exact", "--silent", *_COMMON], timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "uninstall_timeout"}
    still = _run(["list", "--id", package_id, "--exact", *_COMMON], timeout=90)[0] == 0
    if not still:
        try:
            from app.desktop import installed_apps

            installed_apps.scan(force=True)
        except Exception:  # noqa: BLE001
            pass
    tail = " ".join(text.replace("\r", "").split("\n")[-3:]).strip()[:300]
    return {"ok": not still, "verified": not still, "exit_code": code, "name": name or package_id,
            "output_tail": tail, "reason": "" if not still else _reason(code, text)}


def _reason(code: int, text: str) -> str:
    low = (text or "").lower()
    if code in _NOT_FOUND:
        return "package_not_found"
    if "cancel" in low or "取消" in text or code in (1223, -2147023673):
        return "permission_declined"           # the owner said no to Windows' prompt
    if "hash" in low or "雜湊" in text:
        return "installer_hash_mismatch"
    return "install_failed"
