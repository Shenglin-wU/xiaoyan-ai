"""Readings of how 小言's work did, kept on disk (M7).

One SQLite file (DATA_ROOT/performance/results.sqlite). Everything is keyed by `owner`
(one long-term job, e.g. "assignment:4"): a job never reads another job's numbers.

  items     what was produced: the item's key, when it happened, its attributes
            (topic, kind, media type... - whatever the job compares by)
  readings  numbers about one item at one moment, with their SOURCE:
              simulated  made up by a simulation (labelled so everywhere)
              manual     typed in by the owner
              verified   read back from the platform by 小言 (none yet: real platforms
                         are not connected; the page can never set this)
            The same numbers for the same item from the same source again is a
            DUPLICATE and is not stored twice. New numbers for an item are a new reading;
            the analysis uses the newest reading of the most trusted source.
  versions  a counter per owner that moves whenever its results change - the planner
            replans when it moved (and says that results caused it).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app import paths

SOURCES = {"verified": "平台讀回（已驗證）", "manual": "你輸入的", "simulated": "模擬（虛構）"}
TRUST = {"verified": 3, "manual": 2, "simulated": 1}
_LOCK = threading.RLock()


class RecordError(ValueError):
    """A reading that cannot be kept, with a reason the owner can read."""


def _path() -> Path:
    return Path(paths.DATA_ROOT) / "performance" / "results.sqlite"


def _db() -> sqlite3.Connection:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE IF NOT EXISTS items(owner TEXT, item TEXT, occurred_at TEXT, attrs TEXT, created_at REAL,
                                         PRIMARY KEY(owner, item));
        CREATE TABLE IF NOT EXISTS readings(id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, item TEXT,
                                            observed_at REAL, metrics TEXT, source TEXT, note TEXT,
                                            entered_at REAL, fingerprint TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS readings_fp ON readings(owner, fingerprint);
        CREATE INDEX IF NOT EXISTS readings_owner ON readings(owner, item);
        CREATE TABLE IF NOT EXISTS versions(owner TEXT PRIMARY KEY, version INTEGER, changed_at REAL);
    """)
    return con


def _bump(con: sqlite3.Connection, owner: str) -> None:
    con.execute("INSERT INTO versions(owner, version, changed_at) VALUES(?, 1, ?) "
                "ON CONFLICT(owner) DO UPDATE SET version = version + 1, changed_at = excluded.changed_at",
                (owner, time.time()))


def put_item(owner: str, item: str, *, occurred_at: str, attrs: dict[str, Any]) -> None:
    """What was produced (kept up to date: attributes may be learnt later)."""
    with _LOCK:
        con = _db()
        try:
            con.execute("INSERT INTO items(owner, item, occurred_at, attrs, created_at) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(owner, item) DO UPDATE SET occurred_at = excluded.occurred_at, attrs = excluded.attrs",
                        (owner, item, occurred_at, json.dumps(attrs, ensure_ascii=False), time.time()))
            con.commit()
        finally:
            con.close()


def _clean(metrics: dict[str, Any], allowed: dict[str, dict]) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, value in (metrics or {}).items():
        if value is None or value == "":
            continue                                   # missing: left out, never taken as 0
        if key not in allowed:
            raise RecordError(f"不認得的數字「{key}」")
        try:
            number = float(str(value).replace(",", "").strip())
        except ValueError:
            raise RecordError(f"「{allowed[key].get('zh', key)}」要填數字") from None
        if number != number or number in (float("inf"), float("-inf")):
            raise RecordError(f"「{allowed[key].get('zh', key)}」不是正常的數字")
        if number < 0 and not allowed[key].get("signed"):
            raise RecordError(f"「{allowed[key].get('zh', key)}」不會是負數")
        if abs(number) > 1e10:
            raise RecordError(f"「{allowed[key].get('zh', key)}」的數字太大，可能打錯了")
        out[key] = number
    if not out:
        raise RecordError("沒有填任何數字")
    return out


