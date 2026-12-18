"""SKILL: style_learning_from_profile — learn the user's posting style by opening
their OWN profile and reading their visible posts (Phase 2).

Operation-type (kind="operation"): it drives the browser + vision (open profile ->
read posts), so it seizes the computer. Per docs §三之一 (tool-first, vision-last)
this is a fallback to the tool-based paste skill — the paste skill is preferred
when the user pasted posts; this crawl path is for "go read my own posts".

Eligibility: a style-learning request (`_looks_like_style_learning_request` — a
style verb + a reference to the user's own writing) for which the user did NOT
paste enough content. This is the visual-crawl path: "go read my OWN page". It is
deliberately MUTUALLY EXCLUSIVE with `style_learning_from_paste` — when the user
pasted their posts, the tool-based paste skill owns it (docs §三之一: tool-first,
vision-last); only "go read my page, nothing pasted" reaches this crawl path. The
two preconditions can never both hold, so the two skills never compete.

It is post-understanding (tier-2): the router gates the in-place check on this
precondition; execution stays in router._resolve_style_learning (which has full
context: ts/experience_memory/tools).
"""

from __future__ import annotations

from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_style_learning_from_profile"


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent import router  # deferred: avoids an import cycle at module load
    from app.agent.skills import style_learning_from_paste as paste

    msg = message or ""
    if not router._looks_like_style_learning_request(msg):
        return False
    # Mutually exclusive with the tool-based paste skill: if the user pasted enough
    # content, that skill owns it (tool-first). The visual crawl path is ONLY for a
    # style-learning request with no pasted body ("去FB學我的發文習慣").
    if paste._eligible(msg, context):
        return False
    return True


SKILL = SkillSpec(
    name="style_learning_from_profile",
    intent_description=(
        "使用者要助理『去讀他自己的個人頁、看他本人的貼文』來學習/分析發文風格"
        "(沒有把貼文貼進來,而是要助理自己去頁面讀)。重點是分析既有內容,不是發文。"
    ),
    trigger_examples={
        "positive": ["去FB學我的發文習慣", "幫我看看我平常怎麼寫貼文", "研究一下我自己的文章風格"],
        "negative": ["學我這些貼文的風格<貼了多篇>", "幫我寫一篇貼文", "每天提醒我"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("browser_open_my_profile", "learn_style_from_screen"),
    steps=Steps.tool_loop(["browser_open_my_profile", "learn_style_from_screen"]),
    output_contract="style_analysis",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=85,
    enabled=True,
    kind="operation",
    tier=2,
)
# Eligibility lives here; execution stays in router._resolve_style_learning (tier-2,
# full context). Registered explicitly by registry.ensure_loaded().
