"""Which approved file fits a post (M5) - rules, with the reasons.

For one planned post on one platform:
  1. only files in folders this ACCOUNT was allowed to use (permissions: media_folder),
     never a file the owner banned (media_block);
  2. a file that cannot be used is listed with why: missing, unreadable, no permission,
     the wrong kind (a picture for a video platform), outside the platform's reference
     size / shape / length (marked as unverified values);
  3. copies (same content, or a picture that looks the same) count as one file, and as
     USED when any copy was used by this account;
  4. the rest are ranked: how well the file and folder names match the topic and pillar,
     never used by this account before, not used in its last three posts, fewer uses,
     the platform's preferred orientation;
  5. a file must actually match the topic (by its name) to be chosen. When none does:
     a platform that needs media holds the post and ASKS the owner for one; another
     platform posts text only. Nothing is ever generated or fetched.
A file this account has never had approved, from a folder in `ask_new` mode, makes the
post need the owner's approval even when automatic publishing is on (`first_use`).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.media_library import index

MIN_FIT = 0.12


def _bigrams(s: str) -> set[str]:
    t = re.sub(r"[\s\W_\d]+", "", (s or "").lower())
    return {t[i:i + 2] for i in range(len(t) - 1)}


def fit(name: str, subject: str) -> float:
    """How much of the file's name the subject covers (and vice versa), 0..1."""
    a, b = _bigrams(name), _bigrams(subject)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def choose(assignment: dict, chosen: dict, *, platform: str, kinds: tuple[str, ...], needed: bool) -> dict[str, Any]:
    from app.assignments import permissions
    from app.social import platforms

    aid = int(assignment["id"])
    folders = sorted(permissions.granted_scopes(aid, "media_folder"))
    banned = permissions.granted_scopes(aid, "media_block")
    base = {"needed": needed, "kinds": list(kinds), "files": [], "folders": folders, "candidates": [],
            "unsuitable": [], "first_use": False, "request": ""}
    names = "、".join({"image": "照片", "video": "影片"}[k] for k in kinds)
    if not folders:
        why = "還沒有授權任何素材資料夾"
        return {**base, "why": why + ("，這個平台一定要" + names if needed else "，這篇用純文字"),
                "request": f"請在「素材庫」加入一個資料夾，放{names}" if needed else ""}
    index.scan(folders)                                    # incremental: unchanged files are only stat'ed
    # Of identical copies the plainest name stands for the group (「冷氣設定.jpg」, not its 「(複本)」).
    rows = sorted(index.files(folders), key=lambda r: (len(r["name"]), r["name"]))
    used = index.uses(aid)
    recent = [m for d in _recent_posts(aid, 3) for m in d]
    subject = f"{chosen.get('topic') or ''} {chosen.get('angle') or ''} {((chosen.get('calendar') or {}).get('pillar') or '')}"
    spec = platforms.media_spec(platform)
    seen_hashes: set[str] = set()
    ranked = []
    for f in rows:
        label = f["name"]
        if f["path"] in banned:
            base["unsuitable"].append({"path": f["path"], "name": label, "why": "你說過不要用這個檔案"})
            continue
        if f["status"] != "ok":
            base["unsuitable"].append({"path": f["path"], "name": label, "why": index.STATUS_ZH.get(f["status"], f["status"])})
            continue
        problems = platforms.media_problems(platform, f)
        if f["kind"] not in kinds:
            problems = problems or [f"這篇要的是{names}"]
        if problems:
            base["unsuitable"].append({"path": f["path"], "name": label, "why": "；".join(problems)})
            continue
        if f["hash"] in seen_hashes:
            continue                                       # a copy of one already considered
        seen_hashes.add(f["hash"])
        twins = index.duplicate_of(f["path"], folders)
        times = max([used.get(p, {}).get("published", 0) for p in [f["path"], *twins]]
                    + [used.get("hash:" + f["hash"], {}).get("published", 0)])
        in_recent = any(p in recent for p in [f["path"], *twins])
        how = fit(f"{Path(f['folder']).name} {Path(label).stem}", subject)
        score = how * 50 + (20 if times == 0 else -10 * times) - (40 if in_recent else 0)
        reasons = [f"檔名或資料夾和主題相符程度 {how:.2f}" + ("（相關）" if how >= MIN_FIT else "（看不出相關）"),
                   "這個帳號還沒用過" if times == 0 else f"這個帳號用過 {times} 次"]
        if in_recent:
            reasons.append("最近三篇用過，盡量不重複")
        if twins:
            reasons.append(f"有 {len(twins)} 個副本，算同一張")
        if spec.get("prefer") and f.get("orientation") == spec["prefer"]:
            score += 10
            reasons.append(f"是{ {'portrait': '直式', 'landscape': '橫式'}[spec['prefer']] }，符合平台建議（未驗證）")
        ranked.append({"path": f["path"], "name": label, "score": round(score, 1), "fit": round(how, 2),
                       "reasons": reasons, "file": f})
    ranked.sort(key=lambda r: (-r["score"], r["name"]))
    base["candidates"] = [{k: v for k, v in r.items() if k != "file"} for r in ranked[:5]]
    good = [r for r in ranked if r["fit"] >= MIN_FIT]
    if not good:
        if needed:
            why = (f"核准的資料夾裡沒有和這個主題相關的{names}" if ranked else f"核准的資料夾裡沒有可以用的{names}")
            return {**base, "why": why + "；不會自己做圖或從網路抓",
                    "request": f"請你提供一張和「{chosen.get('topic') or ''}」相關的{names}（放進核准的資料夾，或在素材庫指定）"}
        return {**base, "why": "沒有和主題相關的素材，這篇用純文字"}
    best = good[0]
    # The OWNER approving a post with this file is what makes it known; a simulation's
    # approval or a post that went out by itself does not.
    first = (used.get(best["path"], {}).get("approved", 0) == 0
             and (permissions.active(aid, "media_folder", best["file"]["folder"]) or {}).get("mode", "ask_new") != "auto")
    why = f"選了「{best['name']}」：" + "；".join(best["reasons"])
    return {**base, "files": [best["path"]], "why": why, "first_use": first,
            "chosen": {"path": best["path"], "name": best["name"], "hash": best["file"]["hash"],
                       "size": best["file"]["size"], "mtime": best["file"]["mtime"], "kind": best["file"]["kind"],
                       "width": best["file"]["width"], "height": best["file"]["height"],
                       "duration": best["file"]["duration"], "thumb": best["file"]["thumb"]}}


