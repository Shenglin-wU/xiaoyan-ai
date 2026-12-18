"""M9-B: one long-running assignment manages five social destinations, and publishes to
each through the VISIBLE computer, on a local mock social website (nothing leaves this
computer, no AI request, no real account, no login).

DRIVES THE REAL DESKTOP (mouse, keyboard, a Chrome window of its own, Windows' file
dialog): run only with the computer handed over.

    .venv\\Scripts\\python scripts\\visible_publish_demo.py run [--view-port 8821]

Writes everything under runtime/visible_publish_demo_b/ (its own data root, mock site,
screenshots, steps) and a summary to runtime/visible_publish_demo_b/report.json. With
--view-port a view-only 小言 server shows /social-manage while it runs (it never carries
anything out itself: XIAOYAN_ASSIGNMENT_VIEW_ONLY).

Part A - one instruction, five destinations (Facebook page, personal profile, group,
Instagram, Threads), each with its own identity, mode and approval:
  * the page post switches the account to the page's identity first;
  * the profile is OWNER-PRESSES: 小言 fills everything, a stand-in for the owner presses
    publish (labelled as such), 小言 verifies;
  * the group asks for its rules to be agreed (the owner's), then after the owner agrees
    the post needs a topic and waits for the group's admin (submitted, not published);
  * Instagram goes picture → crop → edit → caption → share; Threads is text.
Part B - interruptions and safety, one destination each: killed right after / before the
press, the job's window closed in the middle, a post taken while the page said it failed,
a platform that never answers, a page that always fails, a sign-in wall, a CAPTCHA, an
account warning, an identity the account cannot switch to.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "runtime" / "visible_publish_demo_b"
PY = sys.executable

SAY = ("幫我經營 FB 粉專「好宅日常（虛構粉專）」、FB 個人檔案「王小明（虛構個人檔案）」、"
       "FB 社團「社區生活交流團（虛構社團）」、IG「haozhai.daily（虛構）」和脆「haozhai.daily（虛構）」，"
       "每天早上九點發社區生活和看屋知識，語氣親切")

# Part A: destination key on the mock site, mode, its own text, picture?, condition.
PART_A = {
    "fb-page": ("automatic", "【看屋小提醒】白天、晚上各去一次，採光和噪音差很多。你看屋時最在意哪一點？", True, "ok"),
    "fb-profile": ("owner_presses", "週末陪家人逛了社區新開的小農市集，早上八點就很熱鬧，推薦給附近的鄰居。", False, "ok"),
    "fb-group": ("automatic", "社團分享：看屋時帶一顆彈珠放在地上，看看地板平不平，是很多人的小撇步。", False, "rules+approval"),
    "ig": ("automatic", "同一間房子，早上和傍晚的光線完全不一樣。你喜歡哪一個時段？", True, "ok"),
    "threads": ("automatic", "看屋清單第三條：打開水龍頭等三十秒，看看水壓和熱水來得快不快。", False, "ok"),
}

# Part B: name -> (destination key, condition, text, crash/hook)
PART_B = {
    "crash_after_press": ("fb-page", "ok", "【社區觀察】垃圾集中處乾不乾淨，常常比公設多寡更看得出管理好不好。", "after"),
    "crash_before_press": ("threads", "ok", "看屋清單第五條：看看信箱和包裹區，晚上回家領不領得到。", "before"),
    "window_closed_mid_flow": ("threads", "ok", "看屋清單第六條：樓梯間的燈晚上亮不亮，安全感差很多。", "close_window"),
    "error_but_posted": ("fb-page", "error_but_posted", "【小提醒】簽約前把屋況現況說明書逐條念一次，比較不會漏。", ""),
    "never_answers": ("threads", "silent", "看屋清單第八條：問問附近的早餐店，最懂這一區的生活。", ""),
    "page_always_fails": ("threads", "fail", "看屋清單第九條：雨天再去看一次，最容易看出漏水。", ""),
    "sign_in_wall": ("fb-profile", "login", "這篇不應該被發出去（登入牆）。", ""),
    "captcha": ("threads", "captcha", "這篇不應該被發出去（機器人驗證）。", ""),
    "account_warning": ("ig", "restricted", "這篇不應該被發出去（帳號警告）。", ""),
    "identity_not_offered": ("fb-page", "no_page_identity", "這篇不應該被發出去（換不到粉專身分）。", ""),
}


def _setup_env(folder: Path) -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(folder / "data")
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    os.environ.setdefault("XIAOYAN_FORCE_FERNET", "1")
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))


def _site_url(folder: Path) -> str:
    for _ in range(50):
        try:
            return f"http://127.0.0.1:{json.loads((folder / 'site' / 'site.json').read_text())['port']}"
        except (OSError, ValueError, KeyError):
            time.sleep(0.2)
    raise SystemExit("mock site did not start")


def _control(folder: Path, **conditions: str) -> None:
    (folder / "site" / "control.json").write_text(json.dumps(conditions), encoding="utf-8")


def _site_state(folder: Path, **changes) -> dict:
    path = folder / "site" / "state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if changes:
        state.update(changes)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    return state


def _posts(folder: Path) -> list[dict]:
    try:
        return json.loads((folder / "site" / "posts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _picture(name: str, colour: tuple) -> Path:
    """A real JPEG in a folder the assignment is allowed to use (小言's uploads folder)."""
    from PIL import Image, ImageDraw

    from app import paths

    media = Path(paths.UPLOADS_PATH) / "demo_media"
    media.mkdir(parents=True, exist_ok=True)
    p = media / name
    if not p.exists():
        im = Image.new("RGB", (640, 420), colour)
        d = ImageDraw.Draw(im)
        d.rectangle([60, 60, 300, 330], fill=(255, 250, 225), outline=(150, 110, 60), width=6)
        d.rectangle([340, 60, 580, 330], fill=(120, 130, 160), outline=(150, 110, 60), width=6)
        im.save(p, "JPEG", quality=88)
    return p


def _slot(minute: int = 0):
    from app.assignments import engine

    return engine.now_local().replace(hour=9, minute=minute, second=0, microsecond=0)


def _at(minutes_after_nine: int):
    from datetime import timedelta

    return _slot() + timedelta(minutes=minutes_after_nine)


def _configure(a: dict, dest_key: str, url: str, mode: str) -> dict:
    """What the owner sets on the page for one destination: where it is on screen, the mode."""
    from mock_social_site import DESTINATIONS, PROFILE

    from app.assignments import engine, store

    d = DESTINATIONS[dest_key]
    destination = {**((a.get("spec") or {}).get("destination") or {}), "platform": d["platform"], "kind": d["kind"],
                   "name": d["name"], "identity": d["as"], "entry_url": f"{url}/d/{dest_key}", "mode": mode}
    if d["flow"] == "group":
        destination.update(choices={"貼文主題": "社區活動"}, identity=PROFILE)
    day = engine.now_local().replace(hour=0, minute=0, second=0, microsecond=0)
    store.update(a["id"], spec={"publisher": "visible", "writer": "template", "destination": destination,
                                "platform": d["platform"], "account": d["name"], "owner_wait_s": 90},
                 created_at=day.timestamp(), resumed_at=day.timestamp())
    return store.get(a["id"])


def _approve(a: dict, text: str, picture: Path | None) -> dict:
    from app.assignments import engine, permissions, store
    from app.media_library import index

    d = store.draft_for(a["id"], _slot().isoformat())
    if picture:
        index.scan([str(picture.parent)])
        permissions.grant(a["id"], "media_folder", str(picture.parent), source="owner", note_text="示範素材資料夾")
        store.update_draft(d["id"], media=[str(picture)])
    return engine.approve_draft(d["id"], text)          # the (fictional) owner's own yes


def _stand_in_owner_presses(stop: threading.Event, log: list) -> None:
    """A stand-in for the OWNER (test only, labelled as such): when 小言 has handed the
    composer over, press its 發佈 button once - what the owner would do by hand."""
    from app.social import visible_publisher as vp
    from app.tools.registry import dispatch

    while not stop.is_set():
        if (vp.live_operation() or {}).get("state") == "waiting_for_owner":
            time.sleep(3.0)                              # the owner reads it first
            snap = dispatch("browser_snapshot", {"goal": "發佈"})
            els = [e for items in ((snap.data or {}).get("groups") or {}).values() for e in items or []]
            button = next((e for e in els if str(e.get("role")) == "button" and str(e.get("name")) == "發佈"), None)
            if button:
                r = dispatch("browser_click", {"target_ref": button["ref"], "revision": (snap.data or {}).get("revision")})
                log.append({"at": time.time(), "pressed": bool(r.success), "by": "stand-in for the owner (test)"})
            return
        time.sleep(0.5)


def child(args) -> None:
    """Run one tick in a process that dies on purpose before/after the press."""
    from app.db import database
    from app.social import assignment as social

    database.init_db()
    if args.crash == "after":
        social._TEST_HOOKS["after_press"] = lambda: os._exit(3)
    elif args.crash == "before":
        social._TEST_HOOKS["before_press"] = lambda: os._exit(4)
    from app.assignments import engine

    engine.tick(_at(1))
    os._exit(0)


def _record(folder: Path, a: dict, text: str, before: int, started: float, **extra) -> dict:
    from app.assignments import engine, store
    from app.runtime import run_ledger
    from app.social import account_guard
    from app.social.assignment import SocialHandler

    a = store.get(a["id"])
    d = store.draft_for(a["id"], _slot().isoformat())
    mine = [p for p in _posts(folder)[before:] if p["text"] == text]
    evidence = SocialHandler._evidence_dir(a, d)
    steps = sorted(evidence.glob("*_steps.json")) if evidence.exists() else []
    platform = SocialHandler().platform(a)
    return {"assignment_id": a["id"], "destination": SocialHandler.destination(a), "seconds": round(time.time() - started, 1),
            "draft_status": d["status"], "result": d.get("result", ""), "hold_reason": d.get("hold_reason", ""),
            "assignment_status": a["status"], "paused_platform": bool(account_guard.paused(platform)),
            "ledger": (run_ledger.get(engine._key(a, _slot())) or {}).get("status"),
            "posts_on_site": mine, "evidence_dir": str(evidence), "steps_files": [str(s) for s in steps], **extra}


def run(args) -> None:
    folder = Path(args.dir)
    from app.assignments import commands, engine, store
    from app.browser import job_window
    from app.db import database
    from app.social import account_guard
    from app.social import assignment as social

    database.init_db()
    (folder / "site").mkdir(parents=True, exist_ok=True)
    (folder / "site" / "site.json").unlink(missing_ok=True)      # never the port of an earlier run
    site = subprocess.Popen([PY, str(ROOT / "tests" / "mock_social_site.py"), "--dir", str(folder / "site")],
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    viewer = None
    if args.view_port:
        env = {**os.environ, "XIAOYAN_ASSIGNMENT_PREVIEW": "1", "XIAOYAN_ASSIGNMENT_VIEW_ONLY": "1"}
        viewer = subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port",
                                   str(args.view_port), "--log-level", "warning"], cwd=str(ROOT), env=env,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    url = _site_url(folder)
    pictures = {"fb-page": _picture("採光示範.jpg", (250, 236, 210)), "ig": _picture("傍晚光線.jpg", (230, 210, 240))}
    report: dict = {"site": url, "pictures": {k: str(v) for k, v in pictures.items()},
                    "picture_sha256": {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in pictures.items()},
                    "part_a": {}, "part_b": {}}
    try:
        if not args.only or "a" in args.only.split(","):
            if args.pause_before_s:
                time.sleep(args.pause_before_s)          # time to open the overview page
            account_guard.forget_all()
            _control(folder, **{k: v[3] for k, v in PART_A.items()})
            print("== part A: one instruction, five destinations", flush=True)
            made = commands.say(SAY)
            group = made["group"]
            report["part_a"]["said"] = SAY
            report["part_a"]["reply"] = made["message"]
            members = {}
            for key, a in zip(PART_A, group["assignments"]):
                members[key] = _configure(a, key, url, PART_A[key][0])
            engine.tick(_at(-50))                        # prepared ahead (08:10)
            for key, a in members.items():
                _approve(a, PART_A[key][1], pictures.get(key))
            before = len(_posts(folder))
            stop, pressed_by_stand_in = threading.Event(), []
            helper = threading.Thread(target=_stand_in_owner_presses, args=(stop, pressed_by_stand_in), daemon=True)
            helper.start()
            started = time.time()
            first = engine.tick(_at(1))
            stop.set()
            report["part_a"]["first_tick"] = first
            report["part_a"]["owner_stand_in"] = pressed_by_stand_in
            # The group's rules are the owner's: the (fictional) owner agrees on the page,
            # then approves that post again.
            report["part_a"]["rules_agreed_by"] = "the owner (test stand-in writes the site's state)"
            _site_state(folder, rules_agreed=True)
            gd = store.draft_for(members["fb-group"]["id"], _slot().isoformat())
            report["part_a"]["group_after_first_tick"] = {"status": gd["status"], "hold_reason": gd.get("hold_reason", "")}
            engine.approve_draft(gd["id"])
            report["part_a"]["second_tick"] = engine.tick(_at(5))
            report["part_a"]["destinations"] = {key: _record(folder, a, PART_A[key][1], before, started)
                                                for key, a in members.items()}
            report["part_a"]["site_state"] = _site_state(folder)
            for key, r in report["part_a"]["destinations"].items():
                print(f"   {key}: {r['draft_status']} posts={len(r['posts_on_site'])} {r['result'][:50]}", flush=True)
        only = set((args.only or "").split(","))
        chosen_b = [n for n in PART_B if not args.only or "b" in only or n in only]
        if chosen_b:
            for name in chosen_b:
                key, condition, text, special = PART_B[name]
                print(f"== {name}", flush=True)
                account_guard.forget_all()
                _control(folder, **{key: condition})
                before = len(_posts(folder))
                a = commands.say(f"幫我經營 FB 粉專「示範-{name}」，每天早上九點發一篇看屋小技巧，語氣親切")["assignment"]
                a = _configure(a, key, url, "automatic")
                engine.tick(_at(-50))
                _approve(a, text, pictures.get(key) if key == "ig" else None)
                started = time.time()
                extra: dict = {"condition": condition}
                if special in ("after", "before"):
                    windows_before = job_window._browser_windows("chrome.exe")
                    code = subprocess.call([PY, __file__, "child", "--dir", str(folder), "--crash", special])
                    for left in job_window._browser_windows("chrome.exe") - windows_before:
                        job_window.close_window(left)       # only windows the killed run opened
                    extra["crash"] = {"exit_code": code, "posts_now": len(_posts(folder)) - before}
                    print("   crashed:", extra["crash"], flush=True)
                    extra["tick"] = engine.tick(_at(2))     # this process = the restart
                elif special == "close_window":
                    opened: dict = {}
                    social._TEST_HOOKS["window_opened"] = lambda handle: opened.update(handle=handle)
                    social._TEST_HOOKS["after_typed"] = lambda: job_window.close_window(opened["handle"])
                    extra["tick"] = engine.tick(_at(1))
                    social._TEST_HOOKS.pop("after_typed", None)
                    social._TEST_HOOKS.pop("window_opened", None)
                    extra["after_first_try"] = store.draft_for(a["id"], _slot().isoformat())["status"]
                    extra["posts_after_first_try"] = len(_posts(folder)) - before
                    extra["second_tick"] = engine.tick(_at(2))
                else:
                    extra["tick"] = engine.tick(_at(1))
                    extra["tick_again"] = engine.tick(_at(3))
                report["part_b"][name] = _record(folder, a, text, before, started, **extra)
                r = report["part_b"][name]
                print(f"   {r['draft_status']} posts={len(r['posts_on_site'])} {r['result'][:60] or r['hold_reason'][:60]}",
                      flush=True)
    finally:
        site.terminate()
        if viewer is not None and not args.keep_viewer:
            viewer.terminate()
        _control(folder)
        (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print("report:", folder / "report.json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("run", "child"))
    ap.add_argument("--dir", default=str(DEMO))
    ap.add_argument("--crash", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--view-port", type=int, default=0)
    ap.add_argument("--keep-viewer", action="store_true")
    ap.add_argument("--pause-before-s", type=float, default=0.0)
    args = ap.parse_args()
    folder = Path(args.dir)
    folder.mkdir(parents=True, exist_ok=True)
    _setup_env(folder)
    if args.mode == "child":
        child(args)
    else:
        run(args)


if __name__ == "__main__":
    main()
