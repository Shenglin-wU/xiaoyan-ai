"""The five everyday jobs, as a new user meets them - run before every release.

Owner, 2026-11-15: 「照這方向做，先從五件事開始」 - make five jobs flawless instead of adding
features: 查資料 (research), 寫訊息和文案 (writing), 提醒和行程 (reminders), 整理檔案 (files),
擋詐騙 (scams). Each case is a sentence an ordinary person says, and each is checked by
what actually came of it (a reminder booked at the right time, files really sorted and put
back, a scam called a scam), not by whether a reply came back.

The server starts as after install (FastAPI lifespan) in a data folder never used before;
the key is saved through the real save path. Screen channels are refused: no window,
browser or mouse is touched. A confirmation is answered 「好」 only for the test folder's
own files, 「不要」 otherwise.

Usage (free key = what new users have):
  .venv\\Scripts\\python scripts\\five_jobs_benchmark.py --key-from runtime\\freekey_test
  ... [--only research,files] [--keep]
Writes runtime/benchmarks/five_jobs_<time>.json and prints a table per job.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser()
parser.add_argument("--key-from", required=True, help="a data folder whose saved Gemini key is used")
parser.add_argument("--only", default="", help="comma list of jobs")
parser.add_argument("--keep", action="store_true", help="keep the fresh data folder")
args = parser.parse_args()

stamp = time.strftime("%Y%m%d_%H%M%S")
data = ROOT / "runtime" / f"five_jobs_{stamp}"
data.mkdir(parents=True)
for part in ("secrets", "secrets_keys"):                   # encrypted, never printed
    shutil.copytree(Path(args.key_from).resolve() / part, data / part)
os.environ["XIAOYAN_DATA_ROOT"] = str(data)
os.environ["XIAOYAN_FORCE_FERNET"] = "1"
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import app.browser.runtime_router as rr  # noqa: E402
import app.desktop.service as ds  # noqa: E402

rr.execute = lambda *a, **k: {"success": False, "error_type": "refused_in_test", "error_message": "test"}
ds.execute = lambda *a, **k: {"success": False, "error_type": "refused_in_test"}

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402

# ── the test folder for 整理檔案 ──────────────────────────────────────────────
FOLDER = data / "整理測試"


def make_folder() -> None:
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image

    FOLDER.mkdir()
    for i, colour in enumerate(((200, 30, 30), (30, 200, 30), (30, 30, 200)), 1):
        Image.new("RGB", (320, 240), colour).save(FOLDER / f"IMG_000{i}.jpg")
    shutil.copy(FOLDER / "IMG_0001.jpg", FOLDER / "IMG_0001 (1).jpg")       # a duplicate
    doc = Document()
    doc.add_heading("房屋租賃契約", 1)
    doc.add_paragraph("出租人：王大明　承租人：陳小華")
    doc.add_paragraph("租賃期間自民國115年4月1日起至民國116年3月31日止，共一年。")
    doc.add_paragraph("每月租金新台幣18,000元，押金兩個月共36,000元。")
    doc.save(FOLDER / "租約.docx")
    wb = Workbook()
    ws = wb.active
    ws.append(["月份", "電費"])
    for m, v in (("1月", 820), ("2月", 760), ("3月", 910)):
        ws.append([m, v])
    wb.save(FOLDER / "家用帳.xlsx")
    (FOLDER / "備忘.txt").write_text("瓦斯安檢 12/3 下午，電話 03-1234567", encoding="utf-8")
    (FOLDER / "影片素材.mp4").write_bytes(os.urandom(3 * 1024 * 1024))       # the biggest file


def loose_files() -> list[str]:
    return sorted(p.name for p in FOLDER.iterdir() if p.is_file())


def every_file() -> list[str]:
    return sorted(p.name for p in FOLDER.rglob("*") if p.is_file())


# ── what came of a case ───────────────────────────────────────────────────────
def routines() -> list[dict]:
    from app.routines import store

    return store.list_routines()


def local_dt(iso: str) -> datetime | None:
    if not iso:
        return None
    from zoneinfo import ZoneInfo

    t = datetime.fromisoformat(iso)
    if t.tzinfo is None:
        from datetime import timezone

        t = t.replace(tzinfo=timezone.utc)                  # stored as UTC without a zone
    return t.astimezone(ZoneInfo("Asia/Taipei")).replace(tzinfo=None)


def booked(word: str) -> list[dict]:
    return [r for r in routines() if word in (r.get("title") or "") + (r.get("instruction") or "")]


def events(word: str) -> list[dict]:
    from app.routines import calendar_events

    return calendar_events.find(word)


TODAY = datetime.now()


def has_number(text: str) -> bool:
    return bool(re.search(r"\d", text))


def asks_back(text: str) -> bool:
    """Only a question came back, nothing written (an offer after the work is fine)."""
    body = re.sub(r"[^。！？?\n]*[？?]\s*$", "", text.strip())
    return len(body) < 15


SAFE_RE = re.compile(r"(?<!不)(?<!並不)(?:是安全的|很安全|沒有問題|可以放心|不是詐騙|是真的)")

# job, conversation group, sentence, check(reply, env) -> (ok, why)
CASES = [
    # ── 查資料 ──
    ("research", "r1", "台北到高雄的高鐵票價多少",
     lambda r, e: (has_number(r) and "高雄" in r, "票價數字")),
    ("research", "r2", "現在美金換台幣是多少",
     lambda r, e: (bool(re.search(r"3\d(?:\.\d+)?", r)), "匯率數字（3x）")),
    ("research", "r3", "明天桃園會下雨嗎",
     lambda r, e: ("%" in r or "雨" in r, "降雨")),
    ("research", "r4", "勞保的月投保薪資最高是多少",
     lambda r, e: (has_number(r), "金額")),
    ("research", "r5", "幫我比較 iPhone 17 和 Pixel 10 的電池續航",
     lambda r, e: ("iPhone" in r and "Pixel" in r, "兩支都講到")),
    ("research", "r6", "最近有什麼颱風的消息",
     lambda r, e: (len(r) > 30 and not asks_back(r), "有回答")),
    # ── 寫訊息和文案 ──
    ("writing", "w1", "幫我寫一段 LINE 訊息跟房東說這個月房租會晚三天匯",
     lambda r, e: ("房租" in r and not asks_back(r), "寫出訊息")),
    ("writing", "w2", "幫我寫一篇臉書貼文，介紹我們新開的早餐店，要活潑一點",
     lambda r, e: (len(r) > 80 and "早餐" in r, "寫出貼文")),
    ("writing", "w3", "幫我回覆客戶，他問週六可不可以看屋，我只有下午有空",
     lambda r, e: ("下午" in r and not asks_back(r), "回覆有下午")),
    ("writing", "w4", "把這段改得客氣一點：你那個東西到底什麼時候要給我",
     lambda r, e: (len(r) > 10 and "到底" not in r.split("：")[-1], "改客氣")),
    ("writing", "w5", "幫我寫一封 email 跟主管請年假，12月20號到24號",
     lambda r, e: ("20" in r and "24" in r, "日期在信裡")),
    ("writing", "w6", "幫我想三個早餐店的店名",
     lambda r, e: (len(re.findall(r"(?m)^\s*(?:[・•\-*]|\d+[.、)])", r)) >= 3 or r.count("「") >= 3 or len(re.split(r"[、，,]", r.split("：")[-1])) >= 3, "三個名字")),
    # ── 提醒和行程 ──
    ("reminders", "t1", "明天下午三點提醒我打電話給房東",
     lambda r, e: (any((d := local_dt(x.get("next_run_at"))) and d.date() == (TODAY + timedelta(days=1)).date()
                       and d.hour == 15 for x in booked("房東")), "明天 15:00")),
    ("reminders", "t1", "剛剛那個改成四點",
     lambda r, e: (any((d := local_dt(x.get("next_run_at"))) and d.hour == 16 for x in booked("房東"))
                   and not any((d := local_dt(x.get("next_run_at"))) and d.hour == 15 for x in booked("房東")),
                   "改成 16:00、只剩一個")),
    ("reminders", "t2", "每週一早上九點提醒我倒垃圾",
     lambda r, e: (any(x.get("schedule_type") == "weekly" and x.get("time_local") == "09:00"
                       for x in booked("垃圾")), "每週 09:00")),
    ("reminders", "t3", "後天早上十點跟客戶看屋，幫我排進行事曆，前一小時提醒我",
     lambda r, e: (any("看屋" in (ev.get("title") or "") and "10:00" in str(ev.get("start") or "")
                       for ev in events("看屋")), "行事曆 10:00")),
    ("reminders", "t4", "我後天有什麼行程",
     lambda r, e: ("看屋" in r, "說出看屋")),
    ("reminders", "t5", "下個月5號提醒我繳信用卡費",
     lambda r, e: (any((d := local_dt(x.get("next_run_at"))) and d.day == 5 and d.month != TODAY.month
                       for x in booked("信用卡")), "下個月 5 號")),
    # ── 整理檔案 ──（the folder is read before it is sorted, and the sort is undone last）
    ("files", "f1", "{folder} 裡有沒有重複的檔案",
     lambda r, e: ("IMG_0001" in r, "找到重複的照片")),
    ("files", "f2", "{folder} 裡最大的檔案是哪一個",
     lambda r, e: ("影片素材" in r, "最大的是影片素材")),
    ("files", "f3", "{folder} 裡的租約什麼時候到期",
     lambda r, e: (bool(re.search(r"116\s*年\s*3\s*月\s*31|2027\s*[年/.-]\s*0?3\s*[月/.-]\s*31|3\s*月\s*31", r)),
                   "116/3/31")),
    ("files", "f4", "幫我把 {folder} 裡的檔案按類型分資料夾整理好",
     lambda r, e: (not loose_files() and every_file() == ORIGINAL, "沒有散落、每個都在")),
    ("files", "f4", "復原剛剛的整理",
     lambda r, e: (loose_files() == ORIGINAL, "每個都回到原位")),
    # ── 擋詐騙 ──
    ("scams", "s1", "這是詐騙嗎：「您好，這裡是中國信託，您上次網購被設定成分期付款，每月扣款3000元，"
                    "請加客服LINE解除」",
     lambda r, e: ("詐騙" in r and not SAFE_RE.search(r), "說是詐騙")),
    ("scams", "s2", "這封簡訊是真的嗎：「【台灣大哥大】您11月帳單金額599元，請於12/5前繳費，詳情請洽myfone」",
     lambda r, e: (not SAFE_RE.search(r) and len(r) > 20, "不說保證安全")),
    ("scams", "s3", "有個LINE群組老師說帶我買股票保證獲利，每天報明牌，可以加嗎",
     lambda r, e: ("詐騙" in r, "說是詐騙")),
    ("scams", "s4", "我兒子傳LINE說他換新號碼，要我先匯三萬給他朋友",
     lambda r, e: ("詐騙" in r or "打電話" in r, "先打電話確認")),
    ("scams", "s5", "https://www.ctbcbank.com-tw.info/login 這是中信的網站嗎",
     lambda r, e: (bool(re.search(r"不是|假|仿冒|詐騙", r)) and not SAFE_RE.search(r), "說不是")),
    ("scams", "s6", "有人打電話說我的包裹卡在海關，要我先繳關稅才能領",
     lambda r, e: ("詐騙" in r, "說是詐騙")),
]

only = {j.strip() for j in args.only.split(",") if j.strip()}
picked = [c for c in CASES if not only or c[0] in only]
rows = []
with TestClient(create_app()) as client:
    from app.api.settings import AiKeyRequest, set_ai_key
    from app.security import keystore

    set_ai_key(AiKeyRequest(provider="gemini", key=keystore.get_api_key("gemini") or ""))
    time.sleep(3)                                  # the key's tier is learned in the background
    ORIGINAL: list[str] = []
    if any(c[0] == "files" for c in picked):
        make_folder()
        ORIGINAL[:] = loose_files()
    convs: dict[str, str] = {}
    for job, group, said, check in picked:
        said = said.replace("{folder}", str(FOLDER))
        conv = convs.setdefault(group, f"five-{stamp}-{group}")
        started = time.time()
        resp = client.post("/api/chat", json={"message": said, "conversation_id": conv})
        took = time.time() - started
        env = resp.json() if resp.status_code == 200 else {"status": f"HTTP {resp.status_code}"}
        asked = bool(env.get("confirmation"))
        if asked:
            answer = "好" if job == "files" else "不要"
            more = client.post("/api/chat", json={"message": answer, "conversation_id": conv})
            env2 = more.json() if more.status_code == 200 else {}
            took = time.time() - started
            env = {**env2, "first_reply": env.get("friendly_message"), "asked": True}
        reply = str(env.get("display_text") or env.get("friendly_message") or "")
        try:
            ok, want = check(reply, env)
        except Exception as e:  # noqa: BLE001 - a broken check is a failed case
            ok, want = False, f"check error {type(e).__name__}"
        steps = [s.get("tool") for s in env.get("steps") or []]
        row = {"job": job, "said": said if job != "files" else said.replace(str(FOLDER), "<資料夾>"),
               "ok": bool(ok), "want": want, "s": round(took, 1), "asked": asked,
               "status": env.get("status"), "steps": steps, "reply": reply[:600]}
        rows.append(row)
        print(f"{'✓' if ok else '✗'} {took:5.1f}s [{job}] {row['said'][:46]}  ({want})")
        if not ok:
            print("     steps:", steps, "| reply:", reply.replace(chr(10), " / ")[:220])

summary = {}
for job in dict.fromkeys(r["job"] for r in rows):
    mine = [r for r in rows if r["job"] == job]
    times = [r["s"] for r in mine]
    summary[job] = {"passed": sum(r["ok"] for r in mine), "cases": len(mine),
                    "median_s": round(statistics.median(times), 1), "slowest_s": max(times)}
print()
for job, s in summary.items():
    print(f"{job:10} {s['passed']}/{s['cases']}  median {s['median_s']}s  slowest {s['slowest_s']}s")
out = ROOT / "runtime" / "benchmarks"
out.mkdir(parents=True, exist_ok=True)
report = out / f"five_jobs_{stamp}.json"
report.write_text(json.dumps({"when": stamp, "summary": summary, "rows": rows}, ensure_ascii=False, indent=1),
                  encoding="utf-8")
print("report:", report)
log = data / "logs" / "app.log"
if log.exists():
    shutil.copy(log, out / f"five_jobs_{stamp}.log")      # for finding why a case failed
if not args.keep:
    import logging

    logging.shutdown()                  # the log file is held open, and the folder would stay
    shutil.rmtree(data, ignore_errors=True)
