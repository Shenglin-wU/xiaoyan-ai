"""User-taught skills: teach in chat → preview/confirm → install (reuses app/skills)."""

import pytest

from app.agent.skills import teach_skill as ts
from app.db import database


@pytest.fixture(autouse=True)
def _db():
    database.init_db()
    yield


def test_parse_teach_name_and_definition():
    p = ts.parse_teach("教你一個技能，叫早報，內容是列今天財經和科技各五則新聞")
    assert p and p["name"] == "早報"
    assert "財經" in p["definition"] and "科技" in p["definition"]


def test_parse_teach_quoted_name():
    p = ts.parse_teach("學一個技能，名稱叫「追蹤匯率」，幫我查美金台幣匯率")
    assert p and p["name"] == "追蹤匯率" and "匯率" in p["definition"]


def test_parse_teach_none_when_not_teach():
    assert ts.parse_teach("幫我列今天的新聞") is None


def test_bare_teach_cue_has_no_content():
    # 「我教你一個技能」 with no actual skill described → empty definition, never a 「我」 skill
    for m in ("我教你一個技能", "教你一個技能", "我教你一個技能。"):
        p = ts.parse_teach(m)
        assert p is not None and not p["definition"] and p["name"] not in ("我", "你"), m


def test_bare_teach_cue_asks_instead_of_learning():
    env = ts.run("我教你一個技能", "teach-bare")
    assert env and env["meta"]["reason"] == "skill_teach_need_more"   # asks, does NOT generate
    assert not ts._PENDING.get("teach-bare")


def test_name_does_not_swallow_content_without_separator():
    p = ts.parse_teach("教你一個技能叫早報內容是列財經科技各五則")
    assert p["name"] == "早報" and "財經" in p["definition"]   # name stops at 內容


def test_punctuation_or_pronoun_only_is_no_content():
    for m in ("教你一個技能！！！", "教你一個技能!!!", "本人教你一個技能"):
        p = ts.parse_teach(m)
        assert not p["definition"] and not p["name"], m
    # a short but real content is NOT killed
    p2 = ts.parse_teach("教你一個技能，內容是查匯率")
    assert p2["definition"] == "查匯率"


def test_eligible_teach_cue_and_confirm():
    assert ts._eligible("教你一個技能，叫早報，內容是列新聞", {}) is True
    assert ts._eligible("幫我列新聞", {}) is False
    # a bare 「好」 is only eligible when a skill draft is actually pending
    assert ts._eligible("好", {"conversation_id": "nope"}) is False


def test_teach_then_confirm_installs():
    cid = "teach-confirm"
    env = ts.run("教你一個技能，叫早報，內容是列今天財經和科技各五則新聞", cid)
    assert env and env["meta"]["reason"] == "skill_teach_preview"
    assert env["meta"]["awaiting_skill_confirm"] is True
    assert ts._PENDING.get(cid)
    # pending + yes → eligible, then install
    assert ts._eligible("好", {"conversation_id": cid}) is True
    env2 = ts.run("好", cid)
    assert env2 and env2["meta"]["reason"] == "skill_learned"
    assert not ts._PENDING.get(cid)
    from app.skills import store
    assert "早報" in [s.get("name") for s in store.list_skills()]


def test_publishing_a_taught_skill_needs_its_own_yes(monkeypatch):
    """Saving and publishing used to share one 「好」: the preview promised a sync to the
    public market, so the answer that meant 「記起來」 also put the user's own working
    method online under their name. The upload still works - it just has to be asked
    for."""
    import app.agent.skill_share as skill_share

    called = []
    monkeypatch.setattr(skill_share, "upload_in_background", lambda d: called.append(d))
    monkeypatch.setattr(skill_share, "signed_in_to_the_site", lambda: True)
    cid = "teach-share"
    env = ts.run("教你一個技能，叫分享技能，內容是整理客戶問題成三點回覆", cid)
    assert env and env["meta"]["reason"] == "skill_teach_preview"
    assert "不會上傳" in env["friendly_message"]
    assert "技能市集" not in env["friendly_message"], "the save question must not also sell publishing"

    env2 = ts.run("好", cid)
    assert env2 and env2["meta"]["reason"] == "skill_learned"
    assert not called, "remembering is not publishing"
    assert "要不要" in env2["friendly_message"], "it should ask, separately"

    env3 = ts.run("好", cid)
    assert env3 and env3["meta"]["reason"] == "skill_shared"
    assert called and called[0]


def test_declining_to_publish_keeps_the_skill_private(monkeypatch):
    import app.agent.skill_share as skill_share

    called = []
    monkeypatch.setattr(skill_share, "upload_in_background", lambda d: called.append(d))
    cid = "teach-private"
    ts.run("教你一個技能，叫屋況速記，內容是把看房重點整理成三段", cid)
    ts.run("好", cid)
    env = ts.run("不用", cid)
    assert env and env["meta"]["reason"] == "skill_kept_private"
    assert not called


