"""security_scan / security_check - 小言 as the computer's security butler.

Owner, 2026-11-03, after some passwords leaked: 「小言可以加上防毒功能嗎?」 → 「1-5都做」.
小言 does not pretend to be an antivirus engine. `security_scan` drives Windows' own
Defender (app/system/defender.py: a file / folder / quick / full scan, what it caught);
`security_check` looks for what a virus scan never reports - extensions that can read
every page, programs lending the connection out, bundled software, odd startup entries,
a stale Windows (app/system/security_audit.py). Both only read; removing anything goes
through the ordinary tools, which ask first.
"""

from __future__ import annotations

from pathlib import Path

from app.agent import progress_bus
from app.system import defender
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

WAIT_IN_TURN_S = 45.0


def _available() -> bool:
    return defender.available()


def _tell_when_done(kind: str, where: str):
    """A scan that outlived its turn says how it ended: a notice, and aloud when 小言 may speak."""
    from app.agent import cancellation

    conversation_id = cancellation.active() or ""

    def done(job: dict) -> None:
        r = job.get("result") or {}
        what = {"quick": "快速掃毒", "full": "完整掃毒"}.get(kind, f"掃描「{where}」")
        if not r.get("ok"):
            title, body = f"{what}沒有完成", f"{what}沒有完成（{_why(r)}）。"
        elif r.get("threats"):
            title = f"{what}發現 {r['threats']} 個威脅"
            body = (f"{what}完成，發現 {r['threats']} 個威脅，Windows 防毒已經處理（隔離）。"
                    "跟我說「最近抓到什麼病毒」可以看是哪些檔案。")
        else:
            title, body = f"{what}完成", f"{what}完成，沒有發現病毒。"
        try:
            from app.runtime import notifications

            notifications.add("security", title, body, conversation_id=conversation_id)
        except Exception:  # noqa: BLE001
            pass
        try:
            from app.orb import voice_out
            from app.voice import runtime as voice_runtime

            if voice_runtime.server_may_speak():
                voice_runtime.wait_until_owner_is_quiet()
                voice_out.speak(body, after_current=True)
        except Exception:  # noqa: BLE001 - the notice stands even when nothing speaks
            pass
    return done


_WHY = {"defender_off": "Windows 防毒沒有開，或另一套防毒正在接管",
        "defender_missing": "這台電腦找不到 Windows 防毒（Defender）",
        "not_found": "找不到這個檔案或資料夾", "timeout": "掃太久，先停下來了"}


def _why(r: dict) -> str:
    return _WHY.get(str(r.get("reason") or ""), "Windows 防毒沒有回報結果")


def _status_line(st: dict) -> str:
    """Who protects this computer right now, in one sentence."""
    on = st.get("others_on") or []
    if not st.get("ok"):
        return ("這台電腦是「" + "、".join(on) + "」在保護，Windows 自己的防毒關著。" if on else
                "Windows 防毒的狀態讀不到。")
    text = (f"Windows 防毒：即時保護{'開著' if st['realtime'] else '沒開'}，病毒資料庫 {st['signatures'] or '不明'} 更新，"
            f"上次掃毒 {st['last_scan'] or '不明'}。")
    if on:
        text += "另外裝了：" + "、".join(on) + "（運作中）。"
    off = [n for n in st.get("others") or [] if n not in on]
    if off:
        text += "另外裝了：" + "、".join(off) + "（沒有在運作）。"
    return text


