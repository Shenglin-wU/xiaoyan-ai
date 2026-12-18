"""Intent-dispatch ORDER + classifier baseline — a characterization test.

It PINS the dispatch ORDER (structural) AND the classifier outcome for two sentences
that USED to be misrouted to the post-draft path. Those two bugs are now FIXED by the
social-post-intent gate in publish_intent (a draft needs a compose ACTION + a social
TARGET; a bare 貼文 noun or a 確認 review word is not enough):

  FIXED-1  教守則 ("我教你守則：…我的貼文…") is NO LONGER a draft task — 貼文 is a noun
           with no compose action, so it does not become a post draft.
  FIXED-2  糾正 ("…要確認是我的才讀") is NO LONGER a draft-preview task — the bare 確認
           has no social target, so it stays a general task, not a post.

If a change reintroduces the misrouting (either becomes DRAFT/PREVIEW and reaches the
fast-draft gate), these go red — which is the point.
"""

from __future__ import annotations

import ast
import inspect

from app.agent import publish_intent as pi
from app.agent import router

_TEACH = "我教你守則：我的貼文上方有我的名字王小明，下方沒有別人頭貼，要點查看更多才完整"
_CORRECTION = "你進去的是吳弦璐的主頁，要確認是我的才讀"


def _order_ok(src: str, markers: list[str]) -> bool:
    idx = [src.find(m) for m in markers]
    assert all(i >= 0 for i in idx), [m for m, i in zip(markers, idx) if i < 0]
    return all(idx[i] < idx[i + 1] for i in range(len(idx) - 1))


# ── dispatch ORDER (structural — the order IS the behaviour) ─────────────────
def test_handle_chat_dispatch_order():
    src = inspect.getsource(router._execute_turn_decision)
    assert _order_ok(src, [
        "interrupt_controller.handle(",
        "_apply_experience_feedback(",          # feedback BEFORE the execute paths
        "is_resume(",
        "_resolve_contextual_approval(",
        "_resolve_show_current_draft(",
        "_resolve_commit_flow(",
        "_resolve_image_asset_request(",
        "_run_style_learning_cancellable(",     # style-learn BEFORE draft
        "_resolve_fast_draft_preview(",
    ])


def test_handle_chat_stream_dispatch_order():
    src = inspect.getsource(router.handle_chat_stream)
    assert src.count("_execute_turn_core(") == 1
    assert "interrupt_controller.handle(" not in src
    assert "_dispatch_skill(" not in src


def test_sync_and_stream_keep_critical_resolver_parity():
    """Both transports delegate routing to the same core exactly once."""
    for fn in (router.handle_chat, router.handle_chat_stream):
        tree = ast.parse(inspect.getsource(fn))
        calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_execute_turn_core"
        ]
        assert len(calls) == 1, fn.__name__


# ── execute intent (correct today) ──────────────────────────────────────────
def test_execute_phrase_triggers_style_learning():
    assert router._looks_like_style_learning_request("幫我分析我的發文風格") is True
    assert router._looks_like_style_learning_request("學一下我平常怎麼寫貼文") is True
    assert router._looks_like_style_learning_request(
        "打開我的FB 去學習我的發文風格10篇"
    ) is True


# ── FIXED-1: 教守則 is NO LONGER misrouted to a draft task ───────────────────
def test_teach_rule_is_not_misrouted_to_draft():
    # 貼文 is a noun with no compose action → not a post draft.
    cls = pi.classify(_TEACH)
    assert cls["level"] not in (pi.DRAFT_CONTENT, pi.PREVIEW)
    assert router._looks_like_style_learning_request(_TEACH) is False
    # and it is NOT caught as feedback when there's no pending task -> falls through
    assert router._apply_experience_feedback(_TEACH, "conv_no_pending") is None
    # the fast-draft gate (mirrors _resolve_fast_draft_preview) does NOT fire:
    assert not _fast_draft_gate_fires(cls)


# ── FIXED-2: 糾正 is NO LONGER a draft-preview task (bare "確認", no social target) ──
def test_correction_is_not_misrouted_to_draft_preview():
    cls = pi.classify(_CORRECTION)
    assert cls["level"] not in (pi.DRAFT_CONTENT, pi.PREVIEW)
    assert router._looks_like_style_learning_request(_CORRECTION) is False
    assert not _fast_draft_gate_fires(cls)                       # -> does NOT write a draft


def _fast_draft_gate_fires(cls: dict) -> bool:
    """Replicates _resolve_fast_draft_preview's gate (level + show_preview + no
    fill/publish), so we pin that these classifications reach the draft writer."""
    level = cls["level"]
    actions = set(cls["requested_actions"] or [])
    return (level in (pi.PREVIEW, pi.DRAFT_CONTENT)
            and "show_preview" in actions
            and not (actions & {"fill_editor", "publish", "schedule"}))