def account_view(assignment: dict, *, scan: bool = False) -> dict[str, Any]:
    """What the page shows for one account's media library."""
    from app.assignments import permissions
    from app.social import platforms

    aid = int(assignment["id"])
    folders = sorted(permissions.granted_scopes(aid, "media_folder"))
    stats = index.scan(folders) if scan else None
    rows = index.files(folders)
    used = index.uses(aid)
    banned = permissions.granted_scopes(aid, "media_block")
    platform = str((assignment.get("spec") or {}).get("platform") or "")
    out_files = []
    for f in rows:
        problems = platforms.media_problems(platform, f) if f["status"] == "ok" else [f["status_zh"]]
        u = used.get(f["path"], {})
        out_files.append({k: f.get(k) for k in ("path", "name", "folder", "kind", "format", "size", "width", "height",
                                                "orientation", "duration", "status", "status_zh", "hash_kind")}
                         | {"thumb": bool(f.get("thumb")), "problems": problems, "banned": f["path"] in banned,
                            "published": u.get("published", 0), "approved": u.get("approved", 0),
                            "last_slot": u.get("last_slot", "")})
    modes = {g["scope"]: g for g in permissions.view(aid)["grants"] if g["kind"] == "media_folder"}
    return {"folders": [{"path": f, "exists": Path(f).is_dir(), "mode": (modes.get(f) or {}).get("mode", "ask_new"),
                         "source_zh": (modes.get(f) or {}).get("source_zh", ""), "files": sum(1 for r in rows if r["folder"] == f)}
                        for f in folders],
            "files": out_files, "duplicates": index.duplicates(folders), "history": index.history(aid, limit=40),
            "spec": platforms.media_spec(platform), "platform_name": platforms.profile(platform)["name"],
            "scan": stats}


def _recent_posts(assignment_id: int, n: int) -> list[list[str]]:
    from app.assignments import store

    done = sorted((d for d in store.drafts(assignment_id) if d.get("status") in ("published", "ready", "needs_approval")),
                  key=lambda d: str(d.get("slot") or ""))[-n:]
    return [d.get("media") or [] for d in done]
