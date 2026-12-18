"""Standing assignments: the page the owner operates (/assignments) and its API.

Local only (127.0.0.1, like every other 小言 API). In Phase 1 every assignment publishes
to the local mock platform; the page also offers the test controls - run the scheduler
at a chosen time, make a mock platform misbehave, ask the next draft to carry an
unverifiable fact or an unsafe promise.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app import paths
from app.assignments import commands, engine, store

router = APIRouter()


class SayRequest(BaseModel):
    text: str
    confirm: bool = False


class DraftRequest(BaseModel):
    text: Optional[str] = None
    reason: Optional[str] = None


class NoteRequest(BaseModel):
    text: str = ""


class BudgetRequest(BaseModel):
    daily_usd: Optional[float] = None
    monthly_usd: Optional[float] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    real_ai_enabled: Optional[bool] = None
    usage_checked: bool = False
    confirm: bool = False


class SourceRequest(BaseModel):
    kind: str
    target: str
    name: str = ""
    pillar: str = ""
    official: Optional[bool] = None
    approve: bool = False
    confirm: bool = False


class ResearchSettingsRequest(BaseModel):
    enabled: Optional[bool] = None
    auto_collect: Optional[bool] = None
    freshness_days: Optional[int] = None
    pillars: Optional[list[dict]] = None
    news_expire_days: Optional[int] = None
    recheck_hours: Optional[int] = None


class PermissionRequest(BaseModel):
    kind: str
    scope: str = ""
    mode: str = ""
    confirm: bool = False


class MediaRequest(BaseModel):
    folder: str = ""
    path: str = ""
    mode: str = "ask_new"
    confirm: bool = False


class PerformanceRequest(BaseModel):
    draft_id: str = ""
    metrics: dict[str, Any] = {}
    observed_at: Optional[str] = None      # 「2026-11-20T21:00」, local time; empty = now
    adjust: Optional[bool] = None
    confirm: bool = False


class ConfirmRequest(BaseModel):
    confirm: bool = False


class SimulateRequest(BaseModel):
    days: int = 7


class TickRequest(BaseModel):
    at: Optional[str] = None             # 「2026-11-16T09:01」 local time, to test a schedule


class ConditionRequest(BaseModel):
    condition: str


class EditRequest(BaseModel):
    times: Optional[list[str]] = None
    topics: Optional[list[str]] = None
    audience: Optional[str] = None
    style: Optional[str] = None
    avoid: Optional[list[str]] = None
    media_folders: Optional[list[str]] = None
    source_folder: Optional[str] = None
    posts_per_day: Optional[int] = None
    writer_calls_per_day: Optional[int] = None
    test_next: Optional[str] = None
    writer: Optional[str] = None
    goal: Optional[str] = None
    instructions: Optional[str] = None


@router.get("/assignments", response_class=HTMLResponse)
def page() -> str:
    return (paths.WEB_STATIC_PATH / "assignments.html").read_text(encoding="utf-8")


def _overview(at: Optional[datetime] = None) -> dict[str, Any]:
    from app.runtime import notifications, run_ledger
    from app.social import account_guard, mock_platform

    from app.runtime import ai_budget
    from app.social import ai_writer, editorial_memory, platforms

    from app.social import research_link

    from app.assignments import permissions
    from app.media_library import match as media_match

    out = engine.overview(at)
    for a in out["assignments"]:
        a["editorial"] = editorial_memory.view(a["id"])
        a["permissions"] = permissions.view(a["id"])
        if a.get("kind") == "social":
            a["research"] = research_link.view(a)
            a["media"] = media_match.account_view(a)
            from app.social import ai_editor, performance

            a["performance"] = performance.view(a)
            if research_link.enabled(a):
                a["editor"] = ai_editor.view(a)
        a["writer_mode"] = ai_writer.mode_of(a)
        a["writer_label"] = ai_writer.label(a["writer_mode"], ai_budget.settings())
    out["budget"] = {**ai_budget.summary(), **_estimate()}
    out["writer_modes"] = {m: ai_writer.label(m, ai_budget.settings()) for m in ai_writer.MODES}
    out["platform_note"] = platforms.UNVERIFIED_NOTE
    out["platform_names"] = {k: p["name"] for k, p in platforms.PROFILES.items()}
    out["platforms"] = {p: {"condition": mock_platform.condition(p),
                            "paused": account_guard.paused(p)} for p in mock_platform.PLATFORMS}
    out["conditions"] = mock_platform.CONDITIONS
    out["feed"] = mock_platform.feed()[:30]
    out["runs"] = [r for r in run_ledger.recent(40) if str(r.get("job") or "").startswith("assignment:")]
    out["notices"] = [n for n in notifications.list_notifications(limit=15)]
    return out


def _estimate() -> dict[str, Any]:
    """What one post would cost on the pinned model (or the reference light model), from
    the tokens the simulated AI's requests really carried. An ESTIMATE, labelled so."""
    from app.runtime import ai_budget
    from app.social import ai_writer

    s = ai_budget.settings()
    pinned = bool(s.get("model"))
    model = s.get("model") or ai_writer.reference_model()
    provider = s.get("provider") or "gemini"
    which = (f"你選定的模型 {model}" if pinned else f"還沒選模型，先用小言平常的大腦模型 {model} 估")
    cap = ai_writer.output_cap_for(provider)
    sim = [r for r in ai_budget._ledger() if r.get("simulated")]
    if not sim or not model:
        return {"estimate": {"model": model, "model_basis": which, "per_post_usd": None,
                             "basis": "還沒有模擬請求可以估"}}
    tin = sum(int(r["input_tokens"]) for r in sim) / len(sim)
    tout = sum(int(r["output_tokens"]) for r in sim) / len(sim)
    per = ai_budget.cost(model, int(tin), int(tout))
    price = ai_budget.price(model)
    # What each request RESERVES before it goes out: the prompt plus the provider's whole
    # output allowance (the worst case). This - not the cost per post - is what a daily
    # limit is compared with, so a small limit lets fewer posts through than it seems.
    reserve = ai_budget.cost(model, int(tin), cap) if cap else None
    return {"estimate": {"model": model, "model_basis": which, "per_post_usd": per, "price_per_mtok": price,
                         "avg_input_tokens": int(tin), "avg_output_tokens": int(tout),
                         "per_month_one_a_day_usd": round(per * 30, 4) if per is not None else None,
                         "reserve_usd": reserve, "reserve_output_tokens": cap,
                         "basis": f"依 {len(sim)} 次模擬請求的平均字數估算（真的模型實際用量可能不同，思考的 token 也要算錢）"}}


