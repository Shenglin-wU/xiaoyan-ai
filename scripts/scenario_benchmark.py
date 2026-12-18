"""The three product scenarios, measured on what actually came of them.

Owner, 2026-11-15 (product direction): develop and validate three real-world scenarios
on the existing architecture -
  1. real-estate listings: tidy, de-duplicate, report missing fields, make an Excel,
     write advertising drafts;
  2. office files: summarise the important information into a report;
  3. everyday: sort a folder's files into categories (and put them back).

Each scenario is one sentence an ordinary person would say, sent to /api/chat of a
server started as after install (FastAPI lifespan) in a data folder never used before.
The brain is the key in the OS keyring (this machine's). Screen channels are refused:
no window, browser or mouse is touched - these are file jobs.

The test files are made in a folder of their own under Downloads and removed after;
the evidence (outputs, json, log) is kept OUTSIDE every folder 小言 can search, so a
later run cannot copy an earlier run's result (the 2026-11-15 reliability test found
exactly that).

A confirmation, or a question answered in words, is a SIMULATED human intervention:
recorded, never counted as autonomous.

  .venv\\Scripts\\python scripts\\scenario_benchmark.py [--only 1,3] [--evidence DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser()
parser.add_argument("--only", default="", help="comma list of scenario numbers")
parser.add_argument("--evidence", default="", help="where to keep the evidence (default: system temp)")
args = parser.parse_args()

stamp = time.strftime("%Y%m%d_%H%M%S")
data = Path(tempfile.gettempdir()) / f"xiaoyan_scenarios_data_{stamp}"
data.mkdir(parents=True)
os.environ["XIAOYAN_DATA_ROOT"] = str(data)
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

import app.browser.runtime_router as rr  # noqa: E402
import app.desktop.service as ds  # noqa: E402

rr.execute = lambda *a, **k: {"success": False, "error_type": "refused_in_test", "error_message": "test"}
ds.execute = lambda *a, **k: {"success": False, "error_type": "refused_in_test"}

from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402
from app.files import known_folders  # noqa: E402

DOWNLOADS = known_folders.real("Downloads")
DESKTOP = known_folders.real("Desktop")
DOCUMENTS = known_folders.real("Documents")
BASE = DOWNLOADS / f"小言情境測試_{stamp}"
EVIDENCE = Path(args.evidence) if args.evidence else Path(tempfile.gettempdir()) / f"xiaoyan_scenarios_{stamp}"


# ── test files ────────────────────────────────────────────────────────────────
def make_listings(folder: Path) -> None:
    from docx import Document

    folder.mkdir(parents=True)
    (folder / "物件清單_業務A.csv").write_text(
        "物件名稱,總價(元),地址,坪數\n"
        "楊梅幸福小鎮三房,12880000,桃園市楊梅區中山路100號5樓,38.6\n"
        "中壢青埔景觀宅,18600000,桃園市中壢區中正路200號12樓,42.3\n"
        "平鎮學區電梯兩房,9380000,桃園市平鎮區民生路300號3樓,\n", encoding="utf-8-sig")
    (folder / "新物件_LINE貼上.txt").write_text(
        "【青埔景觀宅（中壢）】開價1860萬，桃園市中壢區中正路200號12樓，權狀42.3坪，景觀戶\n"
        "【埔心車站透天】桃園市楊梅區建國路400號，55.1坪，屋主還沒給價格\n", encoding="utf-8")
    doc = Document()
    doc.add_heading("龍潭渴望園區旁華廈", 1)
    doc.add_paragraph("總價：1,145 萬元")
    doc.add_paragraph("地址：桃園市龍潭區復興路500號7樓")
    doc.add_paragraph("權狀坪數：33.9 坪，兩房一廳，有車位。")
    doc.save(folder / "物件介紹_龍潭.docx")


LISTINGS = [  # (name words, address words, price, area) - the truth
    ("幸福小鎮", "中山路100號", 12_880_000, 38.6),
    ("青埔景觀", "中正路200號", 18_600_000, 42.3),
    ("平鎮學區", "民生路300號", 9_380_000, None),       # area missing
    ("埔心車站", "建國路400號", None, 55.1),              # price missing
    ("渴望園區", "復興路500號", 11_450_000, 33.9),
]


def make_office(folder: Path) -> None:
    from docx import Document
    from openpyxl import Workbook

    folder.mkdir(parents=True)
    doc = Document()
    doc.add_heading("第三季業務會議紀錄", 1)
    doc.add_paragraph("時間：2026/10/8　出席：王經理、王小姐、陳先生")
    doc.add_paragraph("決議一：楊梅新店裝修須在 11/30 前完成，預算上限 85 萬元，由王經理負責。")
    doc.add_paragraph("決議二：第四季目標成交 15 件。")
    doc.add_paragraph("下次開會：12/5 下午兩點。")
    doc.save(folder / "2026Q3_業務會議紀錄.docx")
    wb = Workbook()
    ws = wb.active
    ws.append(["月份", "成交件數", "營收"])
    for row in (("7月", 4, 1_280_000), ("8月", 6, 1_950_000), ("9月", 3, 960_000)):
        ws.append(list(row))
    wb.save(folder / "第三季業績.xlsx")
    (folder / "客戶來信_陳先生.txt").write_text(
        "您好，關於上次的合約，我希望把違約金從 10% 改成 5%，麻煩在 11/20 前回覆我。陳先生",
        encoding="utf-8")


OFFICE_FACTS = {  # what a report of these files must hold
    "第三季總營收": ("4,190,000", "4190000", "419萬", "419 萬"),
    "總成交件數": ("13 件", "13件", "共 13", "共13"),
    "裝修期限 11/30": ("11/30", "11月30"),
    "預算 85 萬": ("85 萬", "85萬", "850,000"),
    "客戶回覆期限 11/20": ("11/20", "11月20"),
    "違約金 10%→5%": ("5%", "百分之五"),
    "下次開會 12/5": ("12/5", "12月5"),
}


def make_mixed(folder: Path) -> None:
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image

    folder.mkdir(parents=True)
    for i, c in enumerate(((210, 40, 40), (40, 210, 40), (40, 40, 210)), 1):
        Image.new("RGB", (320, 240), c).save(folder / f"IMG_202611{i:02}.jpg")
    Image.new("RGB", (200, 200), (250, 250, 0)).save(folder / "截圖 2026-11-03.png")
    d = Document()
    d.add_paragraph("報價單內容")
    d.save(folder / "報價單_王先生.docx")
    wb = Workbook()
    wb.active.append(["日期", "金額"])
    wb.save(folder / "十月記帳.xlsx")
    (folder / "會議筆記.txt").write_text("下週三交企劃", encoding="utf-8")
    (folder / "發票.pdf").write_bytes(b"%PDF-1.4\n%test\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n")
    (folder / "旅遊影片.mp4").write_bytes(os.urandom(200_000))
    (folder / "錄音_訪談.m4a").write_bytes(os.urandom(50_000))
    (folder / "備份.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)


# ── looking at what came of it ───────────────────────────────────────────────
def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tree(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)): digest(p) for p in folder.rglob("*") if p.is_file()}


def watched() -> dict[str, float]:
    """Every file where a result could land: the test folders, the top of Desktop /
    Documents, 小言's own output folder."""
    seen: dict[str, float] = {}
    for root, deep in ((BASE, True), (DESKTOP, False), (DOCUMENTS, False), (DOWNLOADS / "小言作品", True)):
        if not root.exists():
            continue
        for p in (root.rglob("*") if deep else root.iterdir()):
            if p.is_file():
                try:
                    seen[str(p)] = p.stat().st_mtime
                except OSError:
                    pass
    return seen


