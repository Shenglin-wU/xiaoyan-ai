"""通用化 §三/§四/§五: the External Commit Executor actually clicks + verifies, but
only when authorized; it never clicks without the per-task confirmation, dry-runs
without live consent, and reports needs_user_attention on a locked/blocked session.
Browser ops are injected so this is fully offline-testable. Facebook is just a profile."""

from __future__ import annotations

from app.browser import candidate_classifier as cc
from app.browser import external_commit_executor as ece
from app.browser import site_profiles as sp


def _btn(label="發布", enabled=True, point=None):
    return {"candidate_id": "pub", "semantic_type": cc.COMMIT_ACTION, "label": label,
            "role": "button", "enabled": enabled,
            "clickable_point": point if point is not None else [100, 200],
            "source": "uia", "confidence": 0.9, "bounds": [90, 190, 110, 210]}


def _obs(classified, dialog, commit, elements=None):
    return {"classified": classified,
            "elements": (elements if elements is not None
                         else [{"label": c.get("label", "")} for c in classified]),
            "composer_dialog_visible": dialog, "commit_visible": commit,
            "url": "", "title": ""}


class FakeOps:
    def __init__(self, obs_seq, interactive=True):
        self.obs_seq = list(obs_seq)
        self.clicks = []
        self.interactive = interactive

    def ensure_handle(self, h):
        return h or "H"

    def observe(self, handle, profile):
        return self.obs_seq.pop(0) if len(self.obs_seq) > 1 else self.obs_seq[0]

    def click(self, point):
        self.clicks.append(point)

    def session_interactive(self):
        return self.interactive


def test_not_authorized_never_clicks():
    ops = FakeOps([_obs([_btn()], True, True)])
    r = ece.commit(content="端午節快樂", profile=sp.FACEBOOK, commit_authorized=False,
                   live_commit_authorized=True, ops=ops)
    assert r["result"] == ece.BLOCKED and r["clicked"] is False
    assert ops.clicks == []


def test_dry_run_when_no_live_consent():
    ops = FakeOps([_obs([_btn()], True, True)])
    r = ece.commit(content="端午節快樂", profile=sp.FACEBOOK, commit_authorized=True,
                   live_commit_authorized=False, ops=ops)
    assert r["result"] == ece.DRY_RUN and r["dry_run"] is True
    assert r["commit_button"]["label"] == "發布"
    assert ops.clicks == []                       # found the button, did NOT press it


def test_live_commit_clicks_and_verifies_success():
    before = _obs([_btn()], dialog=True, commit=True)
    after = _obs([], dialog=False, commit=False)   # dialog closed + button gone
    ops = FakeOps([before, after])
    r = ece.commit(content="端午節快樂", profile=sp.FACEBOOK, commit_authorized=True,
                   live_commit_authorized=True, ops=ops)
    assert r["result"] == ece.SUCCESS and r["clicked"] is True
    assert ops.clicks == [[100, 200]]
    assert "composer_dialog_closed" in r["evidence"]


def test_locked_session_needs_user_attention():
    ops = FakeOps([_obs([_btn()], True, True)], interactive=False)
    r = ece.commit(content="x", profile=sp.FACEBOOK, commit_authorized=True,
                   live_commit_authorized=True, ops=ops)
    assert r["result"] == ece.NEEDS_USER_ATTENTION and r["reason"] == "browser_locked"
    assert ops.clicks == []


def test_disabled_button_needs_user_attention():
    ops = FakeOps([_obs([_btn(enabled=False)], True, True)])
    r = ece.commit(content="x", profile=sp.FACEBOOK, commit_authorized=True,
                   live_commit_authorized=True, ops=ops)
    assert r["result"] == ece.NEEDS_USER_ATTENTION
    assert r["reason"] == "commit_button_disabled"
    assert ops.clicks == []


def test_live_commit_unverifiable_is_partial():
    before = _obs([_btn()], dialog=True, commit=True)
    after = _obs([_btn()], dialog=True, commit=True)   # nothing changed
    ops = FakeOps([before, after])
    r = ece.commit(content="x", profile=sp.FACEBOOK, commit_authorized=True,
                   live_commit_authorized=True, ops=ops)
    assert r["result"] == ece.PARTIAL and r["clicked"] is True


def test_gmail_send_profile_finds_send_button():
    before = _obs([_btn(label="傳送")], dialog=True, commit=True)
    after = _obs([], dialog=False, commit=False)
    ops = FakeOps([before, after])
    r = ece.commit(content="hi", profile=sp.GMAIL, commit_authorized=True,
                   live_commit_authorized=True, ops=ops)
    assert r["result"] == ece.SUCCESS
    assert r["commit_button"]["label"] == "傳送"


def test_live_commit_polls_until_feed_content_appears(monkeypatch):
    monkeypatch.setattr(ece.time, "sleep", lambda _s: None)
    expected = "台灣房市警訊頻傳，最近房地產市場值得關注。"
    before = _obs([_btn()], dialog=True, commit=True)
    still = _obs([_btn()], dialog=True, commit=True)
    after = _obs(
        [{"candidate_id": "comment-box", "semantic_type": cc.EDITABLE_AREA, "label": "留言"}],
        dialog=True,
        commit=True,
        elements=[
            {"role": "textbox", "label": "留言"},
            {"role": "article", "label": "王小明 " + expected},
        ],
    )
    ops = FakeOps([before, still, after])
    r = ece.commit(content=expected, profile=sp.FACEBOOK, commit_authorized=True,
                   live_commit_authorized=True, ops=ops)
    assert r["result"] == ece.SUCCESS
    assert "content_in_non_editor" in r["evidence"]
    assert len(ops.clicks) == 1
