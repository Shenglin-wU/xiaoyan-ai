"""Skill management API."""

from __future__ import annotations

from pydantic import BaseModel
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response

from app.skills import catalog, lifecycle, store, web_discovery

api = APIRouter(prefix="/api")


class SkillInstallRequest(BaseModel):
    source_dir: str
    owner_confirmed: bool = False


class SkillSuggestRequest(BaseModel):
    query: str
    limit: int = 5


class SkillGenerateRequest(BaseModel):
    prompt: str
    skill_id: str = ""
    name: str = ""


class SkillWebSearchRequest(BaseModel):
    query: str
    limit: int = 8


class SkillImportGithubRequest(BaseModel):
    url: str
    skill_id: str = ""


class SkillLearnUrlRequest(BaseModel):
    url: str
    name: str = ""
    skill_id: str = ""


class SkillToggleRequest(BaseModel):
    enabled: bool


class SkillConfirmRequest(BaseModel):
    owner_confirmed: bool = False


class SkillRollbackRequest(SkillConfirmRequest):
    revision: str


class SkillDiffRequest(BaseModel):
    source_dir: str


class SkillOutcomeCandidateRequest(BaseModel):
    outcome: dict
    skill: dict
    instructions: str
    trigger: str


class SkillApproveRequest(SkillConfirmRequest):
    source_dir: str


@api.get("/skills")
def list_skills() -> dict:
    return {"ok": True, "skills": store.list_skills()}


@api.get("/skills/catalog")
def skill_catalog() -> dict:
    return {"ok": True, "catalog": catalog.list_catalog()}


@api.get("/skills/remote-sources")
def skill_remote_sources() -> dict:
    return {"ok": True, "sources": web_discovery.sources()}


@api.get("/skills/market")
def market_skills(limit: int = 200) -> dict:
    """官網技能市集的公開清單(給對話球的市集面板)。必須在 /skills/{skill_id} 之前註冊。"""
    from app.agent import skill_share

    return skill_share.market_list(limit=limit)


@api.get("/skills/upload-queue")
def skill_upload_queue() -> dict:
    """Privacy-safe status for pending user-taught skill marketplace uploads."""
    from app.agent import skill_share

    return skill_share.queued_upload_status()


@api.post("/skills/upload-queue/retry")
def retry_skill_upload_queue(limit: int = 5) -> dict:
    """Retry pending user-taught skill uploads without exposing skill contents."""
    from app.agent import skill_share

    return skill_share.process_upload_queue(limit=limit)


@api.get("/skills/{skill_id}/export")
def export_skill(skill_id: str):
    """Download an installed skill as a shareable .zip (skill.json + SKILL.md + files)."""
    try:
        fname, data = store.export_skill_zip(skill_id)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=404)
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@api.post("/skills/suggest")
def suggest_skill(req: SkillSuggestRequest) -> dict:
    return {"ok": True, "suggestions": catalog.suggest(req.query, limit=req.limit)}


@api.post("/skills/generate-candidate")
def generate_skill_candidate(req: SkillGenerateRequest) -> dict:
    return catalog.generate_candidate(prompt=req.prompt, skill_id=req.skill_id, name=req.name)


@api.post("/skills/candidates/from-outcome")
def generate_outcome_candidate(req: SkillOutcomeCandidateRequest) -> dict:
    return lifecycle.create_verified_candidate(
        outcome=req.outcome,
        skill=req.skill,
        instructions=req.instructions,
        trigger=req.trigger,
    )


@api.post("/skills/candidates/approve")
def approve_outcome_candidate(req: SkillApproveRequest) -> dict:
    return lifecycle.approve_candidate(req.source_dir, owner_confirmed=req.owner_confirmed)


@api.post("/skills/search-web")
def search_web_skills(req: SkillWebSearchRequest) -> dict:
    return web_discovery.search(req.query, limit=req.limit)


@api.post("/skills/import-github")
def import_github_skill(req: SkillImportGithubRequest) -> dict:
    return web_discovery.import_github_skill(req.url, skill_id=req.skill_id)


@api.post("/skills/learn-url")
def learn_url_skill(req: SkillLearnUrlRequest) -> dict:
    """把任意連結學成本機技能草稿(GitHub 走匯入,其他抓頁面內容)。安裝仍需擁有者確認。"""
    return web_discovery.learn_from_url(req.url, name=req.name, skill_id=req.skill_id)


def _skill_call(fn, *args, **kwargs):
    """Run a per-skill store call; a missing skill is 404 and a malformed id or
    manifest is 400 — never a bare 500."""
    try:
        return fn(*args, **kwargs)
    except store.SkillNotFoundError as exc:
        raise HTTPException(status_code=404, detail="找不到這個技能。") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"技能 id 或內容不正確：{exc}") from exc


@api.get("/skills/{skill_id}")
def read_skill(skill_id: str) -> dict:
    return {"ok": True, "skill": _skill_call(store.read_skill, skill_id)}


@api.post("/skills/{skill_id}/enabled")
def toggle_skill(skill_id: str, req: SkillToggleRequest) -> dict:
    return _skill_call(store.set_enabled, skill_id, req.enabled)


@api.delete("/skills/{skill_id}")
def delete_skill(skill_id: str, owner_confirmed: bool = False) -> dict:
    return _skill_call(store.delete_skill, skill_id, owner_confirmed=owner_confirmed)


@api.get("/skills/{skill_id}/history")
def skill_history(skill_id: str) -> dict:
    return {"ok": True, "history": _skill_call(store.version_history, skill_id)}


@api.post("/skills/{skill_id}/rollback")
def rollback_skill(skill_id: str, req: SkillRollbackRequest) -> dict:
    res = _skill_call(store.rollback, skill_id, req.revision,
                      owner_confirmed=req.owner_confirmed)
    if res.get("reason") == "revision_not_found":
        raise HTTPException(status_code=404, detail="找不到這個技能的那個版本。")
    return res


@api.post("/skills/{skill_id}/diff")
def diff_skill(skill_id: str, req: SkillDiffRequest) -> dict:
    return _skill_call(lifecycle.diff_candidate, skill_id, req.source_dir)


@api.post("/skills/inspect")
def inspect_skill(req: SkillInstallRequest) -> dict:
    return store.inspect_candidate(req.source_dir)


@api.post("/skills/install-local")
def install_local_skill(req: SkillInstallRequest) -> dict:
    return store.install_from_local(req.source_dir, owner_confirmed=req.owner_confirmed)


@api.post("/skills/install-zip")
async def install_zip_skill(file: UploadFile = File(...),
                            owner_confirmed: bool = Form(False)) -> dict:
    """Install a downloaded marketplace zip after explicit owner confirmation."""
    data = await file.read()
    return store.install_from_zip_bytes(
        data,
        owner_confirmed=owner_confirmed,
        source_name=file.filename or "market_skill.zip",
    )


class MarketInstallRequest(BaseModel):
    id: int | str


@api.post("/skills/market-install")
def market_install(req: MarketInstallRequest) -> dict:
    """從官網市集一鍵下載並安裝到本機。"""
    from app.agent import skill_share

    return skill_share.install_from_market(req.id)
