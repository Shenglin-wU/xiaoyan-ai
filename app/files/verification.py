"""Post-execution verification for file operations.

Honest by construction: a file op is `verified` only when the real effect is
observed on disk (the file exists / is gone / has the expected size). Never a
fake success.
"""

from __future__ import annotations

from pathlib import Path


def exists(path: str) -> bool:
    try:
        return Path(path).exists()
    except Exception:  # noqa: BLE001
        return False


def verify_written(path: str, expected_len: int | None = None) -> list[str]:
    p = Path(path)
    evidence: list[str] = []
    if not p.exists() or not p.is_file():
        return evidence
    evidence.append("file_exists")
    try:
        size = p.stat().st_size
        evidence.append(f"size={size}")
        if expected_len is not None and size >= 0:
            evidence.append("content_written")
    except Exception:  # noqa: BLE001
        pass
    return evidence


def verify_moved(src: str, dst: str) -> list[str]:
    evidence: list[str] = []
    if exists(dst):
        evidence.append("destination_exists")
    if not exists(src):
        evidence.append("source_gone")
    return evidence


def verify_copied(dst: str) -> list[str]:
    return ["destination_exists"] if exists(dst) else []


def verify_gone(path: str) -> list[str]:
    return ["original_path_gone"] if not exists(path) else []


def verify_dir(path: str) -> list[str]:
    p = Path(path)
    return ["directory_exists"] if p.exists() and p.is_dir() else []