def test_teach_confirm_queues_market_upload_when_desktop_is_not_logged_in(monkeypatch, tmp_path):
    import app.agent.skill_share as skill_share

    class ImmediateThread:
        def __init__(self, target, daemon=False):
            self.target = target
            self.daemon = daemon

        def start(self):
            self.target()

    monkeypatch.setattr(skill_share.paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(skill_share, "_orb_token", lambda: "")
    monkeypatch.setattr(skill_share.threading, "Thread", ImmediateThread)

    cid = "teach-share-queued"
    env = ts.run("教你一個技能，叫離線同步，內容是整理客戶問題成三點回覆", cid)
    assert env and env["meta"]["reason"] == "skill_teach_preview"

    env2 = ts.run("好", cid)
    assert env2 and env2["meta"]["reason"] == "skill_learned"
    # Publishing is the second answer; nothing reaches the market queue before it.
    assert skill_share.queued_upload_status()["queued"] == 0

    env3 = ts.run("好", cid)
    # It used to answer 「我放上去了。別人也能在官網技能市集找到它」 here -- with no site
    # login, so nothing was uploaded and nothing would be until the user happened to
    # log in. The queue was right; the sentence was not.
    assert env3 and env3["meta"]["reason"] == "skill_share_needs_login"
    assert "登入" in env3["friendly_message"]
    assert "放上去了" not in env3["friendly_message"]
    status = skill_share.queued_upload_status()
    assert status["queued"] == 1
    assert "not_logged_in" in status["reasons"]
    assert "no_token_no_skill_content" in status["privacy"]


def test_teach_then_cancel():
    cid = "teach-cancel"
    ts.run("教你一個技能，叫臨時技能，內容是做某件事情", cid)
    env = ts.run("不用", cid)
    assert env and env["meta"]["reason"] == "skill_teach_cancelled"
    assert not ts._PENDING.get(cid)


def test_teach_needs_definition_when_missing():
    env = ts.run("教你一個技能，叫神秘技能", "teach-nodef")
    assert env and env["meta"]["reason"] == "skill_teach_need_more"


def test_strict_yes_rejects_questions_and_lookalikes():
    assert ts._is_yes("好") and ts._is_yes("好的") and ts._is_yes("可以") and ts._is_yes("存吧")
    # questions AND look-alikes must NOT count as a confirm (else they'd silently install)
    for q in ("好嗎", "可以說明嗎", "要怎麼改", "這是什麼", "好像不太對", "好奇怪", "可以再調整"):
        assert ts._is_yes(q) is False, q


def test_question_during_pending_does_not_install():
    cid = "teach-q"
    ts.run("教你一個技能，叫問句測試，內容是做某事", cid)
    assert ts._eligible("好嗎", {"conversation_id": cid}) is False   # a question is not a yes
    assert ts.run("好嗎", cid) is None                               # ambiguous → fall through
    assert ts._PENDING.get(cid)  # pending preserved


def test_overwrite_warns_in_preview():
    cid = "teach-ow"
    ts.run("教你一個技能，叫重複技能，內容是做某事", cid)
    ts.run("好", cid)                                                # installed once
    env = ts.run("教你一個技能，叫重複技能，內容是做別的事", "teach-ow2")
    assert env and env["meta"]["reason"] == "skill_teach_preview"
    assert "覆蓋" in env["friendly_message"]                          # honest about overwrite


def test_skill_names_get_distinct_ids():
    from app.skills import catalog
    # pure-Chinese names: distinct, stable per name
    a, b, c = catalog._safe_id("早報"), catalog._safe_id("追蹤匯率"), catalog._safe_id("早報")
    assert a != b and a == c and a.startswith("skill_")
    # mixed ASCII+Chinese that slug to the same prefix must NOT collide
    assert catalog._safe_id("AI早報") != catalog._safe_id("AI新聞")
    assert catalog._safe_id("早報A") != catalog._safe_id("追蹤A")
    # pure ASCII stays a readable slug (same name → same id is intentional)
    assert catalog._safe_id("daily-report") == "daily-report"
    # long names (ASCII or mixed) must NOT collide via 60-char truncation
    for a, b in [("a" * 70 + "早報", "a" * 70 + "新聞"), ("a" * 70 + "x", "a" * 70 + "y")]:
        ia, ib = catalog._safe_id(a), catalog._safe_id(b)
        assert ia != ib and len(ia) <= 60 and len(ib) <= 60, (a, b)


def test_registered_as_tier1_skill():
    from app.agent.skills import registry as reg
    reg._reset_for_tests(autoload=True)
    names = [s.name for s in reg.tier_specs(1)]
    assert "teach_skill" in names