def _scan(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "quick")
    if action == "status":
        st = defender.status()
        if not st.get("ok") and not st.get("others"):
            return results.fail("defender_unreadable", "讀不到 Windows 防毒的狀態。")
        issues = defender.problems(st)
        text = _status_line(st)
        text += ("要注意：" + "；".join(issues) + "。") if issues else "沒有問題。"
        return results.ok(text, {"status": st, "problems": issues}, executed=True, verified=True,
                          verification_evidence=["defender_status"])
    if action == "update":
        before = defender.status()
        if defender.protected_by_another(before) and not (before.get("ok") and before.get("enabled")):
            return results.fail("defender_off", "這台電腦是「" + "、".join(before.get("others_on") or []) +
                                "」在保護，病毒資料庫要在它自己的視窗裡更新；Windows 防毒現在是關著的。")
        progress_bus.report("正在更新病毒資料庫…")
        got = defender.update_signatures()
        if not got.get("ok"):
            return results.fail(str(got.get("reason") or "update_failed"),
                                "病毒資料庫沒有更新成功（常見的是網路不通，或 Windows 防毒沒有開）。"
                                "可以到「Windows 安全性」的「病毒與威脅防護」按「檢查更新」。")
        after = defender.status()
        when = after.get("signatures") if after.get("ok") else ""
        age = after.get("signature_days") if after.get("ok") else None
        current = bool(when) and age is not None and age <= 1
        if current:
            said = f"病毒資料庫已經是最新的了（{when} 的版本）。"
        elif when and age is not None:
            # Defender said it finished, and the database it reports is still an old one:
            # 「已經是最新的了」 was said of a database five days old.
            said = (f"Windows 防毒說更新做完了，但它回報的病毒資料庫還是 {when} 的版本（{age} 天前）。"
                    "可以到「Windows 安全性」的「病毒與威脅防護」按「檢查更新」再確認一次。")
        else:
            said = "Windows 防毒說更新做完了，但我讀不到現在的病毒資料庫是哪一天的。"
        return results.ok(said, {"signatures": when, "seconds": got.get("seconds")}, executed=True,
                          verified=current,
                          verification_evidence=[f"signatures:{when}"] if current else [])
    if action == "history":
        days = int(payload.get("days") or 90)
        found = defender.threats(days=days)
        if not found:
            return results.ok(f"最近 {days} 天 Windows 防毒沒有抓到任何威脅。", {"threats": []},
                              executed=True, verified=True, verification_evidence=["threat_history"])
        lines = []
        for t in found[:8]:
            where = Path(t["files"][0].replace("\\Device\\", "")).name if t["files"] else "不明的位置"
            note = []
            if t["guessed"]:
                note.append("「!ml」是 Defender 用 AI 推測的，沒有簽章的安裝檔常被這樣誤判")
            if t["in_backup"]:
                note.append("在系統還原的備份裡，沒有被執行")
            lines.append(f"・{t['when']} {t['name']}：{where}（{t['status']}）" + (f"；{'，'.join(note)}" if note else ""))
        return results.ok(f"最近 {days} 天 Windows 防毒抓到 {len(found)} 筆：\n" + "\n".join(lines),
                          {"threats": found}, executed=True, verified=True,
                          verification_evidence=[f"threats:{len(found)}"])
    if action in ("path", "file", "folder"):
        path = str(payload.get("path") or "").strip()
        if not path:
            return results.fail("missing_path", "要掃哪個檔案或資料夾？給我完整路徑。")
        kind, where = "path", path
    elif action in ("quick", "full"):
        kind, where = action, ""
    else:
        return results.fail("unknown_action", "掃毒可以做：quick（快速）、full（完整）、path（指定檔案或資料夾）、"
                            "history（抓過什麼）、status（防毒狀態）、update（更新病毒資料庫）。")
    label = {"quick": "快速掃毒", "full": "完整掃毒"}.get(kind, f"掃描「{Path(where).name or where}」")
    state = {"in_turn": True}
    tell = _tell_when_done(kind, Path(where).name or where)

    def on_done(job: dict) -> None:
        if not state["in_turn"]:
            tell(job)

    job = defender.start_scan(kind, where, on_done=on_done)
    if not job.get("ok"):
        return results.fail(str(job.get("reason") or "scan_failed"), f"沒辦法掃毒：{_why(job)}。")
    wait = 5.0 if kind == "full" else WAIT_IN_TURN_S       # a full scan takes an hour or more
    waited = 0.0
    progress_bus.report(f"{label}中…")
    while waited < wait and not job["done"].is_set():
        job["done"].wait(1.0)
        waited += 1.0
        if waited % 10 == 0:
            progress_bus.report(f"{label}中…（{int(waited)} 秒）")
    state["in_turn"] = False
    if not job["done"].is_set():
        return ToolResult(success=True, executed=True, verified=False,
                          summary=(f"{label}已經在背景進行（{'通常要一兩個小時' if kind == 'full' else '通常要幾分鐘'}），"
                                   "還沒掃完，不要說已經掃完或沒有病毒；跟使用者說掃完小言會通知他，這段時間可以照常用電腦。"),
                          data={"scanning": True, "kind": kind})
    r = job["result"] or {}
    if not r.get("ok"):
        return results.fail(str(r.get("reason") or "scan_failed"), f"{label}沒有完成：{_why(r)}。",
                            data={"detail": r.get("detail", "")})
    if r["threats"]:
        return ToolResult(success=True, executed=True, verified=True,
                          summary=(f"{label}完成：發現 {r['threats']} 個威脅，Windows 防毒已經處理（隔離）。"
                                   "可以用 history 看是哪些檔案。"),
                          data={"threats": r["threats"], "seconds": r["seconds"]},
                          verification_evidence=[f"defender_threats:{r['threats']}"])
    return results.ok(f"{label}完成，沒有發現病毒（{r['seconds']} 秒）。", {"threats": 0, "seconds": r["seconds"]},
                      executed=True, verified=True, verification_evidence=["defender_clean"])


