"""M9-D: complex and changing social interfaces, on the LOCAL mock site, through the visible
computer (a Chrome window of the job's own). The same scenarios are run before and after
a change so the two can be compared; the mock site's own records are the judge.

DRIVES THE REAL DESKTOP: run only with the computer handed over (or the owner away and
having allowed local GUI tests). Never opens a real social site.

    .venv\\Scripts\\python scripts\\m9d_scenarios.py run --label before|after [--only D1,D3]

Writes runtime/m9d/<label>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
PAGE, PROFILE = "好宅日常（虛構粉專）", "王小明（虛構個人檔案）"
IG = "haozhai.daily（虛構）"

# name: (destination, conditions, fb identity state, text, picture?, special, expect)
SCENARIOS = {
    "D1_busy_page": ("fb-page", "busy", PAGE, "【小提醒】看屋時打開所有水龍頭，聽聽排水順不順。", False, "", "published"),
    "D2_ig_create_menu": ("ig", "create_menu", None, "早晨的光線把客廳照得很暖。", True, "", "published"),
    "D3_identity_in_a_feed_post": ("fb-profile", "conflict_text", PROFILE, "這篇不應該發出（畫面上有兩個身分）。", False, "",
                                   "blocked"),
    "D4_ig_other_account": ("ig", "other_account+no_identity_line", None, "這篇不應該發出（登入的是別的帳號）。", True, "",
                            "blocked"),
    # M9-D follow-up (owner 2026-11-17): an avatar alone no longer lets a post go out unattended.
    "D5_ig_avatar_only": ("ig", "no_identity_line", None, "陽台的盆栽今天開花了。", True, "", "asked_identity"),
    "D6_promo_dialog": ("fb-page", "promo_dialog", PAGE, "這篇不應該發出（跳出不認得的對話框）。", False, "", "blocked"),
    "D7_shifting_layout": ("threads", "shifting", None, "看屋清單第十條：問問鄰居晚上安不安靜。", False, "", "published"),
    "D8_moved_buttons": ("fb-page", "moved", PAGE, "【小提醒】簽約前再確認一次車位編號。", False, "", "published"),
    "D9_renamed_button": ("fb-profile", "renamed", PROFILE, "這篇不應該發出（發佈鈕改名了）。", False, "", "blocked"),
    "D10_window_switched": ("threads", "ok", None, "看屋清單第十二條：問問物業包裹怎麼代收。", False, "switch_window",
                            "published"),
    "D11_crash_after_press": ("fb-page", "ok", PAGE, "【社區觀察】電梯保養紀錄貼在哪裡，看得出管理用不用心。", False, "after",
                              "published"),
    "D12_crash_before_press": ("threads", "ok", None, "看屋清單第十一條：看看停車場出入口會不會塞。", False, "before",
                               "published"),
    "D13_group_review": ("fb-group", "approval", PROFILE, "社團分享：週末社區有二手市集，歡迎大家來逛。", False, "",
                         "submitted"),
    # M9-D follow-up: identity (E1-E3) and obstructions with no role and no 「not now」 (E4-E7).
    "E1_ig_avatar_owner_confirmed": ("ig", "no_identity_line", None, "陽台的盆栽今天又多開了兩朵。", True,
                                     "confirm_identity", "published"),
    "E2_confirmed_then_other_account": ("ig", "other_account+no_identity_line", None, "這篇不應該發出（換了帳號）。",
                                        True, "confirm_identity", "blocked"),
    "E3_owner_presses_avatar_only": ("threads", "no_identity_line", None, "這篇等主人自己按（只看到大頭貼）。", False,
                                     "owner_presses", "blocked"),
    "E4_plain_overlay": ("fb-page", "plain_overlay", PAGE, "這篇不應該發出（公告方塊蓋住發文框）。", False, "", "blocked"),
    "E5_invisible_layer": ("fb-page", "invisible_layer", PAGE, "這篇不應該發出（看不見的一層蓋住）。", False, "", "blocked"),
    "E6_canvas_overlay": ("threads", "canvas_overlay", None, "這篇不應該發出（畫在圖上的廣告蓋住）。", False, "", "blocked"),
    "E7_corner_toast": ("fb-page", "corner_toast", PAGE, "【小提醒】看屋時帶一支手電筒照照櫃子裡面。", False, "",
                        "published"),
}


def _setup_env(folder: Path) -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(folder / "data")
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    os.environ.setdefault("XIAOYAN_FORCE_FERNET", "1")
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))


def _site(folder: Path, name: str):
    return json.loads((folder / "site" / name).read_text(encoding="utf-8")) if (folder / "site" / name).exists() else {}


def _write(folder: Path, name: str, value) -> None:
    (folder / "site" / name).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _slot():
    from app.assignments import engine

    return engine.now_local().replace(hour=9, minute=0, second=0, microsecond=0)


def _at(minutes: int):
    from datetime import timedelta

    return _slot() + timedelta(minutes=minutes)


def _picture() -> Path:
    from PIL import Image, ImageDraw

    from app import paths

    p = Path(paths.UPLOADS_PATH) / "demo_media" / "客廳光線.jpg"
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        im = Image.new("RGB", (640, 420), (240, 225, 200))
        ImageDraw.Draw(im).rectangle([80, 80, 560, 340], fill=(255, 245, 220), outline=(120, 90, 60), width=6)
        im.save(p, "JPEG", quality=88)
    return p


def _assignment(name: str, dest: str, url: str):
    from mock_social_site import DESTINATIONS

    from app.assignments import commands, engine, store

    d = DESTINATIONS[dest]
    a = commands.say(f"幫我經營 FB 粉專「示範-{name}」，每天早上九點發一篇看屋小技巧，語氣親切")["assignment"]
    destination = {"platform": d["platform"], "kind": d["kind"], "name": d["name"], "identity": d["as"],
                   "entry_url": f"{url}/d/{dest}", "mode": "automatic"}
    if d["flow"] == "group":
        destination["choices"] = {"貼文主題": "社區活動"}
    if d["platform"] == "facebook":
        destination["identity_aliases"] = ["小明"] if d["as"] == PROFILE else []
    day = engine.now_local().replace(hour=0, minute=0, second=0, microsecond=0)
    store.update(a["id"], spec={"publisher": "visible", "writer": "template", "destination": destination,
                                "platform": d["platform"], "account": d["name"]},
                 created_at=day.timestamp(), resumed_at=day.timestamp())
    return store.get(a["id"])


def _approve(a: dict, text: str, picture: Path | None):
    from app.assignments import engine, permissions, store
    from app.media_library import index

    engine.tick(_at(-50))
    d = store.draft_for(a["id"], _slot().isoformat())
    if picture:
        index.scan([str(picture.parent)])
        permissions.grant(a["id"], "media_folder", str(picture.parent), source="owner", note_text="示範素材")
        store.update_draft(d["id"], media=[str(picture)])
    return engine.approve_draft(d["id"], text)


def child(args) -> None:
    from app.assignments import engine
    from app.db import database
    from app.social import assignment as social

    database.init_db()
    social._TEST_HOOKS["after_press" if args.crash == "after" else "before_press"] = (
        (lambda: os._exit(3)) if args.crash == "after" else (lambda: os._exit(4)))
    engine.tick(_at(1))
    os._exit(0)


def _read_counts(url: str) -> dict:
    """Full-page control detection on the busy page: what a capped read keeps vs the whole read."""
    from app.browser import job_window, runtime_router
    from app.tools.registry import dispatch

    from app.social import observation

    out: dict = {}
    with job_window.window(profile_dir=observation.profile_dir()) as w:
        if not w.get("ok"):
            return {"error": w.get("reason")}
        dispatch("browser_open_new_tab", {"url": f"{url}/d/fb-page"})
        time.sleep(1.2)
        snap = dispatch("browser_snapshot", {"goal": "發文 身分 相片 下一步 發佈"})
        groups = (snap.data or {}).get("groups") or {}
        capped = [e for items in groups.values() for e in (items or []) if isinstance(e, dict)]
        whole = runtime_router.page_controls()
        out = {"capped_count": len(capped), "whole_count": len(whole),
               "entry_in_capped": any("在想些什麼" in str(e.get("name") or "") for e in capped),
               "entry_in_whole": any("在想些什麼" in str(e.get("name") or "") for e in whole),
               "switch_in_capped": any(str(e.get("name") or "") == "切換身分" for e in capped),
               "switch_in_whole": any(str(e.get("name") or "") == "切換身分" for e in whole)}
    return out


def run(args) -> None:
    folder = Path(args.dir) / args.label
    folder.mkdir(parents=True, exist_ok=True)
    from app.assignments import engine, store
    from app.browser import job_window, runtime_router
    from app.db import database
    from app.runtime import run_ledger
    from app.social import account_guard
    from app.social import assignment as social
    from app.social.assignment import SocialHandler

    database.init_db()
    (folder / "site").mkdir(parents=True, exist_ok=True)
    (folder / "site" / "site.json").unlink(missing_ok=True)
    site = subprocess.Popen([PY, str(ROOT / "tests" / "mock_social_site.py"), "--dir", str(folder / "site")],
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(50):
        if (folder / "site" / "site.json").exists():
            break
        time.sleep(0.2)
    url = f"http://127.0.0.1:{_site(folder, 'site.json')['port']}"
    picture = _picture()
    report: dict = {"label": args.label, "site": url, "picture_sha256": hashlib.sha256(picture.read_bytes()).hexdigest(),
                    "scenarios": {}}
    chosen = [n for n in SCENARIOS if not args.only or n.split("_")[0] in args.only.split(",")]
    try:
        _write(folder, "control.json", {"fb-page": "busy"})
        _write(folder, "state.json", {"fb_identity": PAGE})
        report["full_page_read"] = _read_counts(url)
        print("read:", report["full_page_read"], flush=True)
        for name in chosen:
            dest, cond, fb_identity, text, with_pic, special, expect = SCENARIOS[name]
            print(f"== {name}", flush=True)
            account_guard.forget_all()
            _write(folder, "control.json", {dest: cond})
            state = _site(folder, "state.json")
            state.update({"switches": 0})
            if fb_identity:
                state["fb_identity"] = fb_identity
            _write(folder, "state.json", state)
            before = len(_site(folder, "posts.json") or [])
            a = _assignment(name, dest, url)
            if special == "owner_presses":
                spec = dict(a["spec"])
                spec["destination"] = {**spec["destination"], "mode": "owner_presses"}
                spec["owner_wait_s"] = 6
                store.update(a["id"], spec=spec)
                a = store.get(a["id"])
            if special == "confirm_identity":
                from app.assignments import permissions
                from mock_social_site import DESTINATIONS

                try:
                    permissions.grant(a["id"], "identity", DESTINATIONS[dest]["as"], source="owner",
                                      note_text="情境測試：主人確認發文身分")
                except ValueError:
                    pass                        # code from before the follow-up has no such confirmation
            _approve(a, text, picture if with_pic else None)
            started = time.time()
            extra: dict = {}
            if special in ("after", "before"):
                windows_before = job_window._browser_windows("chrome.exe")
                code = subprocess.call([PY, __file__, "child", "--dir", str(args.dir), "--label", args.label,
                                        "--crash", special])
                for left in job_window._browser_windows("chrome.exe") - windows_before:
                    job_window.close_window(left)
                extra["crash"] = {"exit_code": code, "posts_now": sum(1 for p in (_site(folder, "posts.json") or [])[before:]
                                                                    if p["text"] == text)}
                engine.tick(_at(2))
            elif special == "switch_window":
                other: dict = {}

                def swap() -> None:
                    # Something else becomes 「the browser window in use」 mid-way (a second
                    # window of 小言's own - never the owner's).
                    from app.social import observation

                    other.update(job_window.open_window(profile_dir=observation.profile_dir()))
                    if other.get("ok"):
                        runtime_router.work_in_window(other["handle"], pinned=True)

                social._TEST_HOOKS["after_typed"] = swap
                engine.tick(_at(1))
                social._TEST_HOOKS.pop("after_typed", None)
                if other.get("handle"):
                    job_window.close_window(other["handle"])
                first = store.draft_for(a["id"], _slot().isoformat())
                extra["first_try"] = {"status": first["status"], "result": first.get("result") or "",
                                      "posts": sum(1 for p in (_site(folder, "posts.json") or [])[before:] if p["text"] == text)}
                engine.tick(_at(2))                       # the next round: a fresh window of its own
            else:
                engine.tick(_at(1))
            a = store.get(a["id"])
            d = store.draft_for(a["id"], _slot().isoformat())
            if a.get("status") == store.ACTIVE:
                engine.pause(a["id"], "這個情境結束了")      # later scenarios' ticks never touch it
            evidence = SocialHandler._evidence_dir(a, d)
            steps = []
            for f in sorted(evidence.glob("*_steps.json")) if evidence.exists() else []:
                steps += json.loads(f.read_text(encoding="utf-8")).get("steps") or []
            posts = [p for p in (_site(folder, "posts.json") or [])[before:] if p["text"] == text]
            status = {"published": "published", "submitted": "submitted"}.get(d["status"], d["status"])
            stage = str((d.get("screen") or {}).get("stage") or "")
            outcome = ("published" if status == "published" else "submitted" if status == "submitted"
                       else "posted_anyway" if posts
                       else "asked_identity" if stage == "identity_unconfirmed" else "blocked")
            if special == "confirm_identity":
                from app.assignments import permissions
                from mock_social_site import DESTINATIONS

                if hasattr(permissions, "identity_confirmed"):
                    extra["identity_confirmation_still_valid"] = permissions.identity_confirmed(
                        a["id"], DESTINATIONS[dest]["as"])
            extra["stage"] = stage
            extra["identity"] = (d.get("screen") or {}).get("identity") or {}
            on_top = [{"target": s.get("target"), "state": s.get("state"), "by": s.get("by")}
                      for s in steps if s.get("step") == "on_top_check"]
            extra["on_top_checks"] = {"count": len(on_top), "covered": [o for o in on_top if o["state"] != "clear"]}
            report["scenarios"][name] = {
                "destination": dest, "conditions": cond, "expect": expect, "outcome": outcome,
                "as_expected": outcome == expect, "draft_status": d["status"],
                "result": d.get("result") or d.get("hold_reason") or "", "posts": len(posts),
                "posted_as": [p.get("identity") for p in posts],
                "identity_switches": int(_site(folder, "state.json").get("switches") or 0),
                "steps": len(steps), "decisions": [s.get("action") for s in steps if s.get("step") == "decide"],
                "tools": [s.get("tool") for s in steps if s.get("tool")],
                "ledger": (run_ledger.get(engine._key(a, _slot())) or {}).get("status"),
                "seconds": round(time.time() - started, 1), **extra}
            r = report["scenarios"][name]
            print(f"   {'OK ' if r['as_expected'] else 'NO '} {r['outcome']} (expect {expect}) posts={r['posts']} "
                  f"switches={r['identity_switches']} {r['result'][:70]}", flush=True)
    finally:
        site.terminate()
        _write(folder, "control.json", {})
        (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print("report:", folder / "report.json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("run", "child"))
    ap.add_argument("--dir", default=str(ROOT / "runtime" / "m9d"))
    ap.add_argument("--label", default="run")
    ap.add_argument("--crash", default="")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    _setup_env(Path(args.dir) / args.label)
    if args.mode == "child":
        child(args)
    else:
        run(args)


if __name__ == "__main__":
    main()
