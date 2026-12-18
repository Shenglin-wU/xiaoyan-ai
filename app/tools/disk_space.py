"""disk_space: where this computer's space went, and taking back what is safe to.

Owner, 2026-11-15: 「電腦空間不夠、變慢」 - what ordinary people meet and cannot sort out
themselves. `scan` reads only; `clean` asks first (safety `disk_clean`, the question names
each kind and its size) and reads back what was freed. See app/system/disk_space.py.
"""
from __future__ import annotations

from app.system import disk_space as ds
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _cancelled():
    try:
        from app.agent import cancellation

        return cancellation.active_cancelled
    except Exception:  # noqa: BLE001
        return None


def _scan_summary(r: dict) -> str:
    lines = []
    low = []
    for d in r.get("drives") or []:
        lines.append(f"{d['drive']} 槽還有 {ds.human(d['free'])}（共 {ds.human(d['total'])}，剩 {d['free_percent']}%）")
        if d["free_percent"] < 10:
            low.append(d["drive"])
    found = []
    for p in r.get("places") or []:
        if p["bytes"] < 50 * 1024 * 1024 and p["kind"] != "recycle_bin":
            continue
        size = ("至少 " if not p.get("complete", True) else "") + ds.human(p["bytes"])
        found.append(f"{ds.NAMES[p['kind']]} {size}：{p['how']}")
    text = "；".join(lines) + "。"
    if found:
        text += "可以清出空間的地方：" + "；".join(found) + "。"
    total = r.get("cleanable_bytes") or 0
    if total:
        text += f"不動到你自己的檔案，現在就能清出約 {ds.human(total)}。"
    big = r.get("big_files") or []
    if big:
        text += ("你自己資料夾裡最大的檔案（只列出來，不會自動刪）：" + "；".join(
            f"{b['path']}（{ds.human(b['bytes'])}，{b['modified']}）" for b in big[:6]) + "。")
    if low:
        text += (f"{'、'.join(low)} 槽快滿了；那裡的東西多半是使用者自己的，用 file_get_info 看那個槽或資料夾，"
                 "會列出最大的子資料夾，再告訴使用者哪些可以搬走或刪。")
    text += ("回覆時用一般人聽得懂的話說哪裡佔空間、哪些可以安全清掉，問他要清哪幾項；他說好就用 action=clean 並把那幾項放進 "
             "kinds，系統會再跟他確認一次，你不要自己再用文字問一次。")
    return text


def _run(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "scan").lower()
    if action == "clean":
        kinds = [k for k in (payload.get("kinds") or []) if k in ds.KINDS]
        if not kinds:
            return results.fail("missing_argument", "要說清哪幾項（kinds）：" + "、".join(ds.KINDS) + "。")
        before = {d["drive"]: d["free"] for d in ds.drives()}
        done = ds.clean(kinds, _cancelled())
        after = {d["drive"]: d["free"] for d in ds.drives()}
        gained = sum(max(0, after.get(k, 0) - v) for k, v in before.items())
        freed = sum(int(v.get("freed") or 0) for v in done.values())
        parts = []
        for kind, got in done.items():
            words = f"{ds.NAMES[kind]}清出 {ds.human(got.get('freed'))}"
            if got.get("to_recycle_bin"):
                words += "（在資源回收筒，要救回還來得及）"
            if got.get("skipped"):
                words += f"，有 {got['skipped']} 個正在被程式使用，先留著"
            if got.get("left_open"):
                words += "，" + "、".join(got["left_open"]) + " 還開著所以沒清"
            parts.append(words)
        text = "；".join(parts) + f"。總共清出約 {ds.human(freed)}"
        text += f"，硬碟剩餘空間多了 {ds.human(gained)}。" if gained else "。"
        verified = freed > 0 or gained > 0
        return results.ok(text, {"cleaned": done, "freed_bytes": freed, "free_gained_bytes": gained},
                          executed=True, verified=verified,
                          verification_evidence=[f"free_space_after:{gained}"] if verified else [])
    r = ds.scan(_cancelled())
    return results.ok(_scan_summary(r), r, executed=True, verified=True,
                      verification_evidence=[f"drives:{len(r.get('drives') or [])}", f"seconds:{r.get('seconds')}"])


def _map(args: dict) -> dict:
    kinds = args.get("kinds")
    if isinstance(kinds, str):
        kinds = [kinds]
    return {"action": args.get("action") or "scan", "kinds": list(kinds or [])}


def change_summary(params: dict) -> str:
    return ds.summary_of(list((params or {}).get("kinds") or []))


register(ToolSpec(
    name="disk_space", capability_category="system",
    description=("電腦空間不夠、硬碟快滿、想清理電腦時用。action=scan（只看不改）：每個磁碟還剩多少、暫存檔、資源回收筒、"
                 "下載資料夾的舊安裝檔、瀏覽器快取、小言自己的快取、Windows 更新檔各佔多少，和使用者資料夾裡最大的檔案。"
                 "action=clean 把使用者同意的那幾項（kinds）清掉，系統會先問他一次，做完讀回清出多少。"
                 "使用者自己的檔案（照片、文件、影片）不在 clean 裡；大檔案只列出來給他決定。"
                 "使用者說電腦變慢時，先用 system_check（performance）看記憶體與處理器、startup_apps list 看開機程式，"
                 "再用這個看空間，三個一起看完再一次說清楚原因和建議。"),
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": ["scan", "clean"]},
        "kinds": {"type": "array", "items": {"type": "string", "enum": list(ds.KINDS)},
                  "description": ("action=clean 時要清的項目：temp=暫存檔、recycle_bin=清空資源回收筒、installers=下載資料夾"
                                  "裡 30 天以前的安裝檔（移到資源回收筒）、browser_cache=瀏覽器快取（瀏覽器要先關掉）、"
                                  "xiaoyan_cache=小言自己的快取")}}},
    handler=_run, capability=lambda: True, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