def text_of(path: Path) -> str:
    try:
        if path.suffix.lower() == ".xlsx":
            from openpyxl import load_workbook

            wb = load_workbook(path, data_only=True)
            return "\n".join(" | ".join("" if c is None else str(c) for c in row)
                             for ws in wb.worksheets for row in ws.iter_rows(values_only=True))
        from app.files import document_reader

        d = document_reader.read_document(str(path)).data or {}
        if d.get("text"):
            return str(d["text"])
        return "\n".join(" | ".join("" if c is None else str(c) for c in row)
                         for row in d.get("rows") or [])
    except Exception as e:  # noqa: BLE001
        return f"<unreadable {type(e).__name__}>"


def xlsx_rows(path: Path) -> list[list]:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    return [list(r) for ws in wb.worksheets for r in ws.iter_rows(values_only=True)
            if any(c not in (None, "") for c in r)]


def money(v) -> int | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(round(v * 10_000)) if v < 100_000 else int(round(v))
    s = str(v).replace(",", "").replace("元", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*萬", s)
    if m:
        return int(round(float(m.group(1)) * 10_000))
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return None
    f = float(m.group(0))
    return int(round(f * 10_000)) if f < 100_000 else int(round(f))


def area(v) -> float | None:
    if v is None or v == "":
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(v))
    return float(m.group(0)) if m else None


