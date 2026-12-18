"""Capability overview API."""

from __future__ import annotations

from fastapi import APIRouter

from app.agent import capability_overview

api = APIRouter(prefix="/api")


@api.get("/capabilities/overview")
def capabilities_overview() -> dict:
    return {"ok": True, **capability_overview.overview()}
