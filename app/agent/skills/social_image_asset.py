"""SKILL: social_image_asset — generate a local image artifact for a direct image
request (Phase 3, the first of the "tool-type, does NOT seize the computer" skills).

Tool-type (kind="tool"): it renders a previewable/downloadable image artifact via
the local `image_assets` renderer (stdlib/PIL, no browser, no foreground, no
network takeover). A social-post request with an image cue is handled by the
draft-preview path instead (so the user gets text + visual together), so this skill
is for a DIRECT image-only ask ("幫我配一張圖" / "畫一張封面").

Eligibility mirrors the legacy `_resolve_image_asset_request` guard EXACTLY:
`image_assets.wants_image(message)` AND NOT `_looks_like_social_post_request(message)`.
It is post-confirmation (tier-2): the router gates the in-place check on this
precondition; execution stays in router._resolve_image_asset_request (full context:
task_state / artifacts) — ZERO behaviour change.
"""

from __future__ import annotations

from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_social_image_asset"


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent import image_assets  # deferred leaf import
    from app.agent import router        # deferred: avoids an import cycle at load

    msg = message or ""
    if not image_assets.wants_image(msg):
        return False
    # A social-post-with-image request belongs to the draft-preview path (text +
    # visual together), not this image-only skill — mirrors the legacy guard.
    if router._looks_like_social_post_request(msg):
        return False
    return True


SKILL = SkillSpec(
    name="social_image_asset",
    intent_description=(
        "使用者直接要小言『產生一張圖／配圖／封面／海報』(只要圖,不是要發一篇含圖的貼文)。"
        "本機算圖,不開瀏覽器、不搶電腦、不發布。"
    ),
    trigger_examples={
        "positive": ["幫我配一張圖", "畫一張母親節的封面", "生成一張社群配圖"],
        "negative": ["幫我寫一篇含圖的FB貼文", "學我這些貼文的風格<貼了多篇>", "每天提醒我"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=(),
    steps=Steps.deterministic(HANDLER),
    output_contract="image_artifact",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=65,
    enabled=True,
    kind="tool",
    tier=2,
    intent_key="image_generation",
    requested_actions=("generate_image",),
)
# Eligibility lives here; execution stays in router._resolve_image_asset_request
# (tier-2, full context). Registered explicitly by registry.ensure_loaded().
