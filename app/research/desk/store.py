"""What the research desk keeps: one SQLite file per profile (DATA_ROOT/research/desk/<key>.sqlite).

A profile's items are never read for another profile. Tables:
  items         one row per distinct item (address, title, publisher, date, read at,
                excerpt, content hash, reliability + flags, the run that first saw it)
  source_state  per source: last success / attempt, failures on consecutive days, paused
  runs          one row per collection round, with what each source did
  topics        the candidate topics found after each run (a snapshot, so a change of
                material shows as a change of topics)
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from app import paths

_LOCK = threading.RLock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, source_id TEXT, kind TEXT, url TEXT, final_url TEXT, title TEXT, publisher TEXT,
  published_at TEXT, retrieved_at REAL, excerpt TEXT, content_hash TEXT, title_key TEXT,
  reliability TEXT, flags TEXT, run_id INTEGER, seen_runs INTEGER DEFAULT 1, last_seen REAL);
CREATE INDEX IF NOT EXISTS items_hash ON items(content_hash);
CREATE TABLE IF NOT EXISTS source_state (
  source_id TEXT PRIMARY KEY, last_ok REAL, last_try REAL, fail_days INTEGER DEFAULT 0, last_fail_day TEXT,
  paused INTEGER DEFAULT 0, paused_reason TEXT, last_error TEXT, last_new INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, finished REAL, results TEXT, requests TEXT);
CREATE TABLE IF NOT EXISTS topics (
  run_id INTEGER PRIMARY KEY, at REAL, topics TEXT, method TEXT);
"""


def _safe_key(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", key or "default")[:80]


def path_for(key: str) -> Path:
    return Path(paths.DATA_ROOT) / "research" / "desk" / f"{_safe_key(key)}.sqlite"


@contextmanager
def connect(key: str) -> Iterator[sqlite3.Connection]:
    p = path_for(key)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        con = sqlite3.connect(str(p), timeout=10)
        con.row_factory = sqlite3.Row
        try:
            con.executescript(_SCHEMA)
            yield con
            con.commit()
        finally:
            con.close()


def _item(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["flags"] = json.loads(d.get("flags") or "[]")
    return d


def find_duplicate(con: sqlite3.Connection, *, item_id: str, content_hash: str, title_key: str) -> Optional[dict]:
    row = con.execute("SELECT * FROM items WHERE id=? OR content_hash=? OR (title_key=? AND title_key!='')",
                      (item_id, content_hash, title_key)).fetchone()
    return _item(row) if row else None


def put_item(con: sqlite3.Connection, item: dict[str, Any]) -> None:
    con.execute("INSERT INTO items (id, source_id, kind, url, final_url, title, publisher, published_at, retrieved_at,"
                " excerpt, content_hash, title_key, reliability, flags, run_id, seen_runs, last_seen)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                (item["id"], item["source_id"], item["kind"], item["url"], item.get("final_url") or item["url"],
                 item["title"], item.get("publisher") or "", item.get("published_at") or "", item["retrieved_at"],
                 item["excerpt"], item["content_hash"], item.get("title_key") or "", item["reliability"],
                 json.dumps(item.get("flags") or [], ensure_ascii=False), item["run_id"], item["retrieved_at"]))


def seen_again(con: sqlite3.Connection, item_id: str, at: Optional[float] = None) -> None:
    """The item was in this collection again: that is when it was last confirmed (the
    collection's own time, so a simulated day reads the same as a real one)."""
    con.execute("UPDATE items SET seen_runs=seen_runs+1, last_seen=? WHERE id=?", (at or time.time(), item_id))


def items(key: str, *, limit: int = 200) -> list[dict[str, Any]]:
    with connect(key) as con:
        rows = con.execute("SELECT * FROM items ORDER BY retrieved_at DESC, published_at DESC LIMIT ?", (limit,)).fetchall()
    return [_item(r) for r in rows]


def source_state(key: str) -> dict[str, dict[str, Any]]:
    with connect(key) as con:
        return {r["source_id"]: dict(r) for r in con.execute("SELECT * FROM source_state").fetchall()}


def save_state(con: sqlite3.Connection, source_id: str, **values: Any) -> None:
    row = con.execute("SELECT * FROM source_state WHERE source_id=?", (source_id,)).fetchone()
    data = dict(row) if row else {"source_id": source_id, "fail_days": 0, "paused": 0}
    data.update(values)
    cols = ["source_id", "last_ok", "last_try", "fail_days", "last_fail_day", "paused", "paused_reason",
            "last_error", "last_new"]
    con.execute(f"INSERT OR REPLACE INTO source_state ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [data.get(c) for c in cols])


def start_run(con: sqlite3.Connection) -> int:
    cur = con.execute("INSERT INTO runs (started) VALUES (?)", (time.time(),))
    return int(cur.lastrowid)


def finish_run(con: sqlite3.Connection, run_id: int, results: list, requests: list) -> None:
    con.execute("UPDATE runs SET finished=?, results=?, requests=? WHERE id=?",
                (time.time(), json.dumps(results, ensure_ascii=False), json.dumps(requests, ensure_ascii=False), run_id))


def runs(key: str, *, limit: int = 10) -> list[dict[str, Any]]:
    with connect(key) as con:
        rows = con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["results"] = json.loads(d.get("results") or "[]")
        d["requests"] = json.loads(d.get("requests") or "[]")
        out.append(d)
    return out


def save_topics(key: str, run_id: int, topics: list[dict], method: str) -> None:
    with connect(key) as con:
        con.execute("INSERT OR REPLACE INTO topics (run_id, at, topics, method) VALUES (?,?,?,?)",
                    (run_id, time.time(), json.dumps(topics, ensure_ascii=False), method))


def topic_snapshots(key: str, *, limit: int = 2) -> list[dict[str, Any]]:
    with connect(key) as con:
        rows = con.execute("SELECT * FROM topics ORDER BY run_id DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "topics": json.loads(r["topics"] or "[]")} for r in rows]


def forget(key: str) -> None:
    try:
        path_for(key).unlink()
    except OSError:
        pass


def forget_all() -> None:
    folder = Path(paths.DATA_ROOT) / "research" / "desk"
    for p in folder.glob("*.sqlite") if folder.exists() else []:
        try:
            p.unlink()
        except OSError:
            pass
