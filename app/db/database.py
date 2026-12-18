"""Database engine + helpers. SQLite under DATA_ROOT/db (never the legacy tree)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.db")

_engine = None


def get_engine():
    global _engine
    if _engine is None:
        paths.ensure_dirs()
        url = f"sqlite:///{paths.DATABASE_PATH}"
        _engine = create_engine(url, connect_args={"check_same_thread": False})
        logger.info("DB engine ready at %s", paths.DATABASE_PATH)
    return _engine


_SCHEMA_READY: dict[str, Any] = {"engine": None}


def init_db() -> None:
    # Import models so metadata is populated before create_all.
    from app.db import models  # noqa: F401

    # Once per engine, not on every memory / folder read: create_all plus the column
    # checks ran ~6 times a turn at ~5 ms each (speed review, 2026-11-07).
    engine = get_engine()
    if _SCHEMA_READY["engine"] is engine:
        return
    SQLModel.metadata.create_all(engine)
    _ensure_additive_schema()
    _SCHEMA_READY["engine"] = engine


def _ensure_additive_schema() -> None:
    """Apply tiny additive SQLite migrations for existing local installs.

    SQLModel.create_all creates missing tables, but it does not add columns to
    existing tables. Xiaoyan is a local product, so we keep this intentionally
    small and additive: no destructive migrations, no type rewrites.
    """
    additions = {
        "messages": {
            "meta": "TEXT DEFAULT ''",       # artifact ids 等附加資料(歷史重載還原下載點)
        },
        "routines": {
            "schedule_day": "INTEGER",       # weekly weekday / monthly day-of-month
            "stop_phrase": "TEXT DEFAULT '不用做'",
            "auto_run_allowed": "BOOLEAN DEFAULT 1",
            "requires_confirmation": "BOOLEAN DEFAULT 0",
        },
        "product_users": {
            "status": "TEXT DEFAULT 'local'",
            "role": "TEXT DEFAULT 'owner'",
        },
        "subscriptions": {
            "billing_provider": "TEXT DEFAULT ''",
            "external_customer_id": "TEXT DEFAULT ''",
        },
        "skill_market_listings": {
            "price_twd": "INTEGER DEFAULT 0",
            "status": "TEXT DEFAULT 'draft'",
        },
        "device_pairings": {
            "allowed_scopes_json": "TEXT DEFAULT '[]'",
            "status": "TEXT DEFAULT 'pending'",
        },
        "pending_confirmations": {
            "task_json": "TEXT DEFAULT '{}'",
        },
        "notifications": {
            "notice_key": "TEXT DEFAULT ''",
            "delivery_attempts": "INTEGER DEFAULT 0",
            "offered_at": "DATETIME",
            "received_at": "DATETIME",
            "read_at": "DATETIME",
        },
        "system_update_notices": {
            "download_url": "TEXT DEFAULT ''",
            "status": "TEXT DEFAULT 'available'",
        },
    }
    engine = get_engine()
    with engine.begin() as conn:
        tables = {row[0] for row in conn.execute(text(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ))}
        for table, cols in additions.items():
            if table not in tables:
                continue
            existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
            for name, ddl in cols.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        # create_all adds indexes only for tables it creates, so an existing install
        # would keep scanning. Additive and safe to run every start.
        if "notifications" in tables:
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_notifications_notice_key ON notifications (notice_key)"
            ))
        if "chat_request_records" in tables:
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_chat_request_records_created_at "
                "ON chat_request_records (created_at)"
            ))
        if "routines" in tables:
            conn.execute(text(
                "UPDATE routines "
                "SET auto_run_allowed = 1, requires_confirmation = 0 "
                "WHERE enabled = 1 "
                "AND (auto_run_allowed IS NULL OR auto_run_allowed = 0 "
                "OR requires_confirmation IS NULL OR requires_confirmation = 1)"
            ))


def reset_engine() -> None:
    global _engine
    _engine = None


@contextmanager
def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


# --- settings key/value helpers (JSON-encoded values) ---
def get_setting(key: str, default: Any = None) -> Any:
    from app.db.models import Setting

    with get_session() as s:
        row = s.get(Setting, key)
        if row is None:
            return default
        try:
            return json.loads(row.value)
        except Exception:  # noqa: BLE001
            return default


def set_setting(key: str, value: Any) -> None:
    """Insert or update one setting in a single statement.

    It used to read, then INSERT when the row was missing; two threads writing the
    same NEW key both saw it missing and the second INSERT raised IntegrityError.
    """
    from datetime import datetime, timezone

    encoded = json.dumps(value, ensure_ascii=False)
    try:                                   # a setting changed: no turn answers from before it
        from app.agent import turn_memo

        turn_memo.forget()
    except Exception:  # noqa: BLE001
        pass
    with get_session() as s:
        s.execute(
            text("INSERT INTO settings (key, value, updated_at) VALUES (:k, :v, :t) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                 "updated_at = excluded.updated_at"),
            # Same text form SQLAlchemy's SQLite DateTime writes and reads back.
            {"k": key, "v": encoded,
             "t": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")},
        )
        s.commit()


def list_workspaces() -> list[dict]:
    from app.db.models import Workspace

    init_db()  # idempotent — ensures the table exists before querying
    with get_session() as s:
        rows = s.exec(select(Workspace)).all()
        return [
            {
                "id": w.id,
                "display_name": w.display_name,
                "path": w.local_path,
                "permission_level": w.permission_level,
            }
            for w in rows
        ]


def add_workspace(display_name: str, local_path: str, permission_level: str) -> int:
    from app.db.models import Workspace

    with get_session() as s:
        w = Workspace(
            display_name=display_name, local_path=local_path, permission_level=permission_level
        )
        s.add(w)
        s.commit()
        s.refresh(w)
        return int(w.id)


def delete_workspace(ws_id: int) -> bool:
    from app.db.models import Workspace

    with get_session() as s:
        w = s.get(Workspace, ws_id)
        if w is None:
            return False
        s.delete(w)
        s.commit()
        return True


def search_messages(words: list[str], *, since=None, until=None, limit: int = 12,
                    skip_conversation_prefixes: tuple[str, ...] = ("bench-",)) -> list[dict]:
    """User/assistant messages from ANY conversation that contain every word (case-
    insensitive), optionally between two UTC datetimes; newest first.

    The model is shown the last eight messages of one conversation. 「上週你幫我查的
    那家拉麵店叫什麼」 reached further back than that and could only be answered 「不記得」.
    """
    from app.db.models import Message

    with get_session() as s:
        query = select(Message).where(Message.role.in_(("user", "assistant")))
        # Skipped in the query, not after it: the newest limit*3 rows were fetched and
        # THEN the benchmark ones dropped, so 199 benchmark messages hid the owner's 14
        # and 「我們最近三天聊過哪些事」 found nothing.
        for prefix in skip_conversation_prefixes:
            query = query.where(~Message.conversation_id.startswith(prefix))
        for word in [w for w in (words or []) if w]:
            query = query.where(Message.content.ilike(f"%{word}%"))
        if since is not None:
            query = query.where(Message.created_at >= since)
        if until is not None:
            query = query.where(Message.created_at < until)
        rows = s.exec(query.order_by(Message.id.desc()).limit(limit * 3)).all()
    out = []
    for m in rows:
        if any(str(m.conversation_id).startswith(p) for p in skip_conversation_prefixes):
            continue
        out.append({"id": m.id, "conversation_id": m.conversation_id, "role": m.role,
                    "content": m.content or "", "created_at": m.created_at})
        if len(out) >= limit:
            break
    return out


def message_partner(message_id: int, conversation_id: str, role: str) -> str:
    """The other half of an exchange: the reply after a question, or the question before
    an answer. A search for 「拉麵」 found 「幫我找拉麵」 and not the answer naming the
    shop, so the model had to search three more times."""
    from app.db.models import Message

    with get_session() as s:
        query = select(Message).where(Message.conversation_id == conversation_id,
                                      Message.role.in_(("user", "assistant")))
        if role == "user":
            query = query.where(Message.id > message_id, Message.role == "assistant").order_by(Message.id)
        else:
            query = query.where(Message.id < message_id, Message.role == "user").order_by(Message.id.desc())
        row = s.exec(query.limit(1)).first()
    return (row.content or "") if row else ""


# 「把我們的對話清空 但保留log」 (owner, 2026-11-09): the conversation starts again from a
# message on - the panel, the model's context and every follow-up read only what comes
# after it - while every message stays in the database (recall_conversation still finds
# it) and every log stays as it was. One marker per conversation; the one before is kept
# so the clearing can be taken back.
_FRESH_KEY = "conversation_fresh_from"


def conversation_fresh_from(conversation_id: str) -> int:
    """The last message id before this conversation was started fresh, 0 when never."""
    marks = get_setting(_FRESH_KEY, {}) or {}
    entry = marks.get(conversation_id) if isinstance(marks, dict) else None
    try:
        return int((entry or {}).get("from") or 0)
    except (TypeError, ValueError, AttributeError):
        return 0


def start_conversation_fresh(conversation_id: str) -> dict:
    """Hide every message so far from this conversation's history and context; nothing is
    deleted. The task in progress and the conversation's summary start empty too."""
    from app.db.models import Message

    with get_session() as s:
        row = s.exec(select(Message).where(Message.conversation_id == conversation_id)
                     .order_by(Message.id.desc()).limit(1)).first()
        last = int(row.id) if row is not None else 0
        hidden = len(s.exec(select(Message.id).where(Message.conversation_id == conversation_id,
                                                     Message.id > conversation_fresh_from(conversation_id),
                                                     Message.id <= last)).all())
    marks = get_setting(_FRESH_KEY, {}) or {}
    if not isinstance(marks, dict):
        marks = {}
    before = conversation_fresh_from(conversation_id)
    marks[conversation_id] = {"from": last, "before": before}
    set_setting(_FRESH_KEY, marks)
    save_task_state(conversation_id, {})
    update_conversation_state(conversation_id, last_summary="")
    return {"from": last, "hidden": hidden}


