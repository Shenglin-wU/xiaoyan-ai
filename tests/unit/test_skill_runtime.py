import json

from app import paths
from app.skills import runtime, store


def test_runtime_selects_installed_skill_and_injects_instructions():
    paths.ensure_dirs()
    skill_dir = paths.SKILLS_PATH / "fb_publish_helper"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "skill.json").write_text(json.dumps({
        "id": "fb_publish_helper",
        "name": "FB 發文助手",
        "description": "協助 Facebook 貼文草稿、填入與發布驗證。",
        "version": "0.1.0",
        "permissions": ["browser", "external_publish"],
        "enabled": True,
    }, ensure_ascii=False), encoding="utf-8")
    (skill_dir / "SKILL.md").write_text(
        "FB 發文時，草稿審閱文字不要貼到平台；只貼文章本體。", encoding="utf-8")

    selected = runtime.select_for_task("幫我在 FB 發文", limit=1)
    assert selected[0]["id"] == "fb_publish_helper"
    note = runtime.context_note("幫我在 FB 發文")
    assert "Skill hints" in note
    assert "只貼文章本體" in note

    detail = store.read_skill("fb_publish_helper")
    assert detail["name"] == "FB 發文助手"


def test_runtime_falls_back_to_catalog_suggestion():
    note = runtime.context_note("幫我畫一張產品海報")
    assert "image_creator" in note
