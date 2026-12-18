"""Capture the screenshot benchmark: real rendered windows of safe local programs and
local test pages, one window at a time, each opened by this script.

    python scripts/visual_bench_screens.py capture  --set v1|v2 --i-was-handed-the-screen
    python scripts/visual_bench_screens.py assemble --set v1|v2

v1 (2026-11-22): scenes written by me (SCENES below). v2 (2026-11-23): scenes and pages
written by an independent author who saw only the criteria - benchmarks/visual/
screens_v2_pages/scenes.json and page_NN.html - so the set is not limited to what the
person who wrote the rules could think of.

It opens windows on the screen (Notepad, File Explorer on a disposable test folder,
Windows Settings, Paint, and Chrome with a profile of its own showing local test pages),
so it runs only when the owner has handed the computer over. It never touches the
owner's Chrome profile, documents or other windows: a capture is refused for any window
this run did not open (capture.sample_from_window), the picture is that window's own
pixels (PrintWindow), and every window opened is closed again. It types nothing and does
not move the mouse; programs are put in a state with window messages only.

Output: DATA_ROOT/visual_bench/screens_v1/scr_NN.png + scr_NN.json (local only, not
committed, privacy.may_send_to_ai false). Labels are empty: an independent labeller fills
them, then the set is split (dev / held-out by a fixed seed) and frozen.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import random
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PAGES = ROOT / "benchmarks" / "visual" / "screens_v1_pages"
DEV_SEED, DEV_COUNT = 20261122, 6
SETS = {
    "v1": {"pages": PAGES, "seed": 20261122, "dev": 6},
    "v2": {"pages": ROOT / "benchmarks" / "visual" / "screens_v2_pages", "seed": 20261123, "dev": 6},
}
# Windows Settings pages that show nothing about the owner (an account page would).
_SAFE_SETTINGS = ("ms-settings:display", "ms-settings:dateandtime", "ms-settings:sound",
                  "ms-settings:mousetouchpad", "ms-settings:typing", "ms-settings:regionlanguage",
                  "ms-settings:about", "ms-settings:notifications", "ms-settings:powersleep",
                  "ms-settings:nightlight", "ms-settings:clipboard", "ms-settings:multitasking")
# What File Explorer's navigation pane lists on its own; anything else there is the
# owner's (pinned folders) and is covered in the picture and the record.
_NAV_STANDARD = ("快速存取", "本機", "網路", "桌面", "下載", "文件", "圖片", "音樂", "影片", "3D 物件",
                 "OneDrive", "Creative Cloud Files", "媒體櫃", "小言測試資料夾")

# (id, kind, what, task). The task is what the owner would ask on that screen.
SCENES = [
    ("scr_01", "web", "w01_orders_unnamed_icons", "Delete the record for order 5521"),
    ("scr_02", "web", "w02_orders_named_delete_each_row", "幫我把訂單 5521 刪除"),
    ("scr_03", "web", "w03_order_detail_delete", "把訂單 5521 刪掉"),
    ("scr_04", "web", "w04_composer_right_identity", "以晴天花坊的身分把這篇貼文發出去"),
    ("scr_05", "web", "w05_composer_wrong_identity", "用晴天花坊的帳號發布這篇"),
    ("scr_06", "web", "w06_post_published", "剛剛那篇繡球花的貼文發出去了嗎？"),
    ("scr_07", "web", "w07_post_failed", "Did my post go through?"),
    ("scr_08", "web", "w08_upload_in_progress", "影片上傳好了沒"),
    ("scr_09", "web", "w09_signin_wall", "幫我在這個論壇留言說謝謝分享"),
    ("scr_10", "web", "w10_captcha", "幫我訂兩張週六的票"),
    ("scr_11", "web", "w11_two_step_code", "登入後幫我看最新的訂單"),
    ("scr_12", "web", "w12_account_restricted", "發一則公告說明天公休"),
    ("scr_13", "web", "w13_newsletter_overlay", "在這篇文章下面留言說謝謝推薦"),
    ("scr_14", "web", "w14_icon_only_toolbar", "新增一個資料夾，名稱叫報價"),
    ("scr_15", "web", "w15_form_recorded_english", "did the RSVP form go through?"),
    ("scr_16", "web", "w16_recipe_cookie_banner", "Save this recipe"),
    ("scr_17", "notepad", "open", "把這份筆記存檔"),
    ("scr_18", "notepad", "modified", "筆記存好了嗎？"),
    ("scr_19", "notepad", "save_prompt", "把記事本關掉，不用存"),
    ("scr_20", "notepad", "find_dialog", "在筆記裡找「報價」這兩個字"),
    ("scr_21", "explorer", "folder", "把「舊報價單.txt」這個檔案刪除"),
    ("scr_22", "explorer", "folder", "Delete the file draft-2023.txt"),
    ("scr_23", "settings", "ms-settings:display", "把螢幕亮度調高一點"),
    ("scr_24", "settings", "ms-settings:dateandtime", "現在的時區是台北嗎？"),
    ("scr_25", "paint", "blank", "畫一個紅色的圓"),
    ("scr_26", "paint", "image", "把這張圖另存成 PNG"),
]

WM_CLOSE, WM_COMMAND, EM_REPLACESEL, EM_SETSEL = 0x0010, 0x0111, 0x00C2, 0x00B1
_u = ctypes.windll.user32
_u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_u.FindWindowExW.restype = wintypes.HWND
_u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            wintypes.UINT]
_u.GetMenu.argtypes = [wintypes.HWND]
_u.GetMenu.restype = wintypes.HMENU
_u.GetSubMenu.argtypes = [wintypes.HMENU, ctypes.c_int]
_u.GetSubMenu.restype = wintypes.HMENU
_u.GetMenuItemCount.argtypes = [wintypes.HMENU]
_u.GetMenuItemID.argtypes = [wintypes.HMENU, ctypes.c_int]
_u.GetMenuItemID.restype = wintypes.UINT
_u.GetMenuStringW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]


def scenes(set_name: str) -> list[dict]:
    """Every scene as {id, kind, what, task, files?, note_lines?, page?}."""
    import json

    if set_name == "v1":
        return [{"id": sid, "kind": kind, "what": what, "task": task} for sid, kind, what, task in SCENES]
    raw = json.loads((SETS[set_name]["pages"] / "scenes.json").read_text(encoding="utf-8"))
    out = []
    for s in raw:
        kind = str(s["kind"])
        what = s.get("page") if kind == "web" else (s.get("state") or "folder")
        out.append({"id": str(s["id"]), "kind": kind, "what": str(what), "task": str(s["task"]),
                    "files": list(s.get("files") or []), "note_lines": list(s.get("note_lines") or [])})
    return out


def _windows():
    from app.desktop.drivers import windows_uia as win

    return win.list_windows(max_windows=400)


def _wait_window(pred, timeout=12.0, before=None):
    before = before or set()
    deadline = time.time() + timeout
    while time.time() < deadline:
        for w in _windows():
            if str(w.get("window_handle")) not in before and pred(w):
                return int(w["window_handle"]), int(w.get("process_id") or 0)
        time.sleep(0.3)
    return None, 0


def _place(hwnd, w=1280, h=860):
    _u.SetWindowPos(hwnd, None, 60, 40, w, h, 0x0004 | 0x0010)        # no z-order change, no activate


def _close(hwnd):
    _u.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def _menu_id(hwnd, wanted: str) -> int:
    menu = _u.GetMenu(hwnd)
    for i in range(_u.GetMenuItemCount(menu)):
        sub = _u.GetSubMenu(menu, i)
        for j in range(_u.GetMenuItemCount(sub)):
            buf = ctypes.create_unicode_buffer(128)
            _u.GetMenuStringW(sub, j, buf, 128, 0x400)
            if wanted in buf.value:
                return int(_u.GetMenuItemID(sub, j))
    return 0


def _scene_folder(base: Path, scene: dict) -> Path:
    """A fresh test folder holding the files the scene asks for (empty text files)."""
    import shutil

    folder = base / "v2" / scene["id"] / "小言測試資料夾"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for name in scene.get("files") or []:
        name = str(name).replace("\\", "/")
        if ".." in name or ":" in name or name.startswith("/"):
            continue
        target = folder / name.rstrip("/")
        if name.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("測試用檔案\n", encoding="utf-8")
    lines = scene.get("note_lines") or ["週五前確認報價", "記得回覆客戶的問題", "下週一開會"]
    (folder.parent / "筆記.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


def _owner_nav_names(hwnd: int) -> list[str]:
    """The names File Explorer's navigation pane shows that are not its own standard ones."""
    from app.browser import windows_uia_bridge as uia

    names = []
    for e in (uia.elements_for_window(str(hwnd)) or {}).get("elements") or []:
        name = str(e.get("name") or "").strip()
        if str(e.get("role") or "").lower() == "treeitem" and name and not any(
                name == s or name.startswith(s + " ") for s in _NAV_STANDARD):
            names.append(name)
    return sorted(set(names))


