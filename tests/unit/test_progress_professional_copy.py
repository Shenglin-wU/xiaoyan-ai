from __future__ import annotations

from app.agent import progress_bus as p


def test_progress_copy_is_user_facing_and_professional():
    samples = [
        p.humanize(p.ACCEPTED),
        p.humanize(p.PLANNING),
        p.humanize(p.THINKING),
        p.humanize(p.EXECUTING),
        p.humanize(p.EXECUTING, "browser_snapshot"),
        p.humanize(p.EXECUTING, "browser_commit_action"),
        p.humanize(p.VERIFYING),
        p.humanize(p.RESPONDING),
    ]
    joined = "\n".join(samples)
    for bad in ("Friday", "Fry Day", "BOSS", "browser_", "Playwright", "DOM", "JSON"):
        assert bad not in joined
    assert "我正在" in joined or "我先" in joined
