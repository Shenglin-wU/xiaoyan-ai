"""Perception half of the local loop (開發指令: 低資源本機瀏覽器 §四.1-3).

observe() → classify_page_state() → extract_candidates(). Pure orchestration over
candidate_extractor (which runs the UIA → MSAA → IA2 → focus → visual chain). No LLM.
"""

from __future__ import annotations

from typing import Any

from app.browser import candidate_extractor


def observe(handle: str, *, query: str = "") -> dict[str, Any]:
    """Build the candidate_pool from the live page (real, multi-backend)."""
    return candidate_extractor.extract(handle, query=query)


def classify_page_state(pool: dict) -> str:
    if pool.get("available") and pool.get("count", 0) > 0:
        return "results_visible"
    return pool.get("page_state", "query_submitted")


def extract_candidates(pool: dict) -> list[dict]:
    return pool.get("ranked") or pool.get("candidates") or []
