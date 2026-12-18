"""Artifact store (開發指令 Phase 2, §七) — filesystem-backed, JSON-indexed.

Files live under ARTIFACTS_PATH/store/<artifact_id>/<name>; metadata lives in a
single index.json. Thread-safe, dynamic paths only. Creating an artifact returns
the metadata; the raw bytes never go back to the LLM or into chat JSON.
"""

from __future__ import annotations

import json
import mimetypes
import os
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.artifacts import model
from app.artifacts.model import Artifact
from app.logging_setup import get_logger

logger = get_logger("app.artifacts.store")

_LOCK = threading.RLock()
_STORE_DIR = paths.ARTIFACTS_PATH / "store"
_INDEX = paths.ARTIFACTS_PATH / "index.json"


def _ensure() -> None:
    _STORE_DIR.mkdir(parents=True, exist_ok=True)


class IndexUnavailable(RuntimeError):
    """index.json exists but could not be read (I/O), so it must not be rewritten."""


def _read_index_text() -> Optional[str]:
    """The index text, None when there is no index yet. Retries a transient
    read error (an antivirus scan holding the file) before giving up."""
    last: Optional[OSError] = None
    for attempt in range(3):
        try:
            return _INDEX.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            last = exc
            time.sleep(0.05 * (attempt + 1))
    raise IndexUnavailable(f"artifact index unreadable: {type(last).__name__}")


def _rebuild_from_disk() -> dict[str, dict]:
    """Re-index what can be recovered: every file copied into the store keeps its
    artifact id as its folder name. Task ids and in-place indexed files cannot be
    recovered; a recovered entry is marked sensitive (token-only) because whether
    it was is unknown."""
    idx: dict[str, dict] = {}
    if not _STORE_DIR.is_dir():
        return idx
    for folder in _STORE_DIR.iterdir():
        if not folder.is_dir() or not folder.name.startswith("art_"):
            continue
        files = [f for f in folder.iterdir() if f.is_file()]
        if len(files) != 1:
            continue
        f = files[0]
        try:
            st = f.stat()
        except OSError:
            continue
        mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        idx[folder.name] = Artifact(
            artifact_id=folder.name, task_id="", type=model.FILE, name=f.name,
            mime_type=mime, size=st.st_size, local_path=str(f), created_at=st.st_mtime,
            sensitive=True).to_dict()
    return idx


def _load() -> dict[str, dict]:
    """The index. A corrupt index.json used to load as {} and the next write then
    replaced the whole index with one entry, silently orphaning every artifact.
    Now the bad file is moved aside (index.json.corrupt-<ts>) and the index is
    rebuilt from the files on disk and written back."""
    with _LOCK:
        raw = _read_index_text()
        if raw is None:
            return {}
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("index is not an object")
            return data
        except ValueError:
            pass
        aside = _INDEX.with_name(f"{_INDEX.name}.corrupt-{int(time.time())}")
        try:
            os.replace(_INDEX, aside)
        except OSError as exc:
            logger.error("artifact index is corrupt and could not be moved aside: %s",
                         type(exc).__name__)
            raise IndexUnavailable("artifact index corrupt") from exc
        rebuilt = _rebuild_from_disk()
        logger.error("artifact index was corrupt; moved to %s and rebuilt %d entries from disk",
                     aside.name, len(rebuilt))
        _save(rebuilt)
        return rebuilt


def _load_for_read() -> dict[str, dict]:
    try:
        return _load()
    except IndexUnavailable as exc:
        logger.warning("%s", exc)
        return {}


def _save(idx: dict[str, dict]) -> None:
    """Write the whole index atomically (temp file + os.replace), so a crash or a
    concurrent reader never sees half an index."""
    _ensure()
    from app.files import atomic

    with _LOCK:
        atomic.write_text(_INDEX, json.dumps(idx, ensure_ascii=False, indent=2))


def _new_id() -> str:
    return "art_" + uuid.uuid4().hex[:16]


def _put(art: Artifact) -> Artifact:
    with _LOCK:
        idx = _load()
        idx[art.artifact_id] = art.to_dict()
        _save(idx)
    return art


def create_from_bytes(task_id: str, name: str, data: bytes, *, type: str = model.FILE,
                      mime_type: str = "application/octet-stream", sensitive: bool = False,
                      ttl_s: Optional[int] = None, allowed_devices: Optional[list] = None) -> Artifact:
    _ensure()
    aid = _new_id()
    dest_dir = _STORE_DIR / aid
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (name or "artifact.bin")
    dest.write_bytes(data)
    return _put(Artifact(
        artifact_id=aid, task_id=task_id, type=type, name=dest.name, mime_type=mime_type,
        size=len(data), local_path=str(dest), sensitive=sensitive,
        expires_at=(time.time() + ttl_s) if ttl_s else None,
        allowed_devices=allowed_devices or []))


def create_from_path(task_id: str, source_path: str, *, type: str = model.FILE,
                     name: str = "", mime_type: str = "application/octet-stream",
                     sensitive: bool = False, ttl_s: Optional[int] = None) -> Optional[Artifact]:
    """Copy a file into the store and index the copy.

    For a file 小言 must hand back but may not index where it lies -- a download in a
    Downloads folder the user never registered. Indexing it in place would need that
    folder to be an allowed root, and widening the roots is exactly what
    _registerable exists to prevent; a copy inside the store needs nothing widened.

    Streamed with shutil, never read into memory: the files this exists for are
    videos, and create_from_bytes would hold a whole one in RAM to write it out.
    """
    import shutil

    source = Path(source_path)
    if not source.is_file():
        return None
    _ensure()
    aid = _new_id()
    dest_dir = _STORE_DIR / aid
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (name or source.name)
    shutil.copy2(str(source), str(dest))
    return _put(Artifact(
        artifact_id=aid, task_id=task_id, type=type, name=dest.name, mime_type=mime_type,
        size=dest.stat().st_size, local_path=str(dest), sensitive=sensitive,
        expires_at=(time.time() + ttl_s) if ttl_s else None))


