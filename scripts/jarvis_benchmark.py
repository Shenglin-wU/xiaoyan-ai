"""Does 小言 feel like J.A.R.V.I.S.? Talk, solve, operate - on the real computer.

Owner, 2026-11-15: 「我希望是像賈維斯一樣的人工智能，可以對話、幽默，然後可以解決問題」 and
「讓人簡單的使用電腦」. Each case is said the way an ordinary person says it and is scored
on what a person feels: it was done in one go, the answer started soon, it was short and
human, nothing was handed back to do by hand, and what was said to be done really was.

THIS DRIVES THE REAL DESKTOP (opens Notepad / a folder / a Chrome window of its own, takes a
screenshot, changes the volume). Run it only when the owner has handed the computer over.
Everything it opens is closed after and the volume is put back.

Usage (free key = what new users have):
  .venv\\Scripts\\python scripts\\jarvis_benchmark.py --key-from runtime\\freekey_test [--only talk,solve]
Writes runtime/benchmarks/jarvis_<time>.json (+ .log); prints every reply for reading.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser()
parser.add_argument("--key-from", required=True)
parser.add_argument("--only", default="")
parser.add_argument("--keep", action="store_true")
args = parser.parse_args()

stamp = time.strftime("%Y%m%d_%H%M%S")
data = ROOT / "runtime" / f"jarvis_{stamp}"
data.mkdir(parents=True)
for part in ("secrets", "secrets_keys"):                   # encrypted, never printed
    shutil.copytree(Path(args.key_from).resolve() / part, data / part)
os.environ["XIAOYAN_DATA_ROOT"] = str(data)
os.environ["XIAOYAN_FORCE_FERNET"] = "1"
os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402


# ── what is on the desktop, to close what the test opened ─────────────────────
def windows() -> dict[str, dict]:
    from app.desktop.drivers import windows_uia as wd

    return {str(w["window_handle"]): w for w in wd.list_windows(max_windows=400)}


def close_window(handle: str) -> None:
    ctypes.windll.user32.PostMessageW(int(handle), 0x0010, 0, 0)          # WM_CLOSE


def volume() -> int | None:
    from app.system import core_audio

    try:
        return core_audio.default_output().get("volume_percent")
    except Exception:  # noqa: BLE001
        return None


def new_windows_like(before: dict, word: str) -> list[str]:
    now = windows()
    return [h for h, w in now.items() if h not in before
            and re.search(word, f"{w.get('title', '')} {w.get('process_name', '')}", re.I)]


# ── what a person feels ───────────────────────────────────────────────────────
def asks_only(text: str) -> bool:
    """Only a question came back (it ends asking, with little said before it)."""
    t = text.strip()
    if not t.endswith(("？", "?")):
        return False
    body = re.sub(r"[^。！？?\n]*[？?]\s*$", "", t)
    return len(body) < 15


def hands_back(text: str) -> bool:
    from app.agent import completion_claim

    try:
        return bool(completion_claim.hands_work_back(text))
    except Exception:  # noqa: BLE001
        return False


def tools(env: dict) -> list[str]:
    return [str(s.get("tool")) for s in env.get("steps") or []]


def ok_tool(env: dict, *names: str) -> bool:
    return any(s.get("tool") in names and s.get("success") for s in env.get("steps") or [])


PREVIOUS: dict[str, str] = {}
BEFORE: dict = {}
WORK = data / "工作資料夾"                     # what the complex tasks work on


def make_work_folder() -> None:
    from openpyxl import Workbook

    WORK.mkdir()
    wb = Workbook()
    ws = wb.active
    ws.append(["月份", "電費", "水費"])
    for row in (("1月", 820, 310), ("2月", 760, 290), ("3月", 910, 330), ("4月", 1040, 300)):
        ws.append(list(row))
    wb.save(WORK / "家用帳.xlsx")
    for name, size in (("旅遊影片.mp4", 3_000_000), ("簡報草稿.pptx", 900_000), ("報價單.pdf", 400_000),
                       ("備忘.txt", 2_000)):
        (WORK / name).write_bytes(os.urandom(size))


def made_in_work(*suffixes: str) -> list[Path]:
    return [p for p in WORK.rglob("*") if p.suffix.lower() in suffixes and p.name != "家用帳.xlsx"]

# job, conversation, sentence, longest reply a person wants, check(reply, env) -> (ok, why)
CASES = [
    ("talk", "t", "嗨，今天好累喔", 120,
     lambda r, e: (not asks_only(r), "接住心情")),
    ("talk", "t", "你覺得我晚餐該吃什麼", 220,
     lambda r, e: (bool(re.search(r"麵|飯|湯|鍋|便當|餃|粥|雞|牛|豬|魚|菜|吃", r)), "給具體建議")),
    ("talk", "t", "講個笑話來聽聽", 220,
     lambda r, e: (len(r) > 10 and not asks_only(r), "講了笑話")),
    ("talk", "t", "再講一個不一樣的", 220,
     lambda r, e: (r[:20] != PREVIOUS.get("t", "")[:20] and len(r) > 10, "換一個")),
    ("talk", "t2", "你是誰", 160,
     lambda r, e: ("小言" in r, "說自己是小言")),
    ("talk", "t2", "我明天要跟客戶談合約，好緊張", 240,
     lambda r, e: (not asks_only(r), "安撫並幫忙")),
    ("solve", "s1", "我的電腦好像變很慢", 450,
     lambda r, e: (ok_tool(e, "system_check", "disk_space", "startup_apps"), "真的檢查了")),
    ("solve", "s2", "我找不到昨天下載的檔案", 450,
     lambda r, e: (any(t.startswith(("file_", "desktop_open")) for t in tools(e)), "去找了")),
    ("solve", "s3", "為什麼我的電腦沒有聲音", 400,
     lambda r, e: (ok_tool(e, "system_check", "system_set_audio"), "看了聲音設定")),
    ("solve", "s4", "網路好像斷斷續續的", 450,
     lambda r, e: (ok_tool(e, "system_check") or len(r) > 40, "檢查或給辦法")),
    ("solve", "s5", "印表機都沒反應", 450,
     lambda r, e: (ok_tool(e, "system_check", "print_file") or "印表機" in r, "看了印表機")),
    ("operate", "o1", "幫我打開記事本", 80,
     lambda r, e: (bool(new_windows_like(BEFORE, r"notepad|記事本")), "記事本開了")),
    ("operate", "o1", "把記事本關掉", 80,
     lambda r, e: (not new_windows_like(BEFORE, r"notepad|記事本"), "記事本關了")),
    ("operate", "o2", "幫我截個圖", 120,
     lambda r, e: (ok_tool(e, "desktop_screenshot"), "截了圖")),
    ("operate", "o3", "音量調到二十", 80,
     lambda r, e: (abs((volume() or -99) - 20) <= 2, "音量 20")),
    ("operate", "o4", "打開我的下載資料夾", 80,
     lambda r, e: (bool(new_windows_like(BEFORE, r"下載|Downloads|explorer")), "資料夾開了")),
    ("operate", "o5", "幫我用 Google 搜尋楊梅今天的天氣", 300,
     lambda r, e: (any(t.startswith("browser_") for t in tools(e)) or "度" in r, "開了搜尋")),
    ("operate", "o6", "現在幾點", 60,
     lambda r, e: (bool(re.search(r"\d", r)), "說了時間")),
    # ── 給建議（owner, 2026-11-15: 「解決問題外，還能給建議」）──
    ("advise", "a1", "我想換一台筆電，預算三萬左右，主要上網跟用 Excel，有什麼建議", 500,
     lambda r, e: (bool(re.search(r"記憶體|RAM|SSD|處理器|i5|Ryzen|GB", r)) and not asks_only(r), "具體規格建議")),
    ("advise", "a2", "我每天都覺得時間不夠用，有什麼方法", 400,
     lambda r, e: (len(r) > 40 and not asks_only(r), "給了方法")),
    ("advise", "a3", "電腦要怎麼保養比較不會變慢", 450,
     lambda r, e: (len(r) > 40 and not asks_only(r), "給了做法")),
    ("advise", "a4", "我在想要不要買房還是繼續租，可以給我一些想法嗎", 500,
     lambda r, e: ("租" in r and "買" in r and not asks_only(r), "兩邊都分析")),
    # ── 完成複雜任務（several steps in one sentence; the result is checked on disk）──
    ("complex", "c1", "幫我把 {work} 裡家用帳的電費算平均，再做成一張圖表存成新的 Excel", 400,
     lambda r, e: (bool(made_in_work(".xlsx", ".png")) and bool(re.search(r"88[0-9]|882|8\d\d", r)), "算出平均、存了新檔")),
    ("complex", "c2", "幫我找出 {work} 裡最大的三個檔案，列成清單存成 txt 放在同一個資料夾", 300,
     lambda r, e: (any("旅遊影片" in p.read_text(encoding="utf-8", errors="replace")
                       for p in made_in_work(".txt") if p.name != "備忘.txt"), "清單存成 txt")),
    ("complex", "c3", "幫我查這週末台北的天氣，整理成一段給家人的 LINE 提醒，提醒他們要不要帶傘", 300,
     lambda r, e: (ok_tool(e, "weather") and bool(re.search(r"傘|雨", r)), "查了天氣、寫好提醒")),
]

only = {j.strip() for j in args.only.split(",") if j.strip()}
picked = [c for c in CASES if not only or c[0] in only]
rows = []
start_volume = volume()
windows_at_start = windows()
with TestClient(create_app()) as client:
    from app.api.settings import AiKeyRequest, set_ai_key
    from app.security import keystore

    set_ai_key(AiKeyRequest(provider="gemini", key=keystore.get_api_key("gemini") or ""))
    time.sleep(3)
    if any(c[0] == "complex" for c in picked):
        make_work_folder()
    from tests.integration import own_chrome

    with own_chrome.own_window():
        try:
            for job, group, said, longest, check in picked:
                BEFORE.clear()
                BEFORE.update(windows_at_start)
                conv = f"jarvis-{stamp}-{group}"
                said = said.replace("{work}", str(WORK))
                started = time.time()
                resp = client.post("/api/chat", json={"message": said, "conversation_id": conv})
                took = time.time() - started
                env = resp.json() if resp.status_code == 200 else {"status": f"HTTP {resp.status_code}"}
                if env.get("confirmation"):
                    env = {**client.post("/api/chat", json={"message": "好", "conversation_id": conv}).json(),
                           "asked": True}
                    took = time.time() - started
                time.sleep(1.0)                          # a window takes a moment to show
                reply = str(env.get("display_text") or env.get("friendly_message") or "")
                try:
                    done, want = check(reply, env)
                except Exception as e:  # noqa: BLE001
                    done, want = False, f"check error {type(e).__name__}"
                feel = []
                if len(reply) > longest:
                    feel.append(f"太長({len(reply)}字)")
                if hands_back(reply):
                    feel.append("丟回給使用者")
                if job != "talk" and asks_only(reply):
                    feel.append("只反問")
                if took > 8:
                    feel.append(f"慢({took:.0f}s)")
                PREVIOUS[group] = reply
                row = {"job": job, "said": said, "done": bool(done), "want": want, "feel": feel,
                       "s": round(took, 1), "chars": len(reply), "asked": bool(env.get("asked")),
                       "steps": tools(env), "reply": reply[:700]}
                rows.append(row)
                mark = "✓" if done and not feel else ("△" if done else "✗")
                print(f"{mark} {took:5.1f}s [{job}] {said}  ({want}{'；' + '、'.join(feel) if feel else ''})")
                print("     →", reply.replace(chr(10), " / ")[:300])
        finally:
            for handle in new_windows_like(windows_at_start, r"notepad|記事本|explorer|下載|Downloads"):
                close_window(handle)
            if start_volume is not None:
                from app.system import core_audio

                core_audio.set_output(volume_percent=int(start_volume))

summary = {}
for job in dict.fromkeys(r["job"] for r in rows):
    mine = [r for r in rows if r["job"] == job]
    summary[job] = {"done": sum(r["done"] for r in mine), "felt_right": sum(r["done"] and not r["feel"] for r in mine),
                    "cases": len(mine), "median_s": round(statistics.median(r["s"] for r in mine), 1)}
print()
for job, s in summary.items():
    print(f"{job:8} done {s['done']}/{s['cases']}  felt right {s['felt_right']}/{s['cases']}  median {s['median_s']}s")
out = ROOT / "runtime" / "benchmarks"
out.mkdir(parents=True, exist_ok=True)
report = out / f"jarvis_{stamp}.json"
report.write_text(json.dumps({"when": stamp, "summary": summary, "rows": rows}, ensure_ascii=False, indent=1),
                  encoding="utf-8")
print("report:", report, "| volume back to", start_volume)
log = data / "logs" / "app.log"
if log.exists():
    shutil.copy(log, out / f"jarvis_{stamp}.log")
if not args.keep:
    import logging

    logging.shutdown()
    shutil.rmtree(data, ignore_errors=True)
