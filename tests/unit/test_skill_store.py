import json

from app.skills import store


def test_skill_candidate_requires_owner_confirmation(tmp_path):
    d = tmp_path / "my_skill"
    d.mkdir()
    (d / "skill.json").write_text(json.dumps({
        "id": "real_estate_writer",
        "name": "房地產貼文助手",
        "description": "整理房地產資料並產生社群草稿。",
        "version": "0.1.0",
        "permissions": ["web_research"],
    }, ensure_ascii=False), encoding="utf-8")
    (d / "SKILL.md").write_text("先查來源，再寫草稿。", encoding="utf-8")

    preview = store.inspect_candidate(str(d))
    assert preview["ok"] is True
    assert preview["requires_owner_confirmation"] is True
    blocked = store.install_from_local(str(d), owner_confirmed=False)
    assert blocked["reason"] == "owner_confirmation_required"


def test_invalid_skill_rejected(tmp_path):
    d = tmp_path / "bad"
    d.mkdir()
    (d / "skill.json").write_text("{}", encoding="utf-8")
    res = store.inspect_candidate(str(d))
    assert res["ok"] is False
