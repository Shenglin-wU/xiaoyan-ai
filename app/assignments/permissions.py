"""What the owner allowed one standing assignment to do - kept, logged, never assumed (M6).

One file per assignment (DATA_ROOT/assignments/permissions/<id>.json), so a permission
survives restarts and belongs to one account only. Four kinds of grant:

  category      write this kind of topic for this pillar (「居家節能|時事」)
  auto_publish  publish without the owner approving each post - for the whole account
                (scope "") or for one category
  media_folder  use the pictures and videos in this folder; mode `ask_new` (default): a
                file used for the first time needs that post approved, `auto`: any file
  draft         one post approved by the owner (recorded when they approve it)
  media_block   a file the owner said not to use (a ban, kept like a grant)

Every grant and every change says WHO made it (`owner`, `simulation`, `automatic` for a
withdrawal 小言 made itself, `migrated` for a setting carried over) and WHEN, in the
log. A simulation's grant drives the simulation on the mock platform and is shown as
such; it never counts as the owner's consent: `allows(..., real_platform=True)` (any
real platform, when there is one) accepts the owner's grants only. 小言 may SUGGEST a
wider permission (`suggest`), never grant one; it may withdraw one by itself (a post the
owner edited or rejected after it went out automatically).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.files import atomic

KINDS = ("category", "auto_publish", "media_folder", "draft", "media_block", "identity")
KIND_ZH = {"category": "主題類別", "auto_publish": "自動發布", "media_folder": "素材資料夾", "draft": "單篇貼文",
           "media_block": "不要用的素材", "identity": "發文身分確認"}
# 「identity」: the owner looked and confirmed the account this destination is signed in
# as (scope = that account's name). It lets an avatar alone stand for the account when
# nobody presses publish - for a while only, and it is withdrawn the moment the screen
# names another account (M9-D follow-up, owner 2026-11-17).
IDENTITY_CONFIRM_DAYS = 7
SOURCE_ZH = {"owner": "你", "simulation": "模擬測試（不算你的同意）", "automatic": "小言自動收回",
             "migrated": "從舊設定轉入", "system": "系統"}
LOG_KEEP = 2000
_LOCK = threading.RLock()


def _path(assignment_id: int) -> Path:
    return Path(paths.DATA_ROOT) / "assignments" / "permissions" / f"{int(assignment_id)}.json"


def _read(assignment_id: int) -> dict[str, Any]:
    try:
        data = json.loads(_path(assignment_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"grants": [], "log": [], "suggestions": [], "migrated": False, **data}


def _load(assignment_id: int) -> dict[str, Any]:
    """The account's permissions, with the earlier phases' settings carried over first."""
    data = _read(assignment_id)
    if not data["migrated"]:
        from app.assignments import store

        a = store.get(int(assignment_id))
        if a:
            migrate(a)
            data = _read(assignment_id)
    return data


def _save(assignment_id: int, data: dict[str, Any]) -> None:
    data["log"] = data["log"][-LOG_KEEP:]
    atomic.write_text(_path(assignment_id), json.dumps(data, ensure_ascii=False, indent=1))


def _log(data: dict, action: str, kind: str, scope: str, source: str, detail: str = "", **extra: Any) -> dict:
    entry = {"at": time.time(), "action": action, "kind": kind, "scope": scope, "source": source,
             "detail": (detail or "")[:300], **extra}
    data["log"].append(entry)
    return entry


def note(assignment_id: int, action: str, kind: str = "", scope: str = "", *, source: str = "system",
         detail: str = "", **extra: Any) -> None:
    """Write something that happened to the account's permissions log (an approval of one
    post, a rejection, a pause, a security warning, a post blocked before it went out)."""
    with _LOCK:
        data = _load(assignment_id)
        _log(data, action, kind, scope, source, detail, **extra)
        _save(assignment_id, data)


def grant(assignment_id: int, kind: str, scope: str = "", *, source: str = "owner", note_text: str = "",
          mode: str = "") -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unknown permission kind {kind}")
    if source not in SOURCE_ZH:
        raise ValueError(f"unknown source {source}")
    if kind in ("media_folder", "media_block"):
        scope = _resolved(scope)
    with _LOCK:
        data = _load(assignment_id)
        for g in data["grants"]:
            if g["kind"] == kind and g["scope"] == scope and g.get("active"):
                if g["source"] == source and (not mode or g.get("mode") == mode):
                    return g                      # already granted the same way
                g["active"] = False               # replaced (another source or mode)
                g["revoked_at"], g["revoked_by"] = time.time(), source
        g = {"kind": kind, "scope": scope, "source": source, "at": time.time(), "note": note_text[:200],
             "active": True, "mode": mode or ("ask_new" if kind == "media_folder" else "")}
        data["grants"].append(g)
        data["suggestions"] = [s for s in data["suggestions"] if not (s["kind"] == kind and s["scope"] == scope)]
        _log(data, "grant", kind, scope, source, note_text, mode=g["mode"])
        _save(assignment_id, data)
        return g


def _resolved(path: str) -> str:
    try:
        return str(Path(path).resolve())
    except OSError:
        return str(path)


def revoke(assignment_id: int, kind: str, scope: str = "", *, by: str = "owner", reason: str = "") -> bool:
    if kind in ("media_folder", "media_block"):
        scope = _resolved(scope)
    with _LOCK:
        data = _load(assignment_id)
        hit = False
        for g in data["grants"]:
            if g["kind"] == kind and g["scope"] == scope and g.get("active"):
                g["active"], g["revoked_at"], g["revoked_by"], g["revoke_reason"] = False, time.time(), by, reason[:200]
                hit = True
        if hit:
            _log(data, "revoke", kind, scope, by, reason)
            _save(assignment_id, data)
        return hit


def active(assignment_id: int, kind: str, scope: str = "") -> Optional[dict[str, Any]]:
    if kind in ("media_folder", "media_block"):
        scope = _resolved(scope)
    data = _load(assignment_id)
    for g in reversed(data["grants"]):
        if g["kind"] == kind and g["scope"] == scope and g.get("active"):
            return g
    return None


def allows(assignment_id: int, kind: str, scope: str = "", *, real_platform: bool = False) -> bool:
    """Is it allowed? A simulation's grant only on the mock platform, never on a real one."""
    g = active(assignment_id, kind, scope)
    if not g:
        return False
    if real_platform:                       # a real account: only what the owner granted here
        return g["source"] == "owner"
    return g["source"] in ("owner", "migrated", "simulation")


