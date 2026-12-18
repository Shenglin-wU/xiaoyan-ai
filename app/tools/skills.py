"""Skill self-learning tools for the agent — so 小言 can, IN CONVERSATION, search the web for
a skill, then learn (install) it with the owner's confirmation, and afterwards use it.

`search_skills` is read-only (catalog + GitHub). `install_skill` ADDS an external skill to the
machine, so it is confirmation-gated (medium risk): the safety gate pauses for the owner's OK
before the handler runs — installing without consent is impossible. Installed skills are
guidance for the normal loop (skill_runtime injects them), never executable shortcuts around
safety.
"""

from __future__ import annotations

from app.skills import catalog, store, web_discovery
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _search_skills(payload: dict) -> ToolResult:
    query = (payload.get("query") or "").strip()
    if not query:
        return results.fail("empty_query", "你想找什麼樣的技能？")
    found: list[dict] = []
    for s in (catalog.suggest(query, limit=5) or []):
        found.append({"source": "catalog", "id": s.get("id"), "name": s.get("name"),
                      "description": s.get("description")})
    try:
        web = web_discovery.search(query, limit=6)
        repos = (web.get("repositories") if isinstance(web, dict) else None) or []
        for r in repos[:6]:
            found.append({"source": "github", "url": r.get("url"), "name": r.get("name"),
                          "description": r.get("description"), "stars": r.get("stars")})
    except Exception:  # noqa: BLE001 — GitHub down → still return catalog matches
        pass
    if not found:
        return results.fail("no_skills_found",
                            f"我在技能庫和網路上都沒找到跟「{query}」相關的技能。")
    lines = []
    for f in found[:8]:
        tag = "內建" if f["source"] == "catalog" else "GitHub"
        # Carry the id / url so the model can actually ASK for one. Naming a skill
        # without saying how to refer to it is why the follow-up could not install.
        extra = f"（網址：{f.get('url')}）" if f.get("url") else f"（編號：{f.get('id')}）"
        lines.append(f"- [{tag}] {f.get('name') or f.get('id')}：{f.get('description') or ''}{extra}")
    summary = (f"找到 {len(found)} 個可能相關的技能（要學哪個就跟我說，安裝前我會先請你確認）：\n"
               + "\n".join(lines))
    return results.ok(summary, data={"skills": found}, executed=True, verified=True,
                      verification_evidence=["skill_search"])


def _catalog_id_for_name(text: str) -> str:
    """Resolve a display name to a catalogue id: 客服回覆助理 -> customer_service."""
    wanted = (text or "").strip().casefold()
    if not wanted:
        return ""
    for item in catalog.list_catalog():
        name = str(item.get("name") or "").strip().casefold()
        if name and (name == wanted or name in wanted or wanted in name):
            return str(item.get("id") or "")
    return ""


def _install_skill(payload: dict) -> ToolResult:
    """Install a skill (only runs AFTER the owner confirms — the safety gate enforces that).
    Accepts a GitHub URL (download → install) or a local candidate dir (from a prior step)."""
    url = (payload.get("github_url") or payload.get("url") or "").strip()
    source_dir = (payload.get("source_dir") or "").strip()
    skill_id = (payload.get("skill_id") or "").strip()
    if url:
        imp = web_discovery.import_github_skill(url, skill_id=skill_id)
        if not (isinstance(imp, dict) and imp.get("ok")):
            return results.fail("skill_import_failed",
                                "我沒辦法從那個網址抓到可用的技能（可能不是技能格式或網址不對）。")
        source_dir = imp.get("candidate_dir") or ""
    # A person names a skill the way it is displayed. Requiring the internal id for
    # 「安裝客服回覆助理」 is friction that the model answered by claiming the install
    # instead of doing it.
    if not source_dir and skill_id and skill_id not in {e["id"] for e in catalog.list_catalog()}:
        named = _catalog_id_for_name(skill_id)
        if named:
            skill_id = named
    if not source_dir and skill_id:
        # A catalogue skill is offered by id and has no URL. Without this branch the
        # only answer to 「把第一個學起來」 was 「請給我 GitHub 網址」 for something the
        # search had just presented as ready to learn.
        draft = catalog.generate_from_catalog(skill_id)
        if draft and draft.get("ok"):
            source_dir = draft.get("candidate_dir") or ""
    if not source_dir:
        return results.fail(
            "no_skill_source",
            "我需要知道要裝哪一個：給我技能的 GitHub 網址，或搜尋結果裡的技能編號。")
    res = store.install_from_local(source_dir, owner_confirmed=True)   # only reached post-confirm
    if not (isinstance(res, dict) and res.get("ok")):
        return results.fail("skill_install_failed",
                            "安裝技能時沒成功，我沒有亂裝，也沒有改動其他東西。")
    inst = res.get("installed") or {}
    name = inst.get("name") or inst.get("id") or "新技能"
    return results.ok(f"已經幫你把「{name}」這個技能學起來了，之後遇到相關的任務我會直接用。",
                      data={"installed": inst}, executed=True, verified=True,
                      verification_evidence=["skill_installed"])


