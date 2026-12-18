"""Draft Preview Gate (開發指令 §十七-§二十).

For a "先擬稿，我看過 OK 再發" task, "done" means the DRAFT is composed AND shown to
the user as an article card — NOT that anything was filled into or published on a
platform. This gate decides whether the draft is actually visible, so the agent
can never say 「文章已經填好了」 while the user has seen nothing.

Composed by the router/composer around completion_gate — not a second gate; it
just frames the draft-specific evidence and the next action (render_draft_preview).
"""

from __future__ import annotations

from typing import Any

from app.agent import completion_gate

PREVIEW_ACTIONS = ("compose", "show_preview")


def is_draft_preview_task(requested_actions: list[str]) -> bool:
    a = set(requested_actions or [])
    return "show_preview" in a and not (a & {"publish", "schedule", "fill_editor"})


def evaluate(requested_actions: list[str], *, draft_composed: bool,
             draft_preview_rendered: bool, draft_visible_to_user: bool,
             research_done: bool = True) -> dict[str, Any]:
    """Run the completion gate for a draft-for-review task. goal_completed is True
    only when the draft is composed AND rendered AND visible — publish stays
    unauthorized."""
    ev = {
        "research_done": research_done,
        "content_composed": draft_composed,
        "draft_composed": draft_composed,
        "draft_preview_rendered": draft_preview_rendered,
        "draft_visible_to_user": draft_visible_to_user,
    }
    gate = completion_gate.evaluate(requested_actions, ev)
    gate["publish_authorized"] = False
    gate["is_draft_preview"] = is_draft_preview_task(requested_actions)
    return gate


def draft_evidence_from_reply(friendly_message: str, content_blocks: list[dict] | None) -> dict[str, Any]:
    """Derive draft evidence from the COMPOSED reply: the draft is 'composed' if the
    reply has substantial body text, and 'rendered + visible' if the presentation
    layer produced a content (article) card."""
    blocks = content_blocks or []
    has_card = any(b.get("type") == "content" for b in blocks)
    body_len = len((friendly_message or "").strip())
    composed = body_len >= 40 or has_card
    return {
        "draft_composed": bool(composed),
        "draft_preview_rendered": bool(has_card),
        "draft_visible_to_user": bool(has_card),
    }
