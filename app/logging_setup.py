"""Logging setup + startup banner.

The startup banner prints the full canonical path set so it is always obvious,
on every launch, that the running process points at newxiaoyan and nowhere near
the legacy project.
"""

from __future__ import annotations

import logging
import os
import re
import sys

from app import paths

_CONFIGURED = False

# Redact API keys / tokens that ride in a URL query string (e.g. httpx logs the full
# Gemini request URL "...:generateContent?key=AQ..."). The value is replaced with ***
# so a secret never lands in a log file. Covers the common secret query params.
_SECRET_QS = re.compile(r"(?i)([?&](?:key|api_?key|access_token|token)=)([^&\s\"'#]+)")


def redact_secrets(text: str) -> str:
    return _SECRET_QS.sub(r"\1***", text)


class _RedactFilter(logging.Filter):
    """Scrub query-string secrets from every formatted log record (any logger —
    incl. httpx — propagates to the root handler this is attached to)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            if "=" in msg and ("key=" in msg.lower() or "token=" in msg.lower()):
                record.msg = redact_secrets(msg)
                record.args = ()
        except Exception:  # noqa: BLE001 - logging must never raise
            pass
        return True


def log_file_name() -> str:
    """One log file per process. The server, the orb and the supervisor all wrote to
    logs/app.log through their own RotatingFileHandler; on Windows the rename at rollover
    fails while another process holds the file open, and from then on every record that
    process wrote was lost (installed copy: app.log stopped at 2026-11-23 22:01:08 at
    3,999,947 bytes, nothing after it for four days). The server keeps app.log; the orb
    and the supervisor write their own."""
    main = sys.modules.get("__main__")
    spec = getattr(main, "__spec__", None)
    name = (getattr(spec, "name", "") or "") + " " + " ".join(sys.argv[:1])
    if "app.orb" in name or name.replace("\\", "/").rstrip().endswith("app/orb/__main__.py"):
        return "orb.log"
    if "supervisor" in name:
        return "supervisor.log"
    return "app.log"


from logging.handlers import RotatingFileHandler as _RotatingFileHandler


class SafeRotatingFileHandler(_RotatingFileHandler):
    """A rotating log file whose rollover may fail without the log stopping.

    On Windows the rename at rollover fails while another process holds the file open (a
    second copy of the program, an antivirus scan, a log viewer). The standard handler then
    fails the rollover again for EVERY later record and each one is lost - the installed
    copy's app.log stopped at 2026-11-23 22:01:08 for four days. Here a failed rollover keeps
    writing to the same file, tries rotating again only after `RETRY_S`, and once the file
    has grown past `GIVE_UP_FACTOR` times the limit while still held, moves on to a file of
    this process's own (<name>.<pid>.log) - a record is never dropped for a rollover."""

    RETRY_S = 60.0
    GIVE_UP_FACTOR = 3

    def __init__(self, filename, *args, **kwargs):
        super().__init__(filename, *args, **kwargs)
        self._retry_after = 0.0
        self.rollover_failures = 0

    def shouldRollover(self, record) -> bool:  # noqa: N802 - logging's own name
        import time as _time

        if _time.monotonic() < self._retry_after:
            return False
        try:
            return bool(super().shouldRollover(record))
        except Exception:  # noqa: BLE001 - not knowing the size never stops a record
            return False

    def doRollover(self) -> None:  # noqa: N802
        import time as _time

        try:
            super().doRollover()
            self.rollover_failures = 0
            return
        except OSError:
            self.rollover_failures += 1
            self._retry_after = _time.monotonic() + self.RETRY_S
        # The standard rollover closed the file before the rename failed: open it again to
        # go on writing - or a file of our own once the held one has grown far too big.
        try:
            size = os.path.getsize(self.baseFilename)
        except OSError:
            size = 0
        if self.maxBytes and size >= self.maxBytes * self.GIVE_UP_FACTOR:
            base, ext = os.path.splitext(self.baseFilename)
            if not base.endswith(f".{os.getpid()}"):
                self.baseFilename = f"{base}.{os.getpid()}{ext or '.log'}"
        if self.stream is None:
            try:
                self.stream = self._open()
            except OSError:
                self.stream = None


def setup_logging(level: int = logging.INFO) -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S")
    redact = _RedactFilter()
    root = logging.getLogger()
    root.setLevel(level)

    stream = sys.stderr if os.environ.get("XIAOYAN_JSON_STDOUT") == "1" else sys.stdout
    handler = logging.StreamHandler(stream)
    handler.setFormatter(fmt)
    handler.addFilter(redact)
    root.addHandler(handler)

    # ALSO write to a rotating file — so logs (incl. diagnostics) are captured no matter how
    # the server was started (a stdout redirect to NUL/dev-null would otherwise lose them).
    try:
        paths.LOGS_PATH.mkdir(parents=True, exist_ok=True)
        fileh = SafeRotatingFileHandler(paths.LOGS_PATH / log_file_name(), maxBytes=4_000_000,
                                        backupCount=3, encoding="utf-8")
        fileh.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
        fileh.addFilter(redact)
        root.addHandler(fileh)
    except Exception:  # noqa: BLE001 — a file-handler failure must never break logging
        pass
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)


def print_startup_banner() -> None:
    """Emit the canonical path set required by the project rules (§1.8)."""
    log = get_logger("app.startup")
    paths.assert_not_legacy()  # fail fast if any path leaks into legacy xiaoyan
    summary = paths.summary()
    log.info("=" * 64)
    log.info("小言 AI (Xiaoyan AI) starting up")
    for key, value in summary.items():
        log.info("  %-22s = %s", key, value)
    log.info("=" * 64)
