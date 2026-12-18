"""Client for the persistent MeloTTS daemon (low-latency conversational speak).

The main app keeps ONE long-lived MeloTTS daemon (in the isolated venv) alive so spoken
replies don't pay the ~8 s model-load cost every time. This module is the process-wide
singleton facade: it lazy-spawns the daemon, sends a synthesis request, and reads the
response — serialized under a lock (MeloTTS isn't concurrent), restarting the daemon if it
dies. A background reader thread drains the daemon's stdout into a queue so reads can time
out instead of hanging.

Honest: `available()` is the same on-disk engine check as the one-shot bridge; a synth
failure / dead daemon returns {"ok": False, "error": ...} so the caller can fall back to a
one-shot subprocess or the SAPI provider — it never fabricates audio. The heavy engine
never enters the main `.venv`; only this thin controller runs here.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from pathlib import Path
from typing import Optional

from app.logging_setup import get_logger
from app.voice.tts import melo_bridge

logger = get_logger("app.voice.tts.melo_daemon_client")

# Model load can take ~8 s the first time (cold disk/cache); allow generous headroom.
STARTUP_TIMEOUT = 90.0
SYNTH_TIMEOUT = 120.0


def _daemon_script() -> Path:
    return Path(__file__).resolve().parent / "melo_daemon.py"


class _MeloDaemon:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._q: "queue.Queue[str]" = queue.Queue()
        self._reader: Optional[threading.Thread] = None
        self._rid = 0
        self._ready = False

    # ── lifecycle ────────────────────────────────────────────────────────────
    def available(self) -> bool:
        """Pure on-disk check (isolated venv python + daemon script present)."""
        try:
            return melo_bridge.melo_python().is_file() and _daemon_script().is_file()
        except Exception:  # noqa: BLE001
            return False

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None and self._ready

    def _drain_reader(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:            # type: ignore[union-attr]
                self._q.put(line)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._q.put("")                     # EOF sentinel

    def _spawn(self) -> dict:
        self._teardown()
        if not self.available():
            return {"ok": False, "error": "melotts_engine_not_installed"}
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
                   HF_HOME=str(melo_bridge.hf_home()),
                   HF_HUB_DISABLE_SYMLINKS_WARNING="1")
        try:
            proc = subprocess.Popen(
                [str(melo_bridge.melo_python()), str(_daemon_script())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,       # MeloTTS chatter → discarded
                text=True, encoding="utf-8", errors="replace", env=env, bufsize=1)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"spawn_failed:{type(e).__name__}:{e}"}
        self._proc = proc
        self._q = queue.Queue()
        self._reader = threading.Thread(target=self._drain_reader, args=(proc,), daemon=True)
        self._reader.start()
        # Wait for the {"ready": true} handshake (model loaded).
        ready = self._read_json(STARTUP_TIMEOUT)
        if not ready or not ready.get("ready"):
            err = (ready or {}).get("error", "daemon_no_ready")
            self._teardown()
            return {"ok": False, "error": f"daemon_load_failed:{err}"}
        self._ready = True
        logger.info("MeloTTS daemon ready (lang=%s)", ready.get("language"))
        return {"ok": True}

    def _read_json(self, timeout: float) -> Optional[dict]:
        """Read the next JSON object line from the daemon, or None on timeout/EOF."""
        try:
            line = self._q.get(timeout=timeout)
        except queue.Empty:
            return None
        if line == "":                            # EOF sentinel
            return None
        try:
            data = json.loads(line.strip())
            return data if isinstance(data, dict) else None
        except Exception:  # noqa: BLE001
            return None

    def _teardown(self) -> None:
        self._ready = False
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        self._proc = None

    # ── API ──────────────────────────────────────────────────────────────────
    def warm_up(self) -> dict:
        """Spawn + load the model now (e.g. when the user turns voice-reply on) so the
        first spoken reply is fast. Idempotent."""
        with self._lock:
            if self._alive():
                return {"ok": True, "already_ready": True}
            return self._spawn()

    def synthesize(self, text: str, out_path: str, *, speed: float = 1.0,
                   speaker: str = "") -> dict:
        """Synthesize `text` → `out_path` via the persistent daemon. Returns
        {"ok": True, "out", "bytes"} or {"ok": False, "error": ...}. Restarts the
        daemon once if it had died."""
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "empty_text"}
        with self._lock:
            if not self._alive():
                spawned = self._spawn()
                if not spawned.get("ok"):
                    return spawned
            self._rid += 1
            rid = self._rid
            req = json.dumps({"id": rid, "text": text, "out": out_path,
                              "speed": speed, "speaker": speaker}, ensure_ascii=False)
            try:
                self._proc.stdin.write(req + "\n")   # type: ignore[union-attr]
                self._proc.stdin.flush()             # type: ignore[union-attr]
            except Exception as e:  # noqa: BLE001 — pipe broke; report, drop daemon
                self._teardown()
                return {"ok": False, "error": f"write_failed:{type(e).__name__}:{e}"}
            # Read responses until ours (id match) or timeout.
            while True:
                resp = self._read_json(SYNTH_TIMEOUT)
                if resp is None:
                    self._teardown()
                    return {"ok": False, "error": "synthesize_timeout_or_dead"}
                if resp.get("id") == rid or "id" not in resp:
                    return resp

    def shutdown(self) -> None:
        with self._lock:
            self._teardown()


# Process-wide singleton.
_DAEMON = _MeloDaemon()


def available() -> bool:
    return _DAEMON.available()


def warm_up() -> dict:
    return _DAEMON.warm_up()


def synthesize(text: str, out_path: str, *, speed: float = 1.0, speaker: str = "") -> dict:
    return _DAEMON.synthesize(text, out_path, speed=speed, speaker=speaker)


def shutdown() -> None:
    _DAEMON.shutdown()
