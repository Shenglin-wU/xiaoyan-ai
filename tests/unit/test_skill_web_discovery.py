from pathlib import Path

from app.skills import store, web_discovery


def test_known_remote_sources_include_public_registries():
    sources = web_discovery.sources()
    ids = {s["id"] for s in sources}
    assert "openai-agent-skills-docs" in ids
    assert "voltagent-awesome-agent-skills" in ids


def test_parse_github_skill_urls():
    p = web_discovery._parse_github_url(  # noqa: SLF001
        "https://github.com/owner/repo/tree/main/skills/foo")
    assert p == ("owner", "repo", "main", "skills/foo")
    p2 = web_discovery._parse_github_url(  # noqa: SLF001
        "https://github.com/owner/repo/blob/dev/skills/foo/SKILL.md")
    assert p2 == ("owner", "repo", "dev", "skills/foo")


def test_import_github_skill_as_candidate(monkeypatch):
    def fake_get(url, *, required=True):
        if url.endswith("/SKILL.md"):
            return "# Demo Skill\n\nUse this carefully."
        if url.endswith("/skill.json"):
            return '{"name":"Demo Skill","description":"A demo","permissions":["browser"]}'
        raise AssertionError(url)

    monkeypatch.setattr(web_discovery, "_get_text", fake_get)
    res = web_discovery.import_github_skill(
        "https://github.com/owner/repo/tree/main/skills/demo",
        skill_id="demo_skill",
    )

    assert res["ok"] is True
    p = Path(res["candidate_dir"])
    assert (p / "SKILL.md").exists()
    preview = store.inspect_candidate(str(p))
    assert preview["ok"] is True
    blocked = store.install_from_local(str(p), owner_confirmed=False)
    assert blocked["reason"] == "owner_confirmation_required"
