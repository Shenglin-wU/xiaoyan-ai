"""Host OS detection — the ONE place platform branches are named.

小言 runs on Windows today; the macOS port adds `darwin` backends behind this
helper. Nothing here imports OS-specific APIs, so it is safe to import anywhere
(including at module load on any platform). New cross-platform code should branch
on these helpers instead of scattering `sys.platform == "win32"` string checks.
"""
from __future__ import annotations

import sys

WINDOWS = "windows"
MACOS = "macos"
LINUX = "linux"
UNKNOWN = "unknown"


def name() -> str:
    p = sys.platform
    if p.startswith("win"):
        return WINDOWS
    if p == "darwin":
        return MACOS
    if p.startswith("linux"):
        return LINUX
    return UNKNOWN


def is_windows() -> bool:
    return name() == WINDOWS


def is_mac() -> bool:
    return name() == MACOS


def is_linux() -> bool:
    return name() == LINUX


def label() -> str:
    """Human label for diagnostics/UI (Traditional Chinese)."""
    return {WINDOWS: "Windows", MACOS: "macOS", LINUX: "Linux"}.get(name(), "未知系統")