def _create_skill(payload: dict) -> ToolResult:
    """Make and install a skill 小言 wrote itself (local only, never shared)."""
    from app.skills import self_made

    made = self_made.create(name=payload.get("name", ""), triggers=payload.get("triggers"),
                            instructions=payload.get("instructions", ""),
                            description=payload.get("description", ""))
    if not made.get("ok"):
        return results.fail(made.get("reason") or "skill_not_made", made.get("message") or "技能沒做成。")
    skill = made["skill"]
    return results.ok(made["message"], data={"skill_id": skill.get("id"), "name": skill.get("name"),
                                             "triggers": made["triggers"],
                                             "replaced": made["replaced"]},
                      executed=True, verified=True,
                      verification_evidence=["skill_installed", "skill_listed_after_install"])


def _map_create(args: dict) -> dict:
    return {k: args.get(k) for k in ("name", "triggers", "instructions", "description")}


def _map_search(args: dict) -> dict:
    return {"query": args.get("query") or args.get("q") or ""}


def _map_install(args: dict) -> dict:
    return {"github_url": args.get("github_url") or args.get("url") or "",
            "source_dir": args.get("source_dir") or "",
            "skill_id": args.get("skill_id") or ""}


_SPECS = [
    ToolSpec(
        name="search_skills",
        description="上網（內建技能庫＋GitHub）搜尋『技能 / skill』。使用者說「去網路找一個…的技能」"
                    "「有沒有可以…的技能」時用這個，回傳找到的技能清單給使用者看。唯讀，不會安裝。",
        parameters_schema={"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string", "description": "要找的技能主題，例如「排程提醒」「整理發票」"}}},
        handler=_search_skills, capability=_available, payload_mapper=_map_search,
        risk_level="low", state=STABLE, has_integration_test=True, domain="skill",
        capability_category="query",
    ),
    ToolSpec(
        name="install_skill",
        description="把一個技能『學起來（安裝到本機）』。使用者說「把這個學起來」「安裝這個技能」"
                    "時用。給 GitHub 網址，或給 search_skills 結果裡的技能編號（內建技能沒有網址，"
                    "只有編號）。這是唯一的安裝方式——不要只回覆說會去安裝，要實際呼叫這個工具。"
                    "安裝會改動本機，所以一定會先請使用者確認後才裝。",
        parameters_schema={"type": "object", "properties": {
            "github_url": {"type": "string", "description": "技能的 GitHub 網址（從搜尋結果來）"},
            "skill_id": {"type": "string",
                         "description": "內建技能的編號，例如 office_document（從 search_skills 結果來）"}}},
        handler=_install_skill, capability=_available, payload_mapper=_map_install,
        risk_level="medium", state=STABLE, has_integration_test=True, domain="skill",
    ),
    ToolSpec(
        name="create_skill",
        description=("自己做一個新技能（專屬小助理／工作流），只存在這台電腦："
                     "使用者要你「做一個專門…的助理」「把這套流程記成技能」，或答應把常做的事存起來時用。"
                     "triggers 放 1–3 句他以後會說的叫法（3 字以上、不要是一般用語）；"
                     "instructions 一步一步寫清楚：要用哪些工具、查什麼、產出什麼檔、存到哪、怎麼回報。"
                     "做好後把叫法告訴他。不要用來記單純的事實或提醒（那是 memory_update / reminder_create）。"),
        parameters_schema={"type": "object", "required": ["name", "triggers", "instructions"],
                           "properties": {
            "name": {"type": "string", "description": "技能名稱（20 字內）"},
            "triggers": {"type": "array", "items": {"type": "string"},
                         "description": "以後叫它的說法，例如「整理本週發票」"},
            "instructions": {"type": "string", "description": "照做的步驟"},
            "description": {"type": "string", "description": "一句話說明它做什麼"}}},
        handler=_create_skill, capability=_available, payload_mapper=_map_create,
        risk_level="low", state=STABLE, has_integration_test=True, domain="skill",
    ),
]

for _spec in _SPECS:
    register(_spec)