def _sync_settings_folders(assignment_id: int) -> None:
    """A folder named in the assignment's settings (the Phase 1-2 way, or `edit`) that has
    no permission record at all yet is carried over as a `migrated` grant - once. A folder
    the owner revoked keeps its record, so it is never added back this way."""
    from app.assignments import store

    a = store.get(int(assignment_id))
    folders = [_resolved(str(f)) for f in ((a or {}).get("spec") or {}).get("media_folders") or []]
    if not folders:
        return
    with _LOCK:
        data = _read(assignment_id)
        known = {g["scope"] for g in data["grants"] if g["kind"] == "media_folder"}
        new = [f for f in folders if f not in known]
        for f in new:
            data["grants"].append({"kind": "media_folder", "scope": f, "source": "migrated", "at": time.time(),
                                   "active": True, "mode": "auto", "note": "長期任務設定裡的素材資料夾"})
            _log(data, "grant", "media_folder", f, "migrated", "長期任務設定裡的素材資料夾", mode="auto")
        if new:
            _save(assignment_id, data)


def granted_scopes(assignment_id: int, kind: str, *, real_platform: bool = False) -> set[str]:
    if kind == "media_folder":
        _load(assignment_id)
        _sync_settings_folders(assignment_id)
    data = _load(assignment_id)
    return {g["scope"] for g in data["grants"] if g["kind"] == kind and g.get("active")
            and (g["source"] == "owner" or (not real_platform and g["source"] in ("migrated", "simulation")))}


def owner_grants(assignment_id: int) -> list[dict[str, Any]]:
    return [g for g in _load(assignment_id)["grants"] if g.get("active") and g["source"] == "owner"]


def identity_confirmed(assignment_id: int, identity: str, *, real_platform: bool = False,
                       now: Optional[float] = None) -> bool:
    """Did the owner confirm, within IDENTITY_CONFIRM_DAYS, that this destination is signed
    in as `identity`? A simulation's confirmation counts on the mock platform only."""
    g = active(assignment_id, "identity", str(identity or "").strip())
    if not g or not allows(assignment_id, "identity", str(identity or "").strip(), real_platform=real_platform):
        return False
    return (now if now is not None else time.time()) - float(g.get("at") or 0) <= IDENTITY_CONFIRM_DAYS * 86400


def auto_publish_allowed(assignment_id: int, category: str = "", *, real_platform: bool = False) -> bool:
    return allows(assignment_id, "auto_publish", "", real_platform=real_platform) or (
        bool(category) and allows(assignment_id, "auto_publish", category, real_platform=real_platform))


# ── suggestions (never grants) ───────────────────────────────────────────────────
PROMOTE_AFTER_POSTS = 5
PROMOTE_AFTER_DAYS = 14


