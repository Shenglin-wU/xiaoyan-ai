"""SKILL: style_learning_from_paste — learn the user's posting style from posts
they pasted directly into the chat (Phase 1, the first real skill).

This is the skill that solves the historical intent fight: a pasted blob whose
content happens to contain 每天 / 停下來 / 卡住 used to be hijacked by the
schedule / interrupt interceptors. As a skill, its eligibility is a precise
precondition (a real style-learning cue + enough pasted body), so schedule and
interrupt are never even candidates for such a message.

Behaviour is delegated to the existing, already-tested
`router._resolve_paste_style_learning` so this phase introduces the skill wiring
with ZERO behaviour change. (Convergence/extraction of the shared helpers is a
later, separate decision — see docs/skill_architecture_plan.md.)
"""

from __future__ import annotations

from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_paste_style_learning"
# Minimum total pasted characters before this is treated as a real paste (mirrors
# the existing interceptor's body<20 -> not-this-path guard).
_MIN_BODY_CHARS = 20


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    """True exactly when the legacy interceptor would have handled the message:
    a style-learning cue (or paste cue) AND enough pasted body. The <2-vs->=2
    posts split is handled inside the executor (helpful "paste more" vs learn),
    so both stay on this skill rather than leaking to the waterfall."""
    from app.agent import router  # deferred: avoids an import cycle at module load

    if not (router._looks_like_style_learning_request(message)
            or router._has_paste_style_cue(message)):
        return False
    posts = router._split_pasted_posts(message)
    if not posts:
        return False
    return sum(len(p) for p in posts) >= _MIN_BODY_CHARS


def run(message: str, conversation_id: str) -> Optional[dict]:
    """Execute the skill — delegate to the existing deterministic handler.

    Returns the result envelope, or None (which lets the caller fall back to the
    waterfall — should not happen when `_eligible` held, but kept honest)."""
    from app.agent import router  # deferred: avoids an import cycle at module load

    return router._resolve_paste_style_learning(message, conversation_id)


SKILL = SkillSpec(
    name="style_learning_from_paste",
    intent_description=(
        "使用者把自己寫過的多篇貼文貼進來,要小言『學習/分析他的發文風格』。"
        "重點是分析既有內容,不是發文、不是排程、不是寫新文案。"
    ),
    trigger_examples={
        "positive": ["學我這些貼文的風格:<貼了多篇>", "幫我抓出我平常的文筆<多篇>"],
        "negative": ["每天九點提醒我發文", "幫我寫一篇母親節貼文", "去FB學我的風格(沒貼內容)"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("learn_posting_style",),
    steps=Steps.deterministic(HANDLER),
    output_contract="style_analysis",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=90,
    enabled=True,
    # Reproduce the exact understanding hint the old top-interceptor attached.
    intent_key="style_learning",
    requested_actions=("learn_style",),
)
# Registration is performed explicitly by registry.ensure_loaded() (so it survives
# test resets where the module is already cached) — not as an import side-effect.