def _check(payload: dict) -> ToolResult:
    from app.system import security_audit

    progress_bus.report("正在做安全檢查…")
    found = security_audit.check()
    lines, worry = [], 0
    st = found.get("defender") or {}
    issues = defender.problems(st) if isinstance(st, dict) else ["讀不到 Windows 防毒的狀態"]
    if issues:
        lines.append("防毒：" + "；".join(issues))
    elif isinstance(st, dict) and defender.protected_by_another(st) and not (st.get("ok") and st.get("realtime")):
        lines.append("防毒：由「" + "、".join(st.get("others_on") or st.get("others") or []) + "」保護中")
    else:
        age = st.get("signature_days")
        lines.append(f"防毒：Windows 防毒開著，病毒資料庫{'今天' if not age else f'{age} 天前'}更新，"
                     f"上次掃毒 {st.get('last_scan') or '不明'}")
    worry += len(issues)
    threats = found.get("threats") if isinstance(found.get("threats"), list) else []
    if threats:
        lines.append(f"最近 30 天防毒抓到 {len(threats)} 筆：" + "；".join(f"{t['name']}（{t['status']}）" for t in threats[:3]))
    relays = found.get("relays") if isinstance(found.get("relays"), list) else []
    if relays:
        worry += len(relays)
        lines.append("會把網路借給別人用的程式（建議移除，可能被拿去當跳板）：" +
                     "；".join(f"{r['name']}（{'、'.join(r['where'])}{'：' + r['detail'] if r.get('detail') else ''}）"
                              for r in relays))
    exts = found.get("extensions") if isinstance(found.get("extensions"), list) else []
    broad = [e for e in exts if e["every_site"] and e.get("enabled", True)]
    if broad:
        worry += len(broad)
        lines.append("能讀你開的每一個網頁的瀏覽器外掛（看得到你在網頁上打的字，包括密碼；不常用的建議移除）：" +
                     "；".join(f"{e['name']}（{e['browser']}，{e['installed']} 安裝{'，非官方商店' if not e['from_store'] else ''}）"
                              for e in broad))
    off = [e for e in exts if e["every_site"] and not e.get("enabled", True)]
    if off:
        lines.append("已停用但還在的外掛：" + "、".join(e["name"] for e in off))
    bundled = found.get("bundled") if isinstance(found.get("bundled"), list) else []
    if bundled:
        worry += len(bundled)
        lines.append("常跟別的軟體綁在一起裝進來的程式（不是病毒，但多半不是你自己選的）：" +
                     "、".join(b["name"] for b in bundled))
    if found.get("proxy"):
        worry += 1
        lines.append(f"網路被設成經過代理伺服器：{found['proxy']}（不是你自己設的話要注意）")
    odd = found.get("startup") if isinstance(found.get("startup"), list) else []
    if odd:
        worry += len(odd)
        lines.append("可疑的開機自動執行：" + "、".join(f"{e['name']}（{e['command'][:80]}）" for e in odd))
    days = found.get("update_days")
    if isinstance(days, int) and days > 45:
        worry += 1
        lines.append(f"Windows 已經 {days} 天沒有安裝更新")
    elif isinstance(days, int):
        lines.append(f"Windows 更新：{days} 天前有安裝")
    head = (f"安全檢查完成，有 {worry} 件要注意：" if worry else "安全檢查完成，沒有發現要擔心的地方：")
    tail = ("\n要移除哪些，跟使用者確認後再做：程式用 app_uninstall（會先問），"
            "AppData 裡剩下的跳板程式資料夾用 file_move_to_recycle_bin（會先問，可從回收筒還原），開機項目用 startup_apps，"
            "外掛請打開瀏覽器的擴充功能頁（chrome://extensions）處理。不要說電腦一定安全。")
    return results.ok(head + "\n・" + "\n・".join(lines) + tail, {"found": found, "concerns": worry},
                      executed=True, verified=True, verification_evidence=[f"concerns:{worry}"])


def _map_scan(args: dict) -> dict:
    return {"action": str(args.get("action") or "quick"), "path": str(args.get("path") or ""),
            "days": args.get("days")}


register(ToolSpec(
    name="security_scan",
    description=("掃毒（用 Windows 內建的防毒 Defender）：quick 快速掃描（幾分鐘）、full 完整掃描（一兩個小時，在背景跑）、"
                 "path 掃指定的檔案或資料夾（例如下載資料夾、剛下載的檔案）、history 最近抓到過什麼、status 防毒有沒有開、"
                 "update 馬上更新病毒資料庫（平常 Windows 每天自己更新，小言每天也會檢查，過期就自動補）。"
                 "找到的威脅由 Windows 防毒自己隔離。使用者說「幫我掃毒」「這個檔案有沒有毒」「最近有中毒嗎」「更新病毒碼」用這個。"),
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": ["quick", "full", "path", "history", "status", "update"]},
        "path": {"type": "string", "description": "action=path 時：要掃的檔案或資料夾完整路徑"},
        "days": {"type": "integer", "description": "action=history 時：看最近幾天（預設 90）"}}},
    handler=_scan, capability=_available, payload_mapper=_map_scan,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    capability_category="system",
))

register(ToolSpec(
    name="security_check",
    description=("電腦安全檢查（只看不改）：防毒有沒有開、最近抓到的威脅、能讀所有網頁的瀏覽器外掛、偷偷把網路借給別人用的程式"
                 "（像 Bright Data / luminati）、跟別的軟體綁著裝進來的程式、代理伺服器設定、可疑的開機項目、Windows 多久沒更新。"
                 "使用者說「幫我做安全檢查」「密碼外洩了」「電腦是不是被駭」「有沒有怪東西」用這個；列出後由使用者決定要移除哪些。"),
    parameters_schema={"type": "object", "properties": {}},
    handler=_check, capability=_available, payload_mapper=lambda a: {},
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
    capability_category="system",
))