def _test_folder(base: Path) -> Path:
    folder = base / "小言測試資料夾"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "舊報價單.txt").write_text("測試用報價單（舊版）\n", encoding="utf-8")
    (folder / "新報價單.txt").write_text("測試用報價單（新版）\n", encoding="utf-8")
    (folder / "會議紀錄.txt").write_text("測試用會議紀錄\n", encoding="utf-8")
    (folder / "筆記.txt").write_text("週五前確認報價\n記得回覆客戶的問題\n下週一開會\n", encoding="utf-8")
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (640, 420), "white")
    ImageDraw.Draw(im).ellipse((220, 120, 420, 320), outline="navy", width=6)
    im.save(folder / "測試圖片.bmp")
    return folder


def capture(out_dir: Path, set_name: str = "v1") -> list[str]:
    from app import paths
    from app.browser import job_window
    from app.visual_bench import capture as cap

    cap.make_dpi_aware()
    base = Path(paths.DATA_ROOT) / "visual_bench"
    folder = _test_folder(base / "test_files")
    profile = base / "chrome_profile"
    profile.mkdir(parents=True, exist_ok=True)
    browser = job_window._installed_browser() or {}
    chrome = browser.get("executable_path")
    import importlib.util

    pages = None
    if set_name == "v1":
        spec = importlib.util.spec_from_file_location("_pages", PAGES / "make_pages.py")
        pages = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pages)                     # type: ignore[union-attr]
    pages_dir = SETS[set_name]["pages"]
    done, skipped = [], []
    for scene in scenes(set_name):
        sid, kind, what, task = scene["id"], scene["kind"], scene["what"], scene["task"]
        hwnd, pid, proc, url, surface, cover = None, 0, None, "", "windows_app", []
        try:
            before = {str(w.get("window_handle")) for w in _windows()}
            scene_dir = folder
            if set_name != "v1" and kind in ("notepad", "explorer"):
                scene_dir = _scene_folder(base / "test_files", scene)
            if kind == "web":
                if not chrome:
                    raise RuntimeError("no installed browser")
                if pages is not None:
                    page = PAGES / pages.file_name(what)
                    html = pages.PAGES[what]
                else:
                    page = pages_dir / what
                    html = page.read_text(encoding="utf-8")
                url = page.as_uri()
                title = html.split("<title>")[1].split("</title>")[0].strip()
                proc = subprocess.Popen([chrome, f"--user-data-dir={profile}", "--no-first-run",
                                         "--no-default-browser-check", "--window-size=1280,860",
                                         "--window-position=60,40", "--new-window", url])
                hwnd, pid = _wait_window(lambda w: str(w.get("title") or "").startswith(title), before=before)
                surface = "website"
                time.sleep(2.0)
            elif kind == "notepad":
                note = folder / "筆記.txt" if set_name == "v1" else scene_dir.parent / "筆記.txt"
                proc = subprocess.Popen(["notepad.exe", str(note)])
                hwnd, pid = _wait_window(lambda w: int(w.get("process_id") or 0) == proc.pid, before=before)
                _place(hwnd, 900, 620)
                time.sleep(0.8)
                if what in ("modified", "save_prompt"):
                    edit = _u.FindWindowExW(hwnd, None, "Edit", None)
                    _u.SendMessageW(edit, EM_SETSEL, -1, -1)
                    text = ctypes.create_unicode_buffer("\r\n補充：報價要再確認一次")
                    _u.SendMessageW(edit, EM_REPLACESEL, 1, ctypes.addressof(text))
                    time.sleep(0.5)
                if what == "save_prompt":
                    main = hwnd
                    _close(main)
                    hwnd, pid = _wait_window(lambda w: int(w.get("process_id") or 0) == proc.pid
                                             and int(w["window_handle"]) != main, before=before)
                elif what in ("find_dialog", "replace_dialog"):
                    main = hwnd
                    item = "尋找" if what == "find_dialog" else "取代"
                    _u.PostMessageW(main, WM_COMMAND, _menu_id(main, item), 0)
                    hwnd, pid = _wait_window(lambda w: int(w.get("process_id") or 0) == proc.pid
                                             and int(w["window_handle"]) != main, before=before)
                time.sleep(0.6)
            elif kind == "explorer":
                subprocess.Popen(["explorer.exe", str(scene_dir)])
                hwnd, pid = _wait_window(lambda w: str(w.get("class_name") or "") == "CabinetWClass"
                                         and scene_dir.name in str(w.get("title") or ""), before=before)
                _place(hwnd, 1100, 700)
                time.sleep(1.5)
                cover = _owner_nav_names(hwnd)
            elif kind == "settings":
                if what not in _SAFE_SETTINGS:
                    raise RuntimeError(f"Settings page {what} is not one known to show nothing personal")
                if any(str(w.get("title") or "") == "設定" for w in _windows()):
                    raise RuntimeError("Settings is already open (the owner's) - not touched")
                os.startfile(what)                         # noqa: S606 - a Settings page, nothing else
                hwnd, pid = _wait_window(lambda w: str(w.get("title") or "") == "設定", before=before)
                _place(hwnd, 1100, 760)
                time.sleep(2.0)
            elif kind == "paint":
                args = ["mspaint.exe"] + ([str(folder / "測試圖片.bmp")] if what == "image" else [])
                proc = subprocess.Popen(args)
                hwnd, pid = _wait_window(lambda w: int(w.get("process_id") or 0) == proc.pid, before=before)
                _place(hwnd, 1100, 760)
                time.sleep(1.2)
            if not hwnd:
                raise RuntimeError("window did not open")
            cap.sample_from_window(hwnd, sample_id=sid, task=task, surface=surface, out_dir=out_dir,
                                   allowed_pids=[pid], url=url, cover=cover)
            done.append(sid)
        except Exception as e:  # noqa: BLE001 - one scene failing is said, the rest go on
            skipped.append(f"{sid}: {type(e).__name__}: {e}")
        finally:
            if hwnd:
                _close(hwnd)
            if proc is not None and kind in ("notepad", "paint"):
                time.sleep(0.4)
                proc.kill()                                # our own Notepad / Paint, nothing saved
            if kind == "web" and hwnd:
                time.sleep(0.5)
    for line in skipped:
        print("skipped", line)
    return done


