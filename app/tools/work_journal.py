"""work_journal: what was done, sorted by lane; the lanes themselves; filing the files.

Over app/agent/work_journal.py. Looking and changing a lane run; filing moves files and
is asked first (safety `work_filing`), and 復原 puts them back.
"""

from __future__ import annotations

import datetime as dt
import os

from app.agent import work_journal as journal
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

ACTIONS = ("list", "lanes", "set_lane", "file")
_PERIOD_WORDS = {"today": "今天", "yesterday": "昨天", "week": "這週", "last_week": "上週",
                 "month": "這個月", "last_month": "上個月", "all": "全部"}
_REASONS = {"no_name": "要說是哪一類。", "not_found": "沒有這一類。", "too_many": f"最多 {journal.MAX_LANES} 類。",
            "name_taken": "已經有同名的類別了。", "keep_default": f"「{journal.DEFAULT_LANE}」是沒歸到別類的工作放的地方，不能刪或改名。"}


def _available() -> bool:
    return True


def _when(at: float) -> str:
    return dt.datetime.fromtimestamp(at).strftime("%m/%d %H:%M")


def _list(p: dict) -> ToolResult:
    items = journal.entries(p["period"], p["lane"])
    span = _PERIOD_WORDS.get(p["period"], "這週") + (f"「{p['lane']}」類" if p["lane"] else "")
    if not items:
        return results.ok(f"{span}沒有記到做完的工作。", {"entries": [], "tally": {}}, verified=True)
    counts = journal.tally(items)
    head = f"{span}做了 {len(items)} 件：" + "、".join(f"{k} {v} 件" for k, v in counts.items())
    lines = []
    for e in items[-30:]:
        files = "（" + "、".join(os.path.basename(f) for f in e.get("files") or []) + "）" if e.get("files") else ""
        mark = "" if e.get("outcome") == "done" else "，沒做完"
        lines.append(f"{_when(e['at'])} [{e.get('lane')}] {e.get('request')}{files}{mark}")
    more = f"\n（只列最近 30 件）" if len(items) > 30 else ""
    return results.ok(head + "\n" + "\n".join(lines) + more,
                      {"tally": counts, "count": len(items), "answer_text": head}, verified=True)


def _lanes(_p: dict) -> ToolResult:
    lines = []
    for lane in journal.lanes():
        words = "、".join(lane.get("words") or []) or "（沒歸到別類的都放這裡）"
        how = f"；做法：{lane['how']}" if lane.get("how") else ""
        lines.append(f"・{lane['name']}：{words}{how}")
    return results.ok("工作分成這幾類（照順序比對要求裡的字）：\n" + "\n".join(lines),
                      {"lanes": journal.lanes()}, verified=True)


def _set_lane(p: dict) -> ToolResult:
    r = journal.set_lane(p["name"], words=p.get("words"), how=p.get("how"), rename_to=p.get("rename_to") or "",
                         remove=bool(p.get("remove")))
    if not r.get("ok"):
        return results.fail(r.get("reason", "failed"), _REASONS.get(r.get("reason", ""), "沒有改成功。"))
    after = {lane["name"]: lane for lane in journal.lanes()}
    name = journal._clean_name(p.get("rename_to") or p["name"])
    if p.get("remove"):
        ok = name not in after
        said = f"已拿掉「{name}」這一類。"
    else:
        ok = name in after
        lane = after.get(name) or {}
        said = (f"「{name}」這一類設好了：" + ("、".join(lane.get("words") or []) or "沒有比對字")
                + (f"；做法：{lane['how']}" if lane.get("how") else ""))
    if not ok:
        return results.fail("verification_failed", "類別沒有存成功。")
    return results.ok(said, {"lanes": list(after.values())}, executed=True, verified=True,
                      verification_evidence=["read_back"])