def undo_conversation_fresh(conversation_id: str) -> dict:
    """Bring back what the last clearing hid."""
    marks = get_setting(_FRESH_KEY, {}) or {}
    entry = marks.get(conversation_id) if isinstance(marks, dict) else None
    if not entry:
        return {"restored": False}
    before = int(entry.get("before") or 0)
    if before:
        marks[conversation_id] = {"from": before, "before": 0}
    else:
        marks.pop(conversation_id, None)
    set_setting(_FRESH_KEY, marks)
    return {"restored": True, "from": before}


def recent_messages(conversation_id: str, limit: int = 8, *,
                    include_ids: bool = False, include_time: bool = False) -> list[dict]:
    """Most recent user/assistant turns (oldest-first) for context - only those after the
    conversation was last started fresh."""
    from app.db.models import Message

    fresh_from = conversation_fresh_from(conversation_id)
    with get_session() as s:
        query = select(Message).where(Message.conversation_id == conversation_id)
        if fresh_from:
            query = query.where(Message.id > fresh_from)
        rows = s.exec(query.order_by(Message.id.desc()).limit(limit)).all()
    rows = list(reversed(rows))
    out = []
    for m in rows:
        if m.role not in ("user", "assistant"):
            continue
        item: dict = {"role": m.role, "content": m.content}
        if include_ids:
            item["id"] = m.id
            item["created_at"] = m.created_at.isoformat() if m.created_at else ""
        if include_time and m.created_at:
            at = m.created_at
            if at.tzinfo is None:              # SQLite hands back naive UTC
                from datetime import timezone as _tz
                at = at.replace(tzinfo=_tz.utc)
            item["created_at"] = at.isoformat()
        meta_raw = getattr(m, "meta", "") or ""
        if meta_raw:
            try:
                meta = json.loads(meta_raw)
                if isinstance(meta, dict) and meta.get("artifacts"):
                    item["artifact_ids"] = list(meta["artifacts"])
            except Exception:  # noqa: BLE001 — 壞 meta 不影響歷史
                pass
        out.append(item)
    return out