def consider_promotion(assignment_id: int, category: str, drafts: list[dict]) -> Optional[dict]:
    """After PROMOTE_AFTER_POSTS posts of one category in a row that the OWNER approved
    without changing a word, over at least PROMOTE_AFTER_DAYS days, suggest letting that
    category publish by itself. A suggestion only: nothing is granted."""
    if not category or auto_publish_allowed(assignment_id, category):
        return None
    sent = sorted((d for d in drafts if d.get("status") == "published"
                   and ((d.get("plan") or {}).get("calendar") or {}).get("category") == category),
                  key=lambda d: str(d.get("slot") or ""))[-PROMOTE_AFTER_POSTS:]
    if len(sent) < PROMOTE_AFTER_POSTS:
        return None
    if not all(d.get("approved_by_owner") and not d.get("edited_by_owner") for d in sent):
        return None
    from datetime import datetime

    try:
        span = (datetime.fromisoformat(sent[-1]["slot"]) - datetime.fromisoformat(sent[0]["slot"])).days
    except (TypeError, ValueError):
        return None
    if span < PROMOTE_AFTER_DAYS:
        return None
    with _LOCK:
        data = _load(assignment_id)
        if any(s["kind"] == "auto_publish" and s["scope"] == category for s in data["suggestions"]):
            return None
        s = {"kind": "auto_publish", "scope": category, "at": time.time(),
             "why": f"「{category.replace('|', '的')}」最近 {len(sent)} 篇（跨 {span} 天）你都沒有修改就核准了"}
        data["suggestions"].append(s)
        _log(data, "suggest", "auto_publish", category, "system", s["why"])
        _save(assignment_id, data)
        return s


def dismiss_suggestion(assignment_id: int, kind: str, scope: str) -> None:
    with _LOCK:
        data = _load(assignment_id)
        data["suggestions"] = [s for s in data["suggestions"] if not (s["kind"] == kind and s["scope"] == scope)]
        _log(data, "dismiss_suggestion", kind, scope, "owner")
        _save(assignment_id, data)


# ── the old settings, carried over once ─────────────────────────────────────────
def migrate(assignment: dict) -> None:
    """Earlier phases kept these elsewhere: the assignment's auto-publish approval, the
    categories in the editorial memory, the media folders in the spec. Carried over once,
    with their source kept (a simulated approval stays a simulated one)."""
    aid = int(assignment["id"])
    with _LOCK:
        data = _read(aid)
        if data["migrated"]:
            return
        approval = assignment.get("approval") or {}
        if approval.get("auto_publish"):
            src = "simulation" if approval.get("simulated") else "migrated"
            data["grants"].append({"kind": "auto_publish", "scope": "", "source": src,
                                   "at": approval.get("approved_at") or time.time(), "active": True, "mode": "",
                                   "note": "第 1～2 階段的自動發布核准"})
        try:
            from app.social import editorial_memory

            mem = editorial_memory.load(aid)
        except Exception:  # noqa: BLE001
            mem = {}
        for key, src in (("approved_categories", "migrated"), ("simulated_categories", "simulation")):
            for c in mem.get(key) or []:
                data["grants"].append({"kind": "category", "scope": c, "source": src, "at": time.time(),
                                       "active": True, "mode": "", "note": "第 3 階段 M3 的類別同意"})
        for folder in (assignment.get("spec") or {}).get("media_folders") or []:
            data["grants"].append({"kind": "media_folder", "scope": _resolved(str(folder)), "source": "migrated", "at": time.time(),
                                   "active": True, "mode": "auto", "note": "任務設定裡原本的素材資料夾"})
        if data["grants"]:
            _log(data, "migrate", "", "", "migrated", f"轉入 {len(data['grants'])} 項原本的設定")
        data["migrated"] = True
        _save(aid, data)


def view(assignment_id: int) -> dict[str, Any]:
    data = _load(assignment_id)

    def show(g: dict) -> dict:
        return {**g, "kind_zh": KIND_ZH.get(g["kind"], g["kind"]), "source_zh": SOURCE_ZH.get(g["source"], g["source"]),
                "counts_as_owner": g["source"] == "owner"}

    return {"grants": [show(g) for g in data["grants"] if g.get("active")],
            "revoked": [show(g) for g in data["grants"] if not g.get("active")][-20:][::-1],
            "suggestions": data["suggestions"],
            "log": [{**e, "source_zh": SOURCE_ZH.get(e["source"], e["source"]),
                     "kind_zh": KIND_ZH.get(e.get("kind") or "", e.get("kind") or "")} for e in data["log"][-60:]][::-1]}


def forget_all() -> None:
    folder = Path(paths.DATA_ROOT) / "assignments" / "permissions"
    for p in folder.glob("*.json") if folder.exists() else []:
        try:
            p.unlink()
        except OSError:
            pass