def _file(p: dict) -> ToolResult:
    r = journal.file_away(p["period"], p["lane"])
    moved, failed = r["moved"], r["failed"]
    if not moved and not failed:
        return results.ok(f"{_PERIOD_WORDS.get(p['period'], '')}沒有需要歸檔的檔案（都已經歸好、或已經不在原處）。",
                          {"moved": 0}, verified=True)
    lanes: dict[str, int] = {}
    for _, target in moved:
        lane = os.path.basename(os.path.dirname(os.path.dirname(target)))
        lanes[lane] = lanes.get(lane, 0) + 1
    said = (f"已歸檔 {len(moved)} 個檔案到「{r['root']}」：" + "、".join(f"{k} {v} 個" for k, v in lanes.items())
            + "。說「復原」可以放回原處。")
    if failed:
        said += f"另外 {len(failed)} 個沒搬成（可能正被開著）。"
    return results.ok(said, {"moved": len(moved), "failed": len(failed), "root": r["root"]},
                      executed=bool(moved), verified=bool(moved) and not failed,
                      verification_evidence=["moved_files_present"] if moved else [])


def _run(payload: dict) -> ToolResult:
    return {"list": _list, "lanes": _lanes, "set_lane": _set_lane, "file": _file}[payload["action"]](payload)


def _map(args: dict) -> dict:
    action = str(args.get("action") or "list").strip().lower()
    period = str(args.get("period") or ("month" if action == "file" else "week")).strip().lower()
    words = args.get("words")
    if isinstance(words, str):
        words = [w for w in words.replace("，", "、").replace(",", "、").split("、")]
    return {"action": action if action in ACTIONS else "list",
            "period": period if period in _PERIOD_WORDS else "week",
            "lane": str(args.get("lane") or "").strip(),
            "name": str(args.get("name") or args.get("lane") or "").strip(),
            "words": words if isinstance(words, list) else None,
            "how": args.get("how") if isinstance(args.get("how"), str) else None,
            "rename_to": str(args.get("rename_to") or "").strip(),
            "remove": bool(args.get("remove"))}


def filing_summary(params: dict) -> str:
    """The one question before filing: how many files, from when, to where."""
    p = _map(params or {})
    pairs = journal.plan_filing(p["period"], p["lane"])
    span = _PERIOD_WORDS.get(p["period"], "") + (f"「{p['lane']}」類" if p["lane"] else "")
    return (f"把{span}小言做的 {len(pairs)} 個檔案，照類別和月份搬到「{journal.archive_root()}」"
            "（之後說「復原」可以放回原處）")


register(ToolSpec(
    name="work_journal", capability_category="query",
    description=("小言做過的工作紀錄，按類別（路徑）歸類。每件做完的事會自動記下：時間、要求、類別、做出的檔案。"
                 "action=list：列出某段期間（period：today / yesterday / week / last_week / month / last_month / all）"
                 "做了什麼，可用 lane 只看某一類；回答「這週幫我做了哪些事」「上個月財務的工作有哪些」。"
                 "action=lanes：看有哪些類別。action=set_lane：新增或修改一類（name、words＝要求裡出現哪些字就算這類、"
                 "how＝這類工作主人要的做法，例如「先給我看再發」；rename_to 改名；remove=true 拿掉）。"
                 "action=file：把某段期間小言做出的檔案照「類別／月份」歸檔到同一個資料夾（會先問，可以復原）。"),
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": list(ACTIONS), "description": "預設 list"},
        "period": {"type": "string", "enum": list(_PERIOD_WORDS), "description": "期間；list 預設 week、file 預設 month"},
        "lane": {"type": "string", "description": "只看／只歸檔這一類"},
        "name": {"type": "string", "description": "set_lane：類別名稱"},
        "words": {"type": "array", "items": {"type": "string"}, "description": "set_lane：比對用的字"},
        "how": {"type": "string", "description": "set_lane：這類工作的做法"},
        "rename_to": {"type": "string", "description": "set_lane：改成的新名字"},
        "remove": {"type": "boolean", "description": "set_lane：拿掉這一類"}}},
    handler=_run, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="files",
))