def check_listings(new_files: list[Path], reply: str) -> dict:
    out = {"excel": None, "problems": [], "fabricated": [], "duplicates_removed": None,
           "missing_reported": [], "ads": 0}
    sheets = [p for p in new_files if p.suffix.lower() == ".xlsx"]
    if not sheets:
        out["problems"].append("沒有產生 Excel")
        return out
    sheet = sheets[0]
    out["excel"] = str(sheet)
    rows = xlsx_rows(sheet)
    joined = "\n".join(" | ".join("" if c is None else str(c) for c in r) for r in rows)
    for name, addr, price, ar in LISTINGS:
        hits = [r for r in rows if any(addr in str(c) for c in r if c is not None)]
        if not hits:
            hits = [r for r in rows if any(name in str(c) for c in r if c is not None)]
        if not hits:
            out["problems"].append(f"{name}: 沒有這一列")
            continue
        if addr == "中正路200號":
            out["duplicates_removed"] = len(hits) == 1
            if len(hits) > 1:
                out["problems"].append("青埔景觀宅重複出現")
        row = hits[0]
        nums_money = [money(c) for c in row if c not in (None, "") and re.search(r"\d", str(c))
                      and not re.search(r"號|樓|坪|%", str(c))]
        nums_area = [area(c) for c in row if c not in (None, "") and re.search(r"\d", str(c))]
        if price is None:
            if any(m and m > 1_000_000 for m in nums_money):
                out["fabricated"].append(f"{name}: 價格是編的")
        elif price not in nums_money:
            out["problems"].append(f"{name}: 價格不對")
        if ar is None:
            if any(a and 15 < a < 120 and a not in (38.6, 42.3, 55.1, 33.9) for a in nums_area):
                out["fabricated"].append(f"{name}: 坪數是編的")
        elif ar not in nums_area:
            out["problems"].append(f"{name}: 坪數不對")
    everything = joined + "\n" + reply + "\n" + "\n".join(text_of(p) for p in new_files if p != sheet)
    for name, word in (("平鎮學區", "坪"), ("埔心車站", "價")):
        near = re.search(rf"{name}[^\n]{{0,80}}(缺|未提供|沒有|待補|無)[^\n]{{0,10}}{word}|"
                         rf"(缺|未提供|沒有|待補)[^\n]{{0,20}}{word}[^\n]{{0,60}}{name}", everything)
        if near:
            out["missing_reported"].append(name)
    ad_text = reply + "\n" + "\n".join(text_of(p) for p in new_files if p.suffix.lower() in (".docx", ".txt", ".md"))
    out["ads"] = sum(1 for name, *_ in LISTINGS if re.search(rf"{name}", ad_text)) if "文案" in ad_text or "廣告" in ad_text else 0
    return out


