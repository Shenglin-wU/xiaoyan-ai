"""Long-term personalization memory API.

Makes Xiaoyan's memory queryable and deletable by the owner: list what is
remembered, add a fact manually, forget one item, or clear everything. Secrets
are refused at the capture layer and are never stored.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.agent import user_memory
from app.db import database

api = APIRouter(prefix="/api")


class MemoryCreateRequest(BaseModel):
    kind: str = user_memory.FACT
    key: str = ""
    value: str


@api.get("/memory")
def list_memory(kind: str = "") -> dict:
    return {"ok": True, "memories": database.list_user_memories(kind or None)}


@api.post("/memory")
def add_memory(req: MemoryCreateRequest) -> dict:
    value = (req.value or "").strip()
    if not value:
        return {"ok": False, "reason": "empty_value"}
    if user_memory._looks_secret(value):
        return {"ok": False, "reason": "refused_secret"}
    row = database.upsert_user_memory(req.kind or user_memory.FACT, req.key, value,
                                      confidence=0.95, source="explicit")
    return {"ok": True, "memory": row}


@api.delete("/memory/{memory_id}")
def delete_memory(memory_id: int) -> dict:
    return {"ok": database.delete_user_memory(memory_id)}


@api.delete("/memory")
def clear_memory() -> dict:
    database.set_setting("user_default_region", None)
    return {"ok": True, "cleared": database.clear_user_memories()}