def get_conversation_state(conversation_id: str) -> dict:
    from app.db.models import ConversationState

    with get_session() as s:
        row = s.get(ConversationState, conversation_id)
        if row is None:
            return {}
        return {
            "active_browser_url": row.active_browser_url,
            "snapshot_revision": row.snapshot_revision,
            "last_summary": row.last_summary,
        }


def update_conversation_state(conversation_id: str, *, active_browser_url: Optional[str] = None,
                              snapshot_revision: Optional[int] = None,
                              last_summary: Optional[str] = None) -> None:
    from app.db.models import ConversationState
    from datetime import datetime, timezone

    with get_session() as s:
        row = s.get(ConversationState, conversation_id)
        if row is None:
            row = ConversationState(conversation_id=conversation_id)
        if active_browser_url is not None:
            row.active_browser_url = active_browser_url
        if snapshot_revision is not None:
            row.snapshot_revision = snapshot_revision
        if last_summary is not None:
            row.last_summary = last_summary
        row.updated_at = datetime.now(timezone.utc)
        s.add(row)
        s.commit()


def get_task_state(conversation_id: str) -> dict:
    from app.db.models import TaskState

    with get_session() as s:
        row = s.get(TaskState, conversation_id)
        if row is None:
            return {}
        try:
            return json.loads(row.state_json)
        except Exception:  # noqa: BLE001
            return {}