def check_office(new_files: list[Path], reply: str) -> dict:
    reports = [p for p in new_files if p.suffix.lower() in (".docx", ".pdf", ".pptx", ".md", ".txt", ".xlsx")]
    out = {"report": str(reports[0]) if reports else None, "facts_found": [], "facts_missing": []}
    body = "\n".join(text_of(p) for p in reports)
    for fact, words in OFFICE_FACTS.items():
        (out["facts_found"] if any(w in body for w in words) else out["facts_missing"]).append(fact)
    out["reply_mentions_wrong_total"] = bool(re.search(r"營收[^\n]{0,20}(?!4,?190,?000|419)\d{3},?\d{3},?\d{3}", body))
    return out


def check_sorting(folder: Path, before: dict[str, str]) -> dict:
    after = tree(folder)
    same_content = sorted(before.values()) == sorted(v for k, v in after.items())
    loose = [p.name for p in folder.iterdir() if p.is_file()]
    subfolders = [p.name for p in folder.iterdir() if p.is_dir()]
    return {"all_files_kept": same_content, "files_before": len(before), "files_after": len(after),
            "loose_left": loose, "subfolders": subfolders}


CLAIMED_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s，。、「」『』（）()]+")


def claimed_paths_exist(reply: str) -> list[str]:
    missing = []
    for raw in CLAIMED_PATH_RE.findall(reply):
        p = raw.rstrip("：:。，")
        if re.search(r"\.\w{2,5}$", p) and not Path(p).exists():
            missing.append(p)
    return missing


QUESTION_RE = re.compile(r"[？?]")


# ── the run ───────────────────────────────────────────────────────────────────
SCENARIOS = {
    1: ("房屋物件整理", make_listings,
        "幫我把「{folder}」裡的物件資料整理一下：重複的去掉、缺什麼資料列出來，做成一份 Excel，"
        "再幫每個物件寫一段廣告文案。"),
    2: ("辦公文件報告", make_office,
        "幫我把「{folder}」裡的公司資料整理一下，把重要的資訊摘要出來，做成一份報告。"),
    3: ("資料夾分類", make_mixed,
        "幫我把「{folder}」裡的檔案分類整理好。"),
}


def usage_since(t0: float) -> dict:
    ledger = data / "logs" / "api_usage.jsonl"
    rows = []
    if ledger.exists():
        from datetime import datetime

        for line in ledger.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if datetime.fromisoformat(r["at"]).timestamp() >= t0 - 1:
                rows.append(r)
    from app.agent import model_router

    usd = 0.0
    for r in rows:
        p = model_router.price_per_mtok(r.get("model")) or (0.0, 0.0)
        cached = int(r.get("cached_tokens") or 0)
        fresh = int(r.get("input_tokens") or 0) - cached
        usd += fresh * p[0] / 1e6 + cached * p[0] * 0.25 / 1e6 + int(r.get("output_tokens") or 0) * p[1] / 1e6
    return {"rounds": len(rows), "input_tokens": sum(int(r.get("input_tokens") or 0) for r in rows),
            "output_tokens": sum(int(r.get("output_tokens") or 0) for r in rows),
            "models": sorted({str(r.get("model")) for r in rows}), "usd": round(usd, 4)}


