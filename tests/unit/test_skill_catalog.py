from pathlib import Path

from app.skills import catalog, store


def test_catalog_suggests_universal_skills():
    s = catalog.suggest("我要每天搜尋最新 AI 新聞整理簡報")
    ids = [x["id"] for x in s]
    assert "daily_briefing" in ids
    assert "schedule_manager" in ids


def test_generate_skill_candidate_then_owner_install():
    r = catalog.generate_candidate(prompt="幫診所整理衛教文與客服回覆",
                                   skill_id="clinic_reply_helper")
    assert r["ok"] is True
    p = Path(r["candidate_dir"])
    assert (p / "skill.json").exists()
    assert (p / "SKILL.md").exists()

    preview = store.inspect_candidate(str(p))
    assert preview["ok"] is True
    blocked = store.install_from_local(str(p), owner_confirmed=False)
    assert blocked["reason"] == "owner_confirmation_required"
    installed = store.install_from_local(str(p), owner_confirmed=True)
    assert installed["ok"] is True
