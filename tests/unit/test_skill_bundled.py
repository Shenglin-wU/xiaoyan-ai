import json

from app import paths
from app.skills import bundled, runtime, store
from app.tools import registry as tool_registry


def test_bundled_skills_install_as_declarative_guidance(monkeypatch, tmp_path):
    skill_root = tmp_path / "skills"
    monkeypatch.setattr(paths, "SKILLS_PATH", skill_root)

    changed = bundled.sync()

    assert "professional_research_brief" in changed
    assert "taiwan_real_estate_advisor" in changed
    installed = {item["id"]: item for item in store.list_skills()}
    assert installed["web_task_operator"]["managed_by"] == "xiaoyan"
    assert installed["web_task_operator"]["allowed_tools"]
    assert not list(skill_root.rglob("*.py"))
    assert not list(skill_root.rglob("*.ps1"))
    assert not list(skill_root.rglob("*.bat"))


def test_bundled_sync_does_not_overwrite_user_skill(monkeypatch, tmp_path):
    skill_root = tmp_path / "skills"
    destination = skill_root / "document_delivery"
    destination.mkdir(parents=True)
    manifest = {
        "id": "document_delivery",
        "name": "我的文件流程",
        "description": "使用者自己建立的同名技能",
        "version": "9.0.0",
        "permissions": [],
        "triggers": ["我的流程"],
        "allowed_tools": [],
        "enabled": True,
    }
    (destination / "skill.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    (destination / "SKILL.md").write_text("不可覆蓋", encoding="utf-8")
    monkeypatch.setattr(paths, "SKILLS_PATH", skill_root)

    bundled.sync()

    assert store.read_skill("document_delivery")["name"] == "我的文件流程"
    assert (destination / "SKILL.md").read_text(encoding="utf-8") == "不可覆蓋"


def test_chinese_trigger_selects_relevant_bundled_skill(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "SKILLS_PATH", tmp_path / "skills")

    selected = runtime.select_for_task(
        "我是房仲，請給我免費而且觸及率高的物件推廣建議", limit=2
    )

    ids = [item["id"] for item in selected]
    assert ids[0] == "taiwan_real_estate_advisor"
    assert "professional_research_brief" in ids


def test_realtor_marketing_question_does_not_fall_back_to_search_list(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "SKILLS_PATH", tmp_path / "skills")

    selected = runtime.select_for_task(
        "我是仲介業務，想在網路上免費推廣物件，除了 FB 還有哪些觸及率高的平台？",
        limit=2,
    )

    ids = [item["id"] for item in selected]
    assert ids == ["taiwan_real_estate_advisor", "professional_research_brief"]


def test_document_request_activates_delivery_rules(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "SKILLS_PATH", tmp_path / "skills")

    note = runtime.context_note("把剛剛的資料整理成 PDF 給我下載")

    assert "document_delivery" in note
    assert "PDF 就交付 PDF" in note
    assert "不可把搜尋結果或操作教學冒充交付成果" in note


def test_bundled_skills_declare_only_existing_tools(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "SKILLS_PATH", tmp_path / "skills")
    tool_registry.ensure_loaded()
    known = {spec.name for spec in tool_registry.all_specs()}

    for skill in store.list_skills():
        assert set(skill["allowed_tools"]) <= known