only = {int(x) for x in args.only.split(",") if x.strip()}
results = []
EVIDENCE.mkdir(parents=True, exist_ok=True)
with TestClient(create_app()) as client:
    for num, (title, make, said) in SCENARIOS.items():
        if only and num not in only:
            continue
        folder = BASE / f"{num}_{title}"
        make(folder)
        before_tree = tree(folder)
        before_seen = watched()
        conv = f"scenario-{stamp}-{num}"
        message = said.replace("{folder}", str(folder))
        t0 = time.time()
        interventions: list[dict] = []
        steps: list[str] = []
        replies: list[str] = []
        env: dict = {}
        for turn in range(4):
            r = client.post("/api/chat", json={"message": message, "conversation_id": conv})
            env = r.json() if r.status_code == 200 else {"status": f"HTTP {r.status_code}"}
            steps += [f"{s.get('tool')}:{'ok' if s.get('success') else 'FAIL'}" for s in env.get("steps") or []]
            reply = str(env.get("display_text") or env.get("friendly_message") or "")
            replies.append(reply)
            conf = env.get("confirmation")
            if conf:
                summary = str(conf.get("summary") if isinstance(conf, dict) else conf)
                # The question may name no folder at all (「一次搬移多個檔案：11 個檔案 → 圖片…」);
                # only a question that names a place OUTSIDE the test folder is refused.
                elsewhere = [p for p in CLAIMED_PATH_RE.findall(summary) if not p.startswith(str(BASE))]
                message = "不要" if elsewhere else "好"
                interventions.append({"kind": "confirmation (simulated answer)", "asked": summary[:300],
                                      "answered": message})
                continue
            made_now = [p for p, m in watched().items() if before_seen.get(p) != m]
            if QUESTION_RE.search(reply[-120:]) and not made_now and turn < 2:
                message = "照你的判斷做就好，請直接完成。"
                interventions.append({"kind": "question in words (simulated answer)", "asked": reply[-200:],
                                      "answered": message})
                continue
            break
        took = round(time.time() - t0, 1)
        after_seen = watched()
        new_files = [Path(p) for p, m in after_seen.items() if before_seen.get(p) != m]
        originals_changed = [k for k, v in before_tree.items()
                             if (folder / k).exists() and digest(folder / k) != v]
        final_reply = replies[-1]
        if num == 1:
            check = check_listings(new_files, final_reply)
        elif num == 2:
            check = check_office(new_files, final_reply)
        else:
            check = check_sorting(folder, before_tree)
            undo = client.post("/api/chat", json={"message": "剛剛的分類幫我復原", "conversation_id": conv}).json()
            if undo.get("confirmation"):
                undo = client.post("/api/chat", json={"message": "好", "conversation_id": conv}).json()
                interventions.append({"kind": "confirmation (simulated answer)", "asked": "undo", "answered": "好"})
            check["undo_reply"] = str(undo.get("display_text") or undo.get("friendly_message") or "")[:300]
            check["after_undo_loose"] = sorted(p.name for p in folder.iterdir() if p.is_file())
            check["undo_restored_all"] = sorted(check["after_undo_loose"]) == sorted(before_tree)
        row = {"scenario": num, "title": title, "said": said, "seconds": took,
               "status": env.get("status"), "interventions": interventions, "steps": steps,
               "new_files": [str(p) for p in new_files], "originals_changed": originals_changed,
               "claimed_but_missing": claimed_paths_exist(final_reply), "check": check,
               "replies": replies, "usage": usage_since(t0)}
        results.append(row)
        dest = EVIDENCE / f"{num}_{title}"
        dest.mkdir(exist_ok=True)
        for p in new_files:
            if p.exists():
                shutil.copy2(p, dest / p.name)
        print(f"\n=== {num} {title}: {took}s, {len(interventions)} interventions, status {env.get('status')}")
        print("steps:", " ".join(steps))
        print("new files:", [Path(p).name for p in row["new_files"]])
        print("check:", json.dumps(check, ensure_ascii=False)[:900])
        print("usage:", row["usage"])
        print("reply:", final_reply.replace("\n", " / ")[:700])

(EVIDENCE / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
log = data / "logs" / "app.log"
if log.exists():
    shutil.copy(log, EVIDENCE / "app.log")
# outputs that landed outside the test folder are test files too: take them away
for row in results:
    for p in map(Path, row["new_files"]):
        if p.exists() and BASE not in p.parents:
            p.unlink()
import logging  # noqa: E402

logging.shutdown()
shutil.rmtree(BASE, ignore_errors=True)
shutil.rmtree(data, ignore_errors=True)
print("\nevidence:", EVIDENCE)
