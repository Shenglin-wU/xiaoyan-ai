"""Agent skill self-learning tools (search + install) through the executor.

search_skills is read-only (catalog + GitHub). install_skill ADDS a skill, so it only runs
after confirmation (here passed explicitly) and installs from a local candidate dir — no
network needed. Records the manifest so the tools are exposed to the LLM.
"""

from __future__ import annotations

from app import paths
from app.agent import executor
from app.tools import manifest


def test_search_skills_finds_catalog_matches_and_records_manifest():
    r = executor.run_tool("search_skills", {"query": "提醒"}, confirmed=False)
    assert r.success and r.verified, f"search_skills: {r.error_type} / {r.summary}"
    skills = r.data["skills"]
    assert isinstance(skills, list) and skills
    assert any(s.get("source") == "catalog" for s in skills)   # at least the built-in matches
    manifest.record([{"tool_name": "search_skills",
                      "test_name": "test_search_skills_finds_catalog_matches_and_records_manifest",
                      "passed": True}])


def test_search_skills_empty_query_is_rejected():
    r = executor.run_tool("search_skills", {"query": "   "}, confirmed=False)
    assert not r.success and r.error_type == "empty_query"


def test_install_skill_from_local_dir_after_confirm_and_records_manifest(tmp_path):
    # A valid candidate skill folder (skill.json + SKILL.md), installed via the confirmed path.
    src = tmp_path / "cand_skill"
    src.mkdir()
    (src / "skill.json").write_text(
        '{"id":"agent_install_demo","name":"安裝示範","description":"d","version":"0.1.0",'
        '"permissions":[]}', encoding="utf-8")
    (src / "SKILL.md").write_text("# 安裝示範\n步驟。", encoding="utf-8")

    r = executor.run_tool("install_skill", {"source_dir": str(src)}, confirmed=True)
    assert r.success and r.verified, f"install_skill: {r.error_type} / {r.summary}"
    assert (paths.SKILLS_PATH / "agent_install_demo" / "skill.json").exists()  # really installed
    manifest.record([{"tool_name": "install_skill",
                      "test_name": "test_install_skill_from_local_dir_after_confirm_and_records_manifest",
                      "passed": True}])


def test_install_skill_without_source_is_honest():
    r = executor.run_tool("install_skill", {}, confirmed=True)
    assert not r.success and r.error_type == "no_skill_source"