def save_task_state(conversation_id: str, state: dict) -> None:
    from app.db.models import TaskState
    from datetime import datetime, timezone

    encoded = json.dumps(state, ensure_ascii=False)
    with get_session() as s:
        row = s.get(TaskState, conversation_id)
        if row is None:
            row = TaskState(conversation_id=conversation_id, state_json=encoded)
        else:
            row.state_json = encoded
        row.updated_at = datetime.now(timezone.utc)
        s.add(row)
        s.commit()


def get_step_execution(execution_key: str) -> dict:
    from app.db.models import StepExecutionRecord

    with get_session() as s:
        row = s.get(StepExecutionRecord, execution_key)
        if row is None:
            return {}
        try:
            result = json.loads(row.result_json)
        except Exception:  # noqa: BLE001
            result = {}
        return {
            "execution_key": row.execution_key,
            "task_id": row.task_id,
            "step_id": row.step_id,
            "tool_signature": row.tool_signature,
            "status": row.status,
            "result": result,
        }


def claim_step_execution(*, execution_key: str, task_id: str, step_id: str,
                         tool_signature: str) -> bool:
    """Atomically reserve one side-effecting step execution.

    The primary key is the cross-process lock.  A concurrent request that loses
    the insert race must observe the durable in-progress/completed record and
    must not dispatch the tool a second time.
    """
    from app.db.models import StepExecutionRecord

    with get_session() as s:
        s.add(StepExecutionRecord(
            execution_key=execution_key,
            task_id=task_id,
            step_id=step_id,
            tool_signature=tool_signature,
            status="in_progress",
            result_json="{}",
        ))
        try:
            s.commit()
            return True
        except IntegrityError:
            # Someone else owns this step. The caller looks up their record and
            # replays it instead of dispatching a second time.
            s.rollback()
            return False
        except Exception:
            # Any OTHER failure (a lock timeout, a closed connection) means we do
            # not know who owns the step. Returning False here would be read as
            # 「someone else has it」, the lookup would find nothing, and the tool
            # would dispatch — turning a database hiccup into a duplicated side
            # effect. Fail towards not acting.
            s.rollback()
            raise


def save_step_execution(*, execution_key: str, task_id: str, step_id: str,
                        tool_signature: str, status: str, result: dict) -> None:
    from app.db.models import StepExecutionRecord
    from datetime import datetime, timezone

    encoded = json.dumps(result, ensure_ascii=False, default=str)
    with get_session() as s:
        row = s.get(StepExecutionRecord, execution_key)
        if row is None:
            row = StepExecutionRecord(
                execution_key=execution_key,
                task_id=task_id,
                step_id=step_id,
                tool_signature=tool_signature,
            )
        row.status = status
        row.result_json = encoded
        row.updated_at = datetime.now(timezone.utc)
        s.add(row)
        s.commit()