@router.get("/api/assignments")
def overview() -> dict[str, Any]:
    return _overview()


@router.post("/api/assignments/budget")
def budget(req: BudgetRequest) -> dict[str, Any]:
    """The owner's AI spending settings. Switching real AI on is asked first, every time."""
    from app.runtime import ai_budget

    if req.real_ai_enabled and not req.confirm:
        return {"ok": True, "needs_confirmation": True,
                "message": "確定要開啟真的 AI 撰寫嗎？開啟後，長期任務會用你選的服務和模型寫稿，會產生費用（在每日與每月上限內）。",
                "overview": _overview()}
    s = ai_budget.update(daily_usd=req.daily_usd, monthly_usd=req.monthly_usd, provider=req.provider,
                         model=req.model, real_ai_enabled=req.real_ai_enabled, usage_checked=req.usage_checked)
    message = "已儲存。"
    if req.real_ai_enabled and not s["real_ai_enabled"]:
        message = "沒有開啟：要先選定服務和模型（價格要查得到），每日和每月上限都要大於 0。"
    return {"ok": True, "settings": s, "message": message, "overview": _overview()}


@router.post("/api/assignments/simulate-days")
def simulate_days(req: SimulateRequest) -> dict[str, Any]:
    """Fast-forward: run the scheduler at every prepare time and due time of the next
    `days` days (mock time). Nothing is approved for the owner; mock platforms only."""
    from datetime import timedelta

    days = max(1, min(int(req.days or 7), 14))
    start = engine.now_local()
    moments: set[datetime] = set()
    for a in store.all_assignments():
        if a.get("status") != store.ACTIVE:
            continue
        for d in range(0, days + 1):
            day = (start + timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
            for slot in engine.slots_on(a, day):
                if start < slot <= start + timedelta(days=days):
                    moments.add(slot - timedelta(minutes=50))
                    moments.add(slot + timedelta(minutes=1))
    totals = {"prepared": 0, "published": 0, "skipped": 0, "held": 0, "failed": 0}
    for at in sorted(m for m in moments if m > start):
        result = engine.tick(at)
        for k in totals:
            totals[k] += len(result.get(k) or [])
    return {"ok": True, "days": days, "ticks": len(moments), "totals": totals, "overview": _overview()}


@router.get("/api/assignments/{assignment_id}/media")
def media(assignment_id: int, path: str):
    """An approved media file of this assignment, for the draft preview - nothing else."""
    from fastapi.responses import FileResponse

    from app.social import planner

    p = planner.may_show(_need(assignment_id), path)
    if p is None:
        raise HTTPException(404, "不是這個任務核准的素材")
    return FileResponse(str(p))


@router.post("/api/assignments/say")
def say(req: SayRequest) -> dict[str, Any]:
    result = commands.say(req.text, confirm=req.confirm)
    return {**result, "overview": _overview()}


def _need(assignment_id: int) -> dict:
    a = store.get(assignment_id)
    if not a:
        raise HTTPException(404, "沒有這個長期任務")
    return a


@router.post("/api/assignments/{assignment_id}/{action}")
def act(assignment_id: int, action: str, req: Optional[EditRequest] = None) -> dict[str, Any]:
    a = _need(assignment_id)
    if action == "pause":
        engine.pause(assignment_id)
    elif action == "resume":
        engine.resume(assignment_id)
    elif action == "stop":
        engine.stop(assignment_id)
    elif action == "approve":
        engine.approve_auto_publish(assignment_id, True)
    elif action == "revoke":
        engine.approve_auto_publish(assignment_id, False)
    elif action == "edit" and req is not None:
        from app.social import ai_writer

        if req.writer is not None and req.writer not in ai_writer.MODES:
            raise HTTPException(400, "不認得的撰寫方式")
        spec = {k: v for k, v in (("topics", req.topics), ("audience", req.audience), ("style", req.style),
                                  ("avoid", req.avoid), ("media_folders", req.media_folders),
                                  ("source_folder", req.source_folder), ("test_next", req.test_next),
                                  ("writer", req.writer), ("goal", req.goal), ("instructions", req.instructions))
                if v is not None}
        budget = {k: v for k, v in (("posts_per_day", req.posts_per_day),
                                    ("writer_calls_per_day", req.writer_calls_per_day)) if v is not None}
        if req.media_folders is not None:          # the owner typed them: their grant, logged
            from app.assignments import permissions

            before = {permissions._resolved(f) for f in (a.get("spec") or {}).get("media_folders") or []}
            after = {permissions._resolved(f) for f in req.media_folders if f}
            for f in after - before:
                permissions.grant(assignment_id, "media_folder", f, source="owner", note_text="你在修改設定加入")
            for f in before - after:
                permissions.revoke(assignment_id, "media_folder", f, by="owner", reason="你在修改設定移除")
        engine.modify(assignment_id, spec=spec or None, schedule={"times": req.times} if req.times else None,
                      budget=budget or None)
    else:
        raise HTTPException(400, "不認得的動作")
    return {"ok": True, "assignment": store.get(a["id"]), "overview": _overview()}


@router.post("/api/assignments/{assignment_id}/memory/{action}")
def memory_act(assignment_id: int, action: str, req: NoteRequest) -> dict[str, Any]:
    """The owner's notes for this account's writing: feedback, a topic to avoid, or
    forgetting a learned preference."""
    from app.social import editorial_memory

    _need(assignment_id)
    if action == "feedback":
        editorial_memory.add_feedback(assignment_id, req.text)
        store.note(assignment_id, "feedback", f"你的意見：{req.text}"[:300])
    elif action == "avoid":
        editorial_memory.add_avoid(assignment_id, req.text)
        store.note(assignment_id, "feedback", f"以後避開：{req.text}"[:300])
    elif action == "forget-style":
        editorial_memory.remove_style(assignment_id, req.text)
    else:
        raise HTTPException(400, "不認得的動作")
    return {"ok": True, "overview": _overview()}


# ── the research desk (Phase 3, M1-M2) ───────────────────────────────────────────
def _research(a: dict) -> dict:
    from app.research.desk import sources

    return sources.normalise((a.get("spec") or {}).get("research"))


def _save_research(assignment_id: int, research: dict) -> None:
    store.update(assignment_id, spec={"research": research})


@router.post("/api/assignments/{assignment_id}/research/sources")
def research_add_source(assignment_id: int, req: SourceRequest) -> dict[str, Any]:
    """Add a source to this account's list. Approving it (so it may be READ) is asked first,
    naming the exact address that will be contacted."""
    from app.research.desk import sources

    a = _need(assignment_id)
    try:
        src = sources.make_source(req.kind, req.target, name=req.name, pillar=req.pillar,
                                  approved=req.approve and req.confirm, official=req.official)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if req.approve and not req.confirm:
        return {"ok": True, "needs_confirmation": True,
                "message": (f"確定授權小言讀這個來源嗎？會連到：{src['url']}（網站 {src['host']}）。"
                            "每次讀之前會先看它的 robots.txt，同一個網站兩次請求至少隔幾秒，不登入、不花錢。"),
                "overview": _overview()}
    research = _research(a)
    research["sources"] = [s for s in research["sources"] if s["id"] != src["id"]] + [src]
    _save_research(assignment_id, research)
    store.note(assignment_id, "research", f"加入研究來源：{src['name']}（{src['url']}）" + ("，已授權讀取" if src["approved"] else "，還沒授權讀取"))
    return {"ok": True, "source": src, "overview": _overview()}


@router.post("/api/assignments/{assignment_id}/research/sources/{source_id}/{action}")
def research_source_act(assignment_id: int, source_id: str, action: str, req: Optional[ConfirmRequest] = None) -> dict[str, Any]:
    import time as _time

    from app.research.desk import collector, sources

    a = _need(assignment_id)
    research = _research(a)
    src = next((s for s in research["sources"] if s["id"] == source_id), None)
    if src is None:
        raise HTTPException(404, "沒有這個來源")
    if action == "remove":
        research["sources"] = [s for s in research["sources"] if s["id"] != source_id]
        store.note(assignment_id, "research", f"移除研究來源：{src['name']}")
    elif action == "approve":
        if not (req and req.confirm):
            return {"ok": True, "needs_confirmation": True,
                    "message": f"確定授權小言讀這個來源嗎？會連到：{src['url']}（網站 {src['host']}）。",
                    "overview": _overview()}
        src.update(approved=True, approved_at=_time.time())
        store.note(assignment_id, "research", f"授權讀取研究來源：{src['name']}（{src['url']}）")
    elif action == "revoke":
        src.update(approved=False, approved_at=None)
        store.note(assignment_id, "research", f"收回研究來源的授權：{src['name']}")
    elif action == "resume":
        collector.resume_source(sources.profile_for_assignment(a)["key"], source_id)
    else:
        raise HTTPException(400, "不認得的動作")
    _save_research(assignment_id, research)
    return {"ok": True, "overview": _overview()}


@router.post("/api/assignments/{assignment_id}/research/settings")
def research_settings(assignment_id: int, req: ResearchSettingsRequest) -> dict[str, Any]:
    a = _need(assignment_id)
    research = _research(a)
    if req.enabled is not None:
        research["enabled"] = bool(req.enabled)
    if req.auto_collect is not None:
        research["auto_collect"] = bool(req.auto_collect)
    if req.freshness_days is not None:
        research["freshness_days"] = max(1, min(int(req.freshness_days), 90))
    if req.pillars is not None:
        research["pillars"] = req.pillars
    if req.news_expire_days is not None:
        research["news_expire_days"] = max(0, min(int(req.news_expire_days), 30))
    if req.recheck_hours is not None:
        research["recheck_hours"] = max(1, min(int(req.recheck_hours), 24 * 14))
    from app.research.desk import sources

    _save_research(assignment_id, sources.normalise(research))
    return {"ok": True, "overview": _overview()}


@router.post("/api/assignments/{assignment_id}/research/collect")
def research_collect(assignment_id: int, req: ConfirmRequest) -> dict[str, Any]:
    """Read the APPROVED sources now (network), then find topics again. Asked first, naming
    every site that will be contacted."""
    from app.research.desk import sources
    from app.social import research_link

    a = _need(assignment_id)
    profile = sources.profile_for_assignment(a)
    approved = sources.approved(profile)
    if not approved:
        return {"ok": False, "message": "還沒有授權任何來源，所以沒有讀。", "overview": _overview()}
    if not req.confirm:
        return {"ok": True, "needs_confirmation": True,
                "message": "會連到這些已授權的網站讀取（免費、不登入、先看 robots.txt）：\n"
                           + "\n".join(f"・{s['name']}：{s['url']}" for s in approved),
                "overview": _overview()}
    result = research_link.refresh(a)
    if research_link.enabled(a):
        result["calendar"] = research_link.plan_calendar(a)
    store.note(assignment_id, "research", f"收集完：新資料 {result['run']['new_items']} 則、外部請求 {len(result['run']['requests'])} 次；"
               f"主題 {len(result['topics'])} 個")
    return {"ok": True, "result": result, "overview": _overview()}


# ── M6: the account's permissions ───────────────────────────────────────────────
@router.post("/api/assignments/{assignment_id}/permissions/{action}")
def permissions_act(assignment_id: int, action: str, req: PermissionRequest) -> dict[str, Any]:
    """Grant (asked first), revoke, or answer a suggestion. Everything is logged with who and when."""
    from app.assignments import permissions

    a = _need(assignment_id)
    if req.kind not in permissions.KINDS:
        raise HTTPException(400, "不認得的授權種類")
    if action == "grant":
        if not req.confirm:
            what = {"category": f"同意寫「{req.scope.replace('|', '的')}」這類主題",
                    "auto_publish": ("讓整個帳號自動發布" if not req.scope else f"讓「{req.scope.replace('|', '的')}」這一類自動發布"),
                    "media_folder": f"讓小言使用「{req.scope}」裡的照片和影片",
                    "media_block": f"不要再用「{req.scope}」"}.get(req.kind, req.kind)
            return {"ok": True, "needs_confirmation": True,
                    "message": f"確定要{what}嗎？會記下是你在 {engine.now_local().strftime('%m/%d %H:%M')} 同意的，隨時可以收回。"
                               + ("（目前只會發到這台電腦上的模擬平台）" if req.kind == "auto_publish" else ""),
                    "overview": _overview()}
        if req.kind == "auto_publish" and not req.scope:
            engine.approve_auto_publish(assignment_id, True)
        else:
            permissions.grant(assignment_id, req.kind, req.scope, source="owner", mode=req.mode,
                              note_text="你在權限頁面同意")
    elif action == "revoke":
        if req.kind == "auto_publish" and not req.scope:
            engine.approve_auto_publish(assignment_id, False)
        else:
            permissions.revoke(assignment_id, req.kind, req.scope, by="owner", reason="你在權限頁面收回")
        if req.kind == "media_folder":
            spec_folders = [f for f in (a.get("spec") or {}).get("media_folders") or []
                            if permissions._resolved(f) != permissions._resolved(req.scope)]
            store.update(assignment_id, spec={"media_folders": spec_folders})
    elif action == "dismiss":
        permissions.dismiss_suggestion(assignment_id, req.kind, req.scope)
    else:
        raise HTTPException(400, "不認得的動作")
    store.note(assignment_id, "permission", f"{'同意' if action == 'grant' else '收回' if action == 'revoke' else '先不要'}："
               f"{permissions.KIND_ZH.get(req.kind, req.kind)} {req.scope}".strip())
    return {"ok": True, "overview": _overview()}


# ── M5: the authorised media library ────────────────────────────────────────────
@router.post("/api/assignments/{assignment_id}/media/{action}")
def media_act(assignment_id: int, action: str, req: MediaRequest) -> dict[str, Any]:
    """Add a folder (asked first), scan it, change how new files are treated, or say not to
    use one file. Originals are only read - never moved, renamed, changed or uploaded."""
    from pathlib import Path

    from app.assignments import permissions
    from app.media_library import match as media_match

    a = _need(assignment_id)
    result: dict[str, Any] = {}
    if action == "add-folder":
        folder = (req.folder or "").strip().strip('"')
        p = Path(folder)
        if not folder or not p.is_dir():
            raise HTTPException(400, "找不到這個資料夾")
        why_not = _unsafe_media_folder(p)
        if why_not:
            raise HTTPException(400, why_not)
        if not req.confirm:
            return {"ok": True, "needs_confirmation": True,
                    "message": (f"確定讓小言使用「{p.resolve()}」（含兩層子資料夾）裡的照片和影片嗎？小言只會讀取，"
                                "不會移動、改名、修改、刪除或上傳原始檔案。"
                                + ("第一次用到的檔案，那一篇會先給你核准。" if req.mode != "auto" else "任何檔案都可以直接使用。")),
                    "overview": _overview()}
        permissions.grant(assignment_id, "media_folder", str(p), source="owner", mode=req.mode or "ask_new",
                          note_text="你在素材庫加入")
        existing = list((a.get("spec") or {}).get("media_folders") or [])
        folders = list(dict.fromkeys(existing + [str(p.resolve())]))
        store.update(assignment_id, spec={"media_folders": folders})
        result = media_match.account_view(store.get(assignment_id) or a, scan=True)["scan"] or {}
    elif action == "scan":
        result = media_match.account_view(a, scan=True)["scan"] or {}
    elif action == "block":
        permissions.grant(assignment_id, "media_block", req.path, source="owner", note_text="你說不要用這個檔案")
    elif action == "unblock":
        permissions.revoke(assignment_id, "media_block", req.path, by="owner", reason="你說這個檔案可以用了")
    elif action == "mode":
        permissions.grant(assignment_id, "media_folder", req.folder, source="owner", mode=req.mode,
                          note_text="你改了新檔案的使用方式")
    else:
        raise HTTPException(400, "不認得的動作")
    return {"ok": True, "result": result, "overview": _overview()}


def _unsafe_media_folder(p) -> str:
    """A media folder is only READ, but a whole drive, the system, programs, other users'
    or the browser's private folders are never offered as a picture library."""
    import os

    try:
        r = p.resolve()
    except OSError:
        return "這個資料夾讀不到"
    if r.parent == r:
        return "不能把整個磁碟當素材資料夾，請選一個放照片或影片的資料夾"
    low = str(r).lower()
    system = [os.environ.get(k, "") for k in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")]
    if any(s and low.startswith(s.lower()) for s in system):
        return "這是系統或程式的資料夾，不能當素材資料夾"
    if any(part in low for part in ("\\.ssh", "\\appdata\\local\\google\\chrome", "\\appdata\\local\\microsoft\\edge",
                                    "\\appdata\\roaming\\microsoft\\credentials")):
        return "這是放私密資料的資料夾，不能當素材資料夾"
    return ""


@router.get("/api/assignments/{assignment_id}/media-thumb")
def media_thumb(assignment_id: int, path: str):
    """The small preview of an approved file (made by 小言; the original is not sent)."""
    from fastapi.responses import FileResponse

    from app.media_library import index
    from app.social import planner

    a = _need(assignment_id)
    row = index.get(path)
    if not row or not row.get("thumb") or planner.may_show(a, path) is None:
        raise HTTPException(404, "不是這個帳號核准的素材")
    thumb = planner.may_show(a, row["thumb"])
    if thumb is None:
        raise HTTPException(404, "沒有預覽圖")
    return FileResponse(str(thumb))


class CalendarRequest(BaseModel):
    slot: str = ""
    text: str = ""
    category: str = ""
    draft_id: str = ""


@router.post("/api/assignments/{assignment_id}/calendar/{action}")
def calendar_act(assignment_id: int, action: str, req: CalendarRequest) -> dict[str, Any]:
    """The seven-day calendar: plan again (no network), choose a slot's topic yourself, give
    a slot back to 小言, agree to (or withdraw) a kind of topic for a pillar."""
    from app.social import editorial_memory, research_link

    a = _need(assignment_id)
    result: dict[str, Any] = {}
    try:
        if action == "plan":
            result = research_link.plan_calendar(a)
        elif action == "owner":
            research_link.set_owner_topic(a, req.slot, req.text)
            store.note(assignment_id, "calendar", f"你指定 {req.slot[5:16].replace('T', ' ')} 寫「{req.text.strip()[:40]}」")
        elif action == "clear":
            research_link.clear_owner_topic(a, req.slot)
            result = research_link.plan_calendar(a)
        elif action == "approve-category":
            editorial_memory.approve_category(assignment_id, req.category)
            store.note(assignment_id, "calendar", f"你同意了這類主題：{req.category.replace('|', '的')}")
            if req.draft_id:                     # the held proposal is written now
                result = {"draft": engine.reprepare(req.draft_id)}
            research_link.plan_calendar(store.get(assignment_id) or a)
        elif action == "withdraw-category":
            editorial_memory.withdraw_category(assignment_id, req.category)
            store.note(assignment_id, "calendar", f"你收回了這類主題的同意：{req.category.replace('|', '的')}")
            research_link.plan_calendar(store.get(assignment_id) or a)
        else:
            raise HTTPException(400, "不認得的動作")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "result": result, "overview": _overview()}


@router.post("/api/assignments/{assignment_id}/research/rediscover")
def research_rediscover(assignment_id: int) -> dict[str, Any]:
    """Find topics again from what is already collected - no network."""
    from app.social import research_link

    a = _need(assignment_id)
    result = research_link.rediscover(a)
    if research_link.enabled(a):
        result["calendar"] = research_link.plan_calendar(a)
    return {"ok": True, "result": result, "overview": _overview()}


@router.post("/api/assignments/{assignment_id}/performance/{action}")
def performance_act(assignment_id: int, action: str, req: PerformanceRequest) -> dict[str, Any]:
    """Results of the account's posts (M7). record: numbers the owner typed in for one post;
    simulate: FICTIONAL demo numbers for posts that have none (labelled 模擬, asks first);
    forget-simulated: remove the demo numbers; settings: let results steer the order of
    topics or not. After new numbers the week is planned again (no network, no AI)."""
    from app.performance import store as pstore
    from app.social import performance, research_link

    a = _need(assignment_id)
    message = ""
    try:
        if action == "record":
            when = None
            if req.observed_at:
                when = datetime.fromisoformat(req.observed_at).replace(tzinfo=engine.tz()).timestamp()
            r = performance.record(a, req.draft_id, req.metrics, source="manual", observed_at=when)
            message = "這組數字之前就記過了，沒有重複計算。" if r["duplicate"] else "記下了（標示為「你輸入的」）。"
            if not r["duplicate"]:
                store.note(assignment_id, "performance", "你輸入了一篇貼文的成效數字")
        elif action == "simulate":
            if not req.confirm:
                return {"ok": False, "needs_confirm": True,
                        "message": "要替還沒有數字的已發出貼文加入「虛構的示範數字」嗎？這些數字會標示為「模擬」，"
                                   "只在發到本機模擬平台時參考，可以隨時清除。"}
            r = performance.simulate(a)
            message = f"加入了 {r['added']} 篇的虛構示範數字（標示為模擬）。"
            store.note(assignment_id, "performance", f"加入了 {r['added']} 篇虛構的模擬成效（示範用）")
        elif action == "forget-simulated":
            n = performance.forget_simulated(a)
            message = f"清除了 {n} 筆模擬數字；你輸入的數字都還在。"
            store.note(assignment_id, "performance", f"清除了 {n} 筆模擬成效")
        elif action == "settings":
            if req.adjust is None:
                raise HTTPException(400, "要說開或關")
            a = store.update(assignment_id, spec={"performance_adjust": bool(req.adjust)}) or a
            message = "之後會依成效小幅調整主題排序（只在你同意的範圍內）。" if req.adjust else "之後不會依成效調整排序，只顯示分析。"
            store.note(assignment_id, "performance", message)
        else:
            raise HTTPException(400, "不認得的動作")
    except pstore.RecordError as exc:
        raise HTTPException(400, str(exc))
    except ValueError as exc:
        raise HTTPException(400, f"時間格式不對：{exc}")
    a = store.get(assignment_id) or a
    if research_link.enabled(a):
        research_link.plan_calendar(a)            # what the new numbers do to the coming week
    return {"ok": True, "message": message, "overview": _overview()}


class EditorRequest(BaseModel):
    mode: str = ""


@router.post("/api/assignments/{assignment_id}/editor/{action}")
def editor_act(assignment_id: int, action: str, req: EditorRequest) -> dict[str, Any]:
    """M8-A: who reads the research - the rules (default), the simulated AI editor (a local
    stand-in, no cost) or a real model (only once real AI is switched on in the budget).
    rerun: read the material again now. Nothing here publishes, approves or spends."""
    from app.runtime import ai_budget
    from app.social import ai_editor, research_link

    a = _need(assignment_id)
    if action == "mode":
        if req.mode not in ai_editor.MODES:
            raise HTTPException(400, "不認得的方式")
        if req.mode == ai_editor.AI and not ai_budget.settings()["real_ai_enabled"]:
            raise HTTPException(400, "真的 AI 還沒開啟（預算是 0）。要先在「AI 預算」選定模型、設定上限並開啟，而且要你另外核准。")
        a = store.update(assignment_id, spec={"editor": req.mode}) or a
        store.note(assignment_id, "editor", f"研究判斷改成：{ai_editor.LABELS[req.mode]}")
    elif action == "rerun":
        ai_editor.understand(a, force=True)
    else:
        raise HTTPException(400, "不認得的動作")
    if research_link.enabled(a):
        research_link.plan_calendar(store.get(assignment_id) or a)
    return {"ok": True, "overview": _overview()}


@router.post("/api/assignments/drafts/{draft_id}/{action}")
def draft_act(draft_id: str, action: str, req: Optional[DraftRequest] = None) -> dict[str, Any]:
    if action == "approve":
        d = engine.approve_draft(draft_id, (req.text if req else None))
    elif action == "reject":
        d = engine.reject_draft(draft_id, (req.reason or "") if req else "")
    elif action == "redo":
        d = engine.redo_draft(draft_id, (req.reason or "") if req else "")
    else:
        raise HTTPException(400, "不認得的動作")
    if d is None:
        raise HTTPException(409, "這篇已經不是等待中的狀態")
    return {"ok": True, "draft": d, "overview": _overview()}


@router.post("/api/assignments/tick")
def tick(req: TickRequest) -> dict[str, Any]:
    """Run the scheduler's assignment round now, or as if it were `at` (a test control)."""
    at = None
    if req.at:
        try:
            at = datetime.fromisoformat(req.at)
        except ValueError:
            raise HTTPException(400, "時間格式看不懂")
        if at.tzinfo is None:
            at = at.replace(tzinfo=engine.tz())
    result = engine.tick(at)
    return {"ok": True, "result": result, "overview": _overview(at)}


@router.post("/api/assignments/platforms/{platform}/condition")
def platform_condition(platform: str, req: ConditionRequest) -> dict[str, Any]:
    from app.social import mock_platform

    try:
        mock_platform.set_condition(platform, req.condition)
    except ValueError:
        raise HTTPException(400, "不認得的狀況")
    return {"ok": True, "overview": _overview()}


@router.post("/api/assignments/platforms/{platform}/resume")
def platform_resume(platform: str) -> dict[str, Any]:
    from app.social import account_guard

    return {"ok": account_guard.resume(platform), "overview": _overview()}
