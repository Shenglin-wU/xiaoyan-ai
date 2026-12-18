"""Database models (SQLModel). No secrets are ever stored here.

Legacy plan/action/execution/relay tables are intentionally absent: the runtime
is a single agent tool loop, not a plan/execute/rollback pipeline.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Setting(SQLModel, table=True):
    __tablename__ = "settings"
    key: str = Field(primary_key=True)
    value: str = ""  # JSON-encoded scalar/object
    updated_at: datetime = Field(default_factory=_now)


class Conversation(SQLModel, table=True):
    __tablename__ = "conversations"
    id: str = Field(primary_key=True)
    title: str = ""
    created_at: datetime = Field(default_factory=_now)


class Message(SQLModel, table=True):
    __tablename__ = "messages"
    id: Optional[int] = Field(default=None, primary_key=True)
    conversation_id: str = Field(index=True, foreign_key="conversations.id")
    role: str = ""  # user | assistant | tool
    content: str = ""
    # 附加中繼資料(JSON 字串):目前存產出檔案的 artifact ids,讓歷史重載也能還原下載點
    meta: str = ""
    created_at: datetime = Field(default_factory=_now)


class Workspace(SQLModel, table=True):
    __tablename__ = "workspaces"
    id: Optional[int] = Field(default=None, primary_key=True)
    display_name: str = ""
    local_path: str = ""
    permission_level: str = "organize"  # read_only | organize | output
    added_at: datetime = Field(default_factory=_now)


class PendingConfirmation(SQLModel, table=True):
    __tablename__ = "pending_confirmations"
    token_hash: str = Field(primary_key=True)
    conversation_id: str = Field(index=True)
    provider: str = ""
    model: str = ""
    provider_messages_json: str = "[]"
    pending_calls_json: str = "[]"
    signature: str = ""
    completed_steps_json: str = "[]"
    summary: str = ""
    risk: str = "medium"
    # What the paused turn was doing (its task profile, the items the owner listed):
    # the resume had neither, so a confirmed FB upload ran with no publish gate.
    task_json: str = "{}"
    status: str = "pending"  # pending | used | cancelled | expired
    created_at: datetime = Field(default_factory=_now)
    expires_at: datetime = Field(default_factory=_now)
    used_at: Optional[datetime] = None


class ConversationState(SQLModel, table=True):
    __tablename__ = "conversation_state"
    conversation_id: str = Field(primary_key=True)
    active_browser_url: str = ""
    snapshot_revision: int = 0
    last_summary: str = ""
    selected_files_json: str = "[]"
    updated_at: datetime = Field(default_factory=_now)


class TaskState(SQLModel, table=True):
    """Per-conversation task state so each turn can preserve goal context."""

    __tablename__ = "task_state"
    conversation_id: str = Field(primary_key=True)
    state_json: str = "{}"
    updated_at: datetime = Field(default_factory=_now)


class ChatRequestRecord(SQLModel, table=True):
    """Durable idempotency record for desktop/SSE transport retries."""

    __tablename__ = "chat_request_records"
    request_id: str = Field(primary_key=True)
    fingerprint: str = ""
    conversation_id: str = Field(default="", index=True)
    status: str = Field(default="pending", index=True)
    result_json: str = ""
    # Indexed because retention sweeps filter on it; without the index the sweep is
    # a full scan of a table that, on an old install, is exactly the large one.
    created_at: datetime = Field(default_factory=_now, index=True)
    updated_at: datetime = Field(default_factory=_now)


class StepExecutionRecord(SQLModel, table=True):
    """Durable exactly-once record for one task graph step/tool signature."""

    __tablename__ = "step_execution_records"
    execution_key: str = Field(primary_key=True)
    task_id: str = Field(default="", index=True)
    step_id: str = Field(default="", index=True)
    tool_signature: str = ""
    status: str = Field(default="completed", index=True)
    result_json: str = "{}"
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class TeamWorkOrder(SQLModel, table=True):
    """A durable responsibility record for one user-requested task.

    Work orders do not execute tools and do not authorize external actions.
    They describe which specialist perspective owns a task while the existing
    router, safety gate, and single agent loop remain the only execution path.
    """

    __tablename__ = "team_work_orders"
    id: str = Field(primary_key=True)
    conversation_id: str = Field(default="", index=True)
    request_id: str = Field(default="", index=True)
    task_id: str = Field(default="", index=True)
    source: str = "local"
    instruction: str = ""
    title: str = ""
    task_type: str = "general"
    primary_role: str = "chief_of_staff"
    supporting_roles_json: str = "[]"
    status: str = Field(default="queued", index=True)
    approval_state: str = "not_required"
    result_summary: str = ""
    result_reason: str = ""
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
    completed_at: Optional[datetime] = None


class TeamWorkOrderEvent(SQLModel, table=True):
    """Append-only, privacy-light lifecycle event for a work order."""

    __tablename__ = "team_work_order_events"
    id: Optional[int] = Field(default=None, primary_key=True)
    work_order_id: str = Field(index=True, foreign_key="team_work_orders.id")
    event_type: str = Field(index=True)
    role_id: str = ""
    detail: str = ""
    created_at: datetime = Field(default_factory=_now)


class UserMemory(SQLModel, table=True):
    """One durable fact about the owner — the long-term personalization store.

    This is what lets 小言 'remember you' across sessions: home region, name,
    recurring people/places, stated preferences and habits. It is queryable and
    deletable by design. Secrets (passwords, tokens, ID/card numbers) are refused
    at the capture layer (app.agent.user_memory) and never reach this table.
    """

    __tablename__ = "user_memories"
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = Field(default="fact", index=True)  # profile | preference | habit | entity | fact
    key: str = Field(default="", index=True)       # stable slug, e.g. home_region / name
    value: str = ""
    confidence: float = 0.6
    source: str = "stated"  # stated | explicit | inferred
    mention_count: int = 1
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Routine(SQLModel, table=True):
    """Owner-approved standing order.

    A routine stores what the owner wants Xiaoyan to do repeatedly. Execution
    still goes through the one normal agent path.
    """

    __tablename__ = "routines"
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = ""
    instruction: str = ""
    schedule_type: str = "daily"
    # weekly: 0=Monday..6=Sunday. monthly: the day of the month, 1-31.
    schedule_day: Optional[int] = None
    time_local: str = "09:00"
    timezone: str = "Asia/Taipei"
    enabled: bool = True
    requires_confirmation: bool = False
    auto_run_allowed: bool = True
    stop_phrase: str = "不用做"
    last_run_at: Optional[datetime] = None
    next_run_at: datetime = Field(default_factory=_now)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Flow(SQLModel, table=True):
    """A name the owner gave to a sequence of things 小言 already knows how to do.

    「週報流程 = 讀那個資料夾的 Excel、算統計、做成表格、存到輸出夾」. Saying the name
    later runs the steps in order.

    The steps are stored as plain instructions, exactly as a person would type them,
    and each one is later handed to the SAME agent path a typed instruction takes —
    so a flow never widens what any single step is allowed to do. It is a straight
    line by design: no branches, no loops, no conditions.
    """

    __tablename__ = "flows"
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(default="", index=True)
    steps_json: str = "[]"          # ordered list of instruction strings
    enabled: bool = True
    run_count: int = 0
    last_run_at: Optional[datetime] = None
    last_outcome: str = ""          # completed | stopped | cancelled | failed
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Notification(SQLModel, table=True):
    """A proactive notice 小言 surfaces to the owner (a routine fired, a routine is
    due and awaiting confirmation, a background task finished). The owner reads and
    acknowledges these; they are never an external side effect by themselves."""

    __tablename__ = "notifications"
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = Field(default="info", index=True)  # info | routine_due | routine_done | task_done | alert
    title: str = ""
    body: str = ""
    routine_id: Optional[int] = Field(default=None, index=True)
    conversation_id: str = ""
    action: str = ""  # optional suggested action key, e.g. run_routine
    # unread = waiting to be delivered | acknowledged = a client received it | read = the
    # owner opened it (an explicit event only). See app/runtime/notifications.py.
    status: str = Field(default="unread", index=True)
    created_at: datetime = Field(default_factory=_now)
    # A stable key ('bgjob:<id>'): the same notice is never added twice (a restart that
    # delivers again finds the one already there).
    notice_key: str = Field(default="", index=True)
    delivery_attempts: int = 0          # times a client was handed it without receiving it yet
    offered_at: Optional[datetime] = None
    received_at: Optional[datetime] = None
    read_at: Optional[datetime] = None


class ProductUser(SQLModel, table=True):
    """Local shadow of an account for the product console.

    Real identity, payment, and cloud sync can be wired later; this table keeps
    the local app usable offline and makes the UI/API contract testable today.
    """

    __tablename__ = "product_users"
    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(default="", index=True)
    display_name: str = ""
    role: str = "owner"  # owner | member | admin
    status: str = "local"  # local | invited | active | disabled
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Subscription(SQLModel, table=True):
    __tablename__ = "subscriptions"
    id: Optional[int] = Field(default=None, primary_key=True)
    user_email: str = Field(default="", index=True)
    plan: str = "free"  # free | pro | team | enterprise
    status: str = "inactive"  # inactive | trialing | active | past_due | cancelled
    billing_provider: str = ""
    external_customer_id: str = ""
    renewal_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class SkillMarketListing(SQLModel, table=True):
    __tablename__ = "skill_market_listings"
    id: Optional[int] = Field(default=None, primary_key=True)
    skill_id: str = Field(index=True)
    name: str = ""
    description: str = ""
    category: str = "general"
    source_url: str = ""
    version: str = "0.1.0"
    price_twd: int = 0
    status: str = "draft"  # draft | review | listed | disabled
    created_by: str = "local"
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class DevicePairing(SQLModel, table=True):
    __tablename__ = "device_pairings"
    id: Optional[int] = Field(default=None, primary_key=True)
    device_name: str = ""
    device_type: str = "mobile"  # mobile | browser | desktop
    pairing_code_hash: str = ""
    status: str = "pending"  # pending | active | revoked
    allowed_scopes_json: str = "[]"
    created_at: datetime = Field(default_factory=_now)
    expires_at: Optional[datetime] = None
    updated_at: datetime = Field(default_factory=_now)


class SystemUpdateNotice(SQLModel, table=True):
    __tablename__ = "system_update_notices"
    id: Optional[int] = Field(default=None, primary_key=True)
    version: str = ""
    title: str = ""
    notes: str = ""
    channel: str = "stable"
    status: str = "available"  # available | accepted | dismissed | installed
    download_url: str = ""
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