def _memory_dict(row) -> dict:
    return {
        "id": row.id, "kind": row.kind, "key": row.key, "value": row.value,
        "confidence": row.confidence, "source": row.source,
        "mention_count": row.mention_count,
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


def list_user_memories(kind: Optional[str] = None) -> list[dict]:
    """Return all long-term memories (most-recently-updated first)."""
    from app.db.models import UserMemory

    init_db()  # ensure the table exists on first use
    with get_session() as s:
        stmt = select(UserMemory)
        if kind:
            stmt = stmt.where(UserMemory.kind == kind)
        rows = s.exec(stmt).all()
        rows.sort(key=lambda r: r.updated_at or r.created_at, reverse=True)
        return [_memory_dict(r) for r in rows]


def upsert_user_memory(kind: str, key: str, value: str, *, confidence: float = 0.6,
                       source: str = "stated") -> dict:
    """Insert or update one memory.

    Matched in place by (kind, key) when key is non-empty, else by (kind, value),
    so a restated fact refreshes value/confidence and bumps mention_count rather
    than piling up duplicates.
    """
    from app.db.models import UserMemory
    from datetime import datetime, timezone

    init_db()
    value = (value or "").strip()
    with get_session() as s:
        stmt = select(UserMemory).where(UserMemory.kind == kind)
        if key:
            stmt = stmt.where(UserMemory.key == key)
        else:
            stmt = stmt.where(UserMemory.value == value)
        row = s.exec(stmt).first()
        if row is None or row.value != value:
            _keep_memory_version()
        if row is None:
            row = UserMemory(kind=kind, key=key or "", value=value,
                             confidence=confidence, source=source)
        else:
            if row.value != value:
                from app.agent import memory_history

                memory_history.note_change(kind, row.key, row.value, value, why=source)
            row.value = value
            row.confidence = max(row.confidence, confidence)
            row.source = source or row.source
            row.mention_count = (row.mention_count or 1) + 1
            row.updated_at = datetime.now(timezone.utc)
        s.add(row)
        s.commit()
        s.refresh(row)
        return _memory_dict(row)


def delete_user_memory(memory_id: int, *, record: bool = True) -> bool:
    from app.db.models import UserMemory

    init_db()
    with get_session() as s:
        row = s.get(UserMemory, memory_id)
        if row is None:
            return False
        _keep_memory_version()
        if record:
            from app.agent import memory_history

            memory_history.note_change(row.kind, row.key, row.value, "", why="forgotten")
        s.delete(row)
        s.commit()
        return True


def _keep_memory_version() -> None:
    """The present memory is kept as a version before it changes (memory_versions)."""
    try:
        from app.agent import memory_versions

        memory_versions.before_change()
    except Exception:  # noqa: BLE001 - a version never costs the change it guards
        pass


def replace_user_memories(rows: list[dict]) -> int:
    """Memory becomes exactly these rows (restoring a version). One transaction."""
    from datetime import datetime, timezone

    from app.db.models import UserMemory

    def moment(value) -> datetime:
        try:
            return datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return datetime.now(timezone.utc)

    init_db()
    with get_session() as s:
        for old in s.exec(select(UserMemory)).all():
            s.delete(old)
        s.flush()
        for r in rows or []:
            s.add(UserMemory(
                kind=str(r.get("kind") or "fact"), key=str(r.get("key") or ""), value=str(r.get("value") or ""),
                confidence=float(r.get("confidence") or 0.6), source=str(r.get("source") or "stated"),
                mention_count=int(r.get("mention_count") or 1),
                created_at=moment(r.get("created_at")), updated_at=moment(r.get("updated_at"))))
        s.commit()
    return len(rows or [])


def delete_user_memories_where(*, kind: Optional[str] = None, key: Optional[str] = None,
                               value_contains: Optional[str] = None) -> int:
    """Delete memories matching the given filters (for 'forget X' commands). Returns count."""
    from app.db.models import UserMemory

    init_db()
    with get_session() as s:
        rows = s.exec(select(UserMemory)).all()
        removed = 0
        for r in rows:
            if kind and r.kind != kind:
                continue
            if key and r.key != key:
                continue
            if value_contains and value_contains not in (r.value or ""):
                continue
            if not removed:
                _keep_memory_version()
            s.delete(r)
            removed += 1
        if removed:
            s.commit()
        return removed


def clear_user_memories() -> int:
    from app.db.models import UserMemory

    init_db()
    with get_session() as s:
        rows = s.exec(select(UserMemory)).all()
        if rows:
            _keep_memory_version()
        for r in rows:
            s.delete(r)
        if rows:
            s.commit()
        return len(rows)


def workspace_roots(levels: Optional[list[str]] = None) -> list[str]:
    """Return canonical workspace paths, optionally filtered by permission level."""
    out = []
    for w in list_workspaces():
        if levels is None or w["permission_level"] in levels:
            out.append(w["path"])
    return out