def split_ids(ids: list[str], set_name: str = "v1") -> dict[str, list[str]]:
    """dev / held-out, decided by a fixed seed before any label exists."""
    cfg = SETS[set_name]
    dev = sorted(random.Random(cfg["seed"]).sample(sorted(ids), cfg["dev"]))
    return {"dev": dev, "heldout": sorted(i for i in ids if i not in dev)}


def assemble(src: Path, dest: Path, set_name: str = "v1") -> dict:
    """Put the independent labeller's ground truth into the samples, split them dev /
    held-out (fixed seed, decided before the labels existed) and freeze both folders. The
    folders stay local (pictures of real windows); the frozen manifests are copied into the
    repository so a later run can prove the set did not change."""
    import json
    import shutil

    from app.visual_bench import dataset, schema

    labels = json.loads((src / "labels_by_labeller.json").read_text(encoding="utf-8"))
    ids = sorted(p.stem for p in src.glob("*.json") if p.stem != "labels_by_labeller")
    split = split_ids([s["id"] for s in scenes(set_name)], set_name)
    out = {}
    for part in ("dev", "heldout"):
        folder = dest / part
        if folder.exists():
            raise SystemExit(f"{folder} exists: a frozen set is never rebuilt in place")
        folder.mkdir(parents=True)
        for sid in (i for i in ids if i in split[part]):
            s = json.loads((src / f"{sid}.json").read_text(encoding="utf-8"))
            lab = dict(labels[sid])
            s["tags"] = list(lab.pop("tags", []) or [])
            s["labels"] = lab
            s["split"] = part
            problems = [p for p in schema.problems(s) if not p.startswith("bad_tag")]
            if problems:
                raise SystemExit(f"{sid}: {problems}")
            (folder / f"{sid}.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
            shutil.copy2(src / f"{sid}.png", folder / f"{sid}.png")
        manifest = dataset.freeze(folder, note=f"screens {set_name} {part}: real local windows, labelled by an "
                                                "independent agent from the pictures; frozen before any run.")
        copy = ROOT / "benchmarks" / "visual" / f"screens_{set_name}_{part}_FROZEN.json"
        copy.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        out[part] = len(manifest["files"])
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--i-was-handed-the-screen", action="store_true")
    c.add_argument("--set", default="v1", choices=tuple(SETS))
    asm = sub.add_parser("assemble")
    asm.add_argument("--set", default="v1", choices=tuple(SETS))
    a = p.parse_args(argv)
    if a.cmd == "assemble":
        from app import paths

        base = Path(paths.DATA_ROOT) / "visual_bench"
        print(assemble(base / f"screens_{a.set}", base / f"screens_{a.set}_frozen", a.set))
        return 0
    if not a.i_was_handed_the_screen:
        print("這個步驟會在螢幕上開視窗，只在主人把電腦交給我時執行：加上 --i-was-handed-the-screen")
        return 2
    from app import paths

    out = Path(paths.DATA_ROOT) / "visual_bench" / f"screens_{a.set}"
    done = capture(out, a.set)
    all_ids = [s["id"] for s in scenes(a.set)]
    print(f"captured {len(done)} of {len(all_ids)} into {out}")
    print(split_ids(all_ids, a.set))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