def create_text(task_id: str, name: str, text: str, *, type: str = model.TEXT,
                sensitive: bool = False, ttl_s: Optional[int] = None) -> Artifact:
    return create_from_bytes(task_id, name, (text or "").encode("utf-8"), type=type,
                             mime_type="text/plain; charset=utf-8", sensitive=sensitive, ttl_s=ttl_s)


def create_url(task_id: str, name: str, url_value: str, *, sensitive: bool = False) -> Artifact:
    aid = _new_id()
    return _put(Artifact(artifact_id=aid, task_id=task_id, type=model.URL, name=name or url_value,
                         mime_type="text/uri-list", url_value=url_value, sensitive=sensitive))


def _registerable(path: str, made_here: bool = False) -> bool:
    """A file may be indexed as an artifact ONLY if it lives under a safe root
    (artifact store / uploads / output workspace / authorized workspace) and is not a
    forbidden path. Prevents a tool result carrying a sensitive `local_path` from turning
    the token'd download endpoint into an arbitrary-file reader."""
    try:
        from app import paths
        from app.agent import safety

        if safety.is_forbidden_path(path):
            return False
        roots = [str(paths.ARTIFACTS_PATH), str(paths.UPLOADS_PATH), str(paths.OUTPUT_WORKSPACE_PATH)]
        try:
            from app.db import database

            roots += database.workspace_roots(["organize", "output"])
        except Exception:  # noqa: BLE001
            pass
        if safety.within_workspace(path, roots):
            return True
        if not made_here:
            # A file 小言 did not make (a browser download) is copied into the store
            # instead (tools/files): it may be moved or deleted where it lies.
            return False
        # Where 小言 may SAVE a new file (the owner's Desktop / Documents / Videos…,
        # workspace_policy.can_create_new) it may also hand that file back - but only a
        # file written in the last hour, i.e. the one it just made. Every film and cover
        # saved to the owner's Desktop folder 剪影片 was refused here (「outside allowed
        # roots」) and reached the owner with no link, because the two rules disagreed.
        # 小言's own project tree is not one of the owner's folders, even on a Desktop.
        from app.files import workspace_policy

        if safety.within_workspace(path, [str(paths.PROJECT_ROOT)]):
            return False
        return (workspace_policy.can_create_new(path)
                and time.time() - Path(path).stat().st_mtime < 3600)
    except Exception:  # noqa: BLE001 — on any doubt, refuse to index
        return False


def register_existing(task_id: str, local_path: str, *, type: str = model.FILE,
                      name: str = "", mime_type: str = "application/octet-stream",
                      sensitive: bool = False, ttl_s: Optional[int] = None,
                      made_here: bool = False) -> Optional[Artifact]:
    """Index a file that already exists on disk (e.g. a screenshot saved by a tool)
    WITHOUT copying it. Returns None if missing OR outside the allowed roots (security).
    `made_here`: one of 小言's own tools just made it (a film, a cover, a document)."""
    p = Path(local_path)
    if not p.exists() or not p.is_file():
        return None
    if not _registerable(str(p), made_here):
        logger.warning("refused to index artifact outside allowed roots: %s", p.name)
        return None
    aid = _new_id()
    return _put(Artifact(
        artifact_id=aid, task_id=task_id, type=type, name=name or p.name, mime_type=mime_type,
        size=p.stat().st_size, local_path=str(p.resolve()), sensitive=sensitive,
        expires_at=(time.time() + ttl_s) if ttl_s else None))


def get(artifact_id: str) -> Optional[Artifact]:
    with _LOCK:
        d = _load_for_read().get(artifact_id)
    return Artifact.from_dict(d) if d else None


def list_for_task(task_id: str) -> list[Artifact]:
    with _LOCK:
        idx = _load_for_read()
    arts = [Artifact.from_dict(d) for d in idx.values() if d.get("task_id") == task_id]
    return sorted(arts, key=lambda a: a.created_at)


def _within_our_artifact_dirs(p: Path) -> bool:
    """True 只在檔案位於我們自己的 artifact 產出目錄內(截圖/生成/store)——絕不刪
    使用者上傳或工作區的檔案(那些只是被就地索引,不歸我們刪)。"""
    from app import paths
    roots = [_STORE_DIR, paths.SCREENSHOTS_PATH, paths.ARTIFACTS_PATH / "generated"]
    try:
        rp = p.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            rp.relative_to(root.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def delete(artifact_id: str) -> bool:
    with _LOCK:
        idx = _load()
        d = idx.pop(artifact_id, None)
        if d is None:
            return False
        _save(idx)
    # remove the stored folder (create_from_bytes path)
    folder = _STORE_DIR / artifact_id
    try:
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass
    # 就地索引的產出檔(截圖/生成圖…)也要刪實體檔,否則 24/7 常駐磁碟無限累積;
    # 但只刪我們自己產出目錄內的,絕不碰使用者檔。
    lp = (d or {}).get("local_path")
    if lp and _within_our_artifact_dirs(Path(lp)):
        try:
            Path(lp).unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
    return True


def cleanup_expired(now: Optional[float] = None) -> dict[str, Any]:
    now = now if now is not None else time.time()
    removed = []
    with _LOCK:
        idx = _load()
        for aid, d in list(idx.items()):
            art = Artifact.from_dict(d)
            if art.is_expired(now):
                removed.append(aid)
    for aid in removed:
        delete(aid)
    return {"removed": removed, "count": len(removed)}
