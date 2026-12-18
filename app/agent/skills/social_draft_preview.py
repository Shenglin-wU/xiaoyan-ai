"""SKILL: social_draft_preview — draft a social post and show it for review, WITHOUT
filling an editor or publishing (Phase 2).

Tool-type (kind="tool"): drafting is a thinking task (an LLM text generation, plus
optional news research / image artifact). It does not seize the computer.

Eligibility mirrors the legacy `_resolve_fast_draft_preview` guard exactly: the
understanding's content_task_level is PREVIEW or DRAFT_CONTENT, requested_actions
contains show_preview and none of {fill_editor, publish, schedule}, and a provider
is available. It is post-understanding (tier-2) and reads the (already
social-merged) understanding from the selection context. The router gates the
in-place check on this precondition; execution stays in
router._resolve_fast_draft_preview (full context: provider/u/ts/history/trace) —
ZERO behaviour change.
"""

from __future__ import annotations

from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_social_draft_preview"


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent import publish_intent  # deferred leaf import
    from app.agent.skills import style_learning_from_paste as paste

    ctx = context or {}
    # Learn EXISTING posts vs produce NEW content (root point C): a pasted-posts
    # style-learning request is never a draft, even when its content carries draft
    # words (發文/文案) that nudge the understanding toward a preview-draft. Exclude
    # it at the precondition so the two never compete — the paste skill owns it.
    if paste._eligible(message or "", context):
        return False
    u = ctx.get("understanding") or {}
    level = u.get("content_task_level")
    actions = set(u.get("requested_actions") or [])
    if level not in (publish_intent.PREVIEW, publish_intent.DRAFT_CONTENT):
        return False
    if "show_preview" not in actions or (actions & {"fill_editor", "publish", "schedule"}):
        return False
    return bool(ctx.get("has_provider"))


SKILL = SkillSpec(
    name="social_draft_preview",
    intent_description=(
        "使用者要小言『先擬一篇社群貼文草稿給他看過』(看過 OK 再決定發),"
        "可能要先查近期新聞素材或配圖。只擬稿+預覽,不填編輯器、不發布、不排程。"
    ),
    trigger_examples={
        "positive": ["幫我寫一篇FB貼文先給我看", "擬一篇母親節貼文草稿,我看過OK再發",
                     "查最新房市新聞幫我寫一篇貼文先預覽"],
        "negative": ["把這段貼到發文框", "幫我發出去", "去FB學我的風格"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=(),
    steps=Steps.deterministic(HANDLER),
    output_contract="social_post",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=70,
    enabled=True,
    kind="tool",
    tier=2,
)
# Eligibility lives here; execution stays in router._resolve_fast_draft_preview
# (tier-2, full context). Registered explicitly by registry.ensure_loaded().