def add_reading(owner: str, item: str, metrics: dict[str, Any], *, source: str, allowed: dict[str, dict],
                observed_at: Optional[float] = None, note: str = "") -> dict[str, Any]:
    """{'ok': True, 'duplicate': bool, 'id'}; raises RecordError when it cannot be kept."""
    if source not in SOURCES:
        raise RecordError(f"不認得的數據來源「{source}」")
    clean = _clean(metrics, allowed)
    fingerprint = hashlib.sha1(json.dumps([item, source, sorted(clean.items())], ensure_ascii=False)
                               .encode("utf-8")).hexdigest()
    with _LOCK:
        con = _db()
        try:
            if not con.execute("SELECT 1 FROM items WHERE owner = ? AND item = ?", (owner, item)).fetchone():
                raise RecordError("找不到這一篇（只能替已經發出的貼文記錄成效）")
            if con.execute("SELECT 1 FROM readings WHERE owner = ? AND fingerprint = ?", (owner, fingerprint)).fetchone():
                return {"ok": True, "duplicate": True, "id": None}
            now = time.time()
            cur = con.execute("INSERT INTO readings(owner, item, observed_at, metrics, source, note, entered_at, fingerprint) "
                              "VALUES(?,?,?,?,?,?,?,?)",
                              (owner, item, float(observed_at or now), json.dumps(clean), source, note[:200], now, fingerprint))
            _bump(con, owner)
            con.commit()
            return {"ok": True, "duplicate": False, "id": cur.lastrowid}
        finally:
            con.close()


def items(owner: str) -> list[dict[str, Any]]:
    with _LOCK:
        con = _db()
        try:
            rows = con.execute("SELECT item, occurred_at, attrs FROM items WHERE owner = ? ORDER BY occurred_at", (owner,)).fetchall()
        finally:
            con.close()
    return [{"item": r["item"], "occurred_at": r["occurred_at"], "attrs": json.loads(r["attrs"] or "{}")} for r in rows]


def readings(owner: str, item: Optional[str] = None) -> list[dict[str, Any]]:
    with _LOCK:
        con = _db()
        try:
            q = "SELECT * FROM readings WHERE owner = ?" + (" AND item = ?" if item else "") + " ORDER BY observed_at, entered_at"
            rows = con.execute(q, (owner, item) if item else (owner,)).fetchall()
        finally:
            con.close()
    return [{"id": r["id"], "item": r["item"], "observed_at": r["observed_at"], "metrics": json.loads(r["metrics"]),
             "source": r["source"], "source_zh": SOURCES.get(r["source"], r["source"]), "note": r["note"],
             "entered_at": r["entered_at"]} for r in rows]


def latest(owner: str, *, sources: Optional[set[str]] = None) -> dict[str, dict[str, Any]]:
    """item -> its reading to use: the most trusted source present, its newest reading."""
    best: dict[str, dict[str, Any]] = {}
    for r in readings(owner):
        if sources is not None and r["source"] not in sources:
            continue
        old = best.get(r["item"])
        key = (TRUST[r["source"]], r["observed_at"], r["entered_at"])
        if old is None or key >= (TRUST[old["source"]], old["observed_at"], old["entered_at"]):
            best[r["item"]] = r
    return best


def version(owner: str) -> int:
    with _LOCK:
        con = _db()
        try:
            row = con.execute("SELECT version FROM versions WHERE owner = ?", (owner,)).fetchone()
        finally:
            con.close()
    return int(row["version"]) if row else 0


def forget_source(owner: str, source: str) -> int:
    """Remove every reading of one source (e.g. the simulated demo numbers)."""
    with _LOCK:
        con = _db()
        try:
            n = con.execute("DELETE FROM readings WHERE owner = ? AND source = ?", (owner, source)).rowcount
            if n:
                _bump(con, owner)
            con.commit()
            return n
        finally:
            con.close()


def forget(owner: str) -> None:
    with _LOCK:
        con = _db()
        try:
            for table in ("items", "readings", "versions"):
                con.execute(f"DELETE FROM {table} WHERE owner = ?", (owner,))
            con.commit()
        finally:
            con.close()


def forget_all() -> None:
    with _LOCK:
        try:
            _path().unlink()
        except OSError:
            pass
