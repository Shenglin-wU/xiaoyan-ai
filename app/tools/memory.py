"""memory_update — let the brain actually keep, correct and forget what it is told.

Asked 「不對，她生日是 3 月 15 日」, the model answered 「已幫您更正為 3 月 15 日」 and the
memory still said 3 月 14 日 - the next question got the old date. The brain had no way
to change long-term memory at all, so every 「記住了／已更正」 it said on its own was a
claim with nothing behind it. This is that way: remember a fact, replace the one that
was wrong, forget one. Secrets are refused exactly as the deterministic path refuses
them, and every write is read back before it is reported.
"""

from __future__ import annotations

from app.agent import user_memory
from app.db import database
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_ACTIONS = ("remember", "replace", "forget")


def _available() -> bool:
    return True


def _squash(text: str) -> str:
    # 「3 月 14 日」 and a stored 「3月14日」 are the same words.
    return "".join(str(text or "").split()).lower()


def _matching(fragment: str) -> list[dict]:
    needle = _squash(fragment)
    if not needle:
        return []
    return [m for m in database.list_user_memories() if needle in _squash(m.get("value"))]


def _key_for(text: str) -> str:
    """The first 32 characters were the key, so a different fact that began the same
    way overwrote the old one."""
    import hashlib

    return user_memory._slug(text)[:24] + "_" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


def _update(payload: dict) -> ToolResult:
    """One call is one change: ONE version before it. A correction is a delete and a write,
    and each kept a version of its own - 「還原記憶」 then went back to the moment between
    them, with the old value gone and the new one not yet there."""
    from app.agent import memory_versions

    memory_versions.snapshot("before_change")
    with memory_versions.bulk():
        return _do_update(payload)


def _do_update(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "")
    text = str(payload.get("text") or "").strip()
    old = str(payload.get("old") or "").strip()
    if action not in _ACTIONS:
        return results.fail("unknown_memory_action", "要記住、更正還是忘記？")
    if action in ("remember", "replace") and not text:
        return results.fail("nothing_to_remember", "要記住什麼內容？")
    if text and (user_memory._looks_secret(text)):
        return results.fail("secret_refused",
                            "密碼、驗證碼、卡號這類資料我不會保存；請放在密碼管理員。")

    if action == "forget":
        target = old or text
        found = _matching(target)
        if not found:
            return results.fail("memory_not_found", f"記憶裡沒有提到「{target}」的內容。")
        for m in found:
            database.delete_user_memory(m["id"])
        verified = not _matching(target)
        return results.ok(f"已經忘記 {len(found)} 筆提到「{target}」的記憶。",
                          {"removed": len(found)}, executed=True, verified=verified,
                          verification_evidence=["memory_reread"] if verified else ["still_present"])

    replaced = 0
    if action == "replace":
        found = _matching(old)
        if not found:
            return results.fail("memory_not_found",
                                f"記憶裡找不到「{old}」這筆，沒有東西可以更正；要我直接記下新的嗎？")
        if len(found) > 1:
            # 「生日」 matched Mom's AND the wife's birthday, and both were deleted to make
            # room for one fact. Which one is meant is asked, nothing is removed.
            names = [str(m.get("value") or "") for m in found[:5]]
            return results.fail("memory_ambiguous",
                                f"有 {len(found)} 筆都提到「{old}」：" + "；".join(names)
                                + "。用更完整的字句指出要改哪一筆。",
                                data={"candidates": names})
        from app.agent import memory_history

        for m in found:
            # Kept as 「old → new」, not as forgotten: 「我以前說的是幾號？」 can be answered.
            memory_history.note_change(m.get("kind", ""), m.get("key", ""), m.get("value", ""), text,
                                       why="corrected")
            database.delete_user_memory(m["id"], record=False)
        replaced = len(found)
    database.upsert_user_memory(user_memory.FACT, _key_for(text), text,
                                confidence=0.9, source="stated")
    kept = any(str(m.get("value") or "") == text for m in database.list_user_memories())
    gone = not _matching(old) if action == "replace" else True
    verified = kept and gone
    summary = (f"已更正：原本的 {replaced} 筆換成「{text}」。" if action == "replace"
               else f"已記住：「{text}」。")
    return results.ok(summary, {"text": text, "replaced": replaced}, executed=True,
                      verified=verified,
                      verification_evidence=["memory_reread"] if verified else ["write_not_seen"])


def _m_update(args: dict) -> dict:
    return {"action": str(args.get("action") or ""), "text": str(args.get("text") or ""),
            "old": str(args.get("old") or "")}


register(ToolSpec(
    name="memory_update", capability_category="system",
    description=("真的寫入小言的長期記憶。使用者要你記住一件事、糾正你記錯的內容、或叫你忘記時用這個，"
                 "不要只在嘴上說「記住了／已更正」。action=remember 記住 text；action=replace 把含 old 的"
                 "那筆換成 text（例：old=「3 月 14 日」、text=「我老婆的生日是 3 月 15 日」）；action=forget "
                 "忘記含 old 的內容。密碼、卡號、驗證碼一律不記。"),
    parameters_schema={"type": "object", "required": ["action"], "properties": {
        "action": {"type": "string", "enum": list(_ACTIONS)},
        "text": {"type": "string", "description": "要記住的完整一句話（remember / replace）"},
        "old": {"type": "string", "description": "要更正或忘記的那筆記憶裡的一段文字（replace / forget）"}}},
    handler=_update, capability=_available, payload_mapper=_m_update,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))


# ---------------------------------------------------------------------------------
# memory_versions: tidy what is remembered, list its versions, go back to one.
# ---------------------------------------------------------------------------------
_VERSION_ACTIONS = ("tidy", "list", "restore")


def _changes(diff: dict) -> list[str]:
    lines = [f"・記回來：「{v}」" for v in (diff.get("back") or [])[:8]]
    lines += [f"・不再記：「{v}」" for v in (diff.get("gone") or [])[:8]]
    lines += [f"・「{now}」改回「{then}」" for now, then in (diff.get("changed") or [])[:8]]
    return lines


def _versions(payload: dict) -> ToolResult:
    from app.agent import memory_tidy, memory_versions

    action = str(payload.get("action") or "")
    if action not in _VERSION_ACTIONS:
        return results.fail("unknown_memory_action", "要整理記憶、看有哪些版本，還是還原到之前的版本？")

    if action == "tidy":
        try:
            from app.agent import progress_bus

            progress_bus.report("正在一筆一筆看記憶裡有沒有重複或過時的")
        except Exception:  # noqa: BLE001 - progress is a courtesy
            pass
        before = memory_versions._fingerprint(memory_versions.current_rows())
        result = memory_tidy.tidy()
        if result.get("reason") == "could_not_keep_a_version":
            return results.fail("version_not_kept", "整理前的版本存不下來，所以我沒有動任何一筆記憶。")
        after = memory_versions._fingerprint(memory_versions.current_rows())
        changed = bool(result["merged"] or result["removed"])
        summary = memory_tidy.describe(result)
        if not result.get("asked"):
            summary += "\n（這次連不上 AI，只合併了字面完全相同的；晚點再說一次「整理記憶」我會再看一遍。）"
        return results.ok(summary, {"merged": result["merged"], "removed": result["removed"],
                                    "doubts": result["doubts"], "version": result.get("version"),
                                    "answer_text": summary},
                          executed=True, verified=(after != before) == changed,
                          verification_evidence=["memory_reread", f"merged:{len(result['merged'])}",
                                                 f"removed:{len(result['removed'])}"])

    if action == "list":
        found = memory_versions.versions()
        if not found:
            summary = "還沒有留下任何記憶版本。之後每次記憶有變動前，我都會先留一版。"
            return results.ok(summary, {"versions": [], "answer_text": summary}, executed=True, verified=True,
                              verification_evidence=["versions_read:0"])
        lines = [f"{n}. {v['when']}（{v['reason']}，{v['count']} 筆）" + ("　← 和現在一樣" if v["same_as_now"] else "")
                 for n, v in enumerate(found[:12], 1)]
        summary = (f"記憶留了 {len(found)} 個版本，最近的：\n" + "\n".join(lines)
                   + "\n說「還原記憶」回到上一個不一樣的版本，或說要回到哪一天。")
        return results.ok(summary, {"versions": found[:12], "answer_text": summary}, executed=True, verified=True,
                          verification_evidence=[f"versions_read:{len(found)}"])

    version = str(payload.get("version") or "").strip()
    days_ago = payload.get("days_ago")
    try:
        days_ago = int(days_ago) if days_ago not in (None, "") else None
    except (TypeError, ValueError):
        days_ago = None
    target = memory_versions.pick(version=version, days_ago=days_ago)
    if target is None:
        why = ("找不到那個版本。" if version else "那一天之前沒有留下版本。" if days_ago is not None
               else "目前的記憶和留下的版本都一樣，沒有可以還原的。")
        return results.fail("version_not_found", why + "說「記憶有哪些版本」我列給你看。")
    done = memory_versions.restore(str(target.get("id")))
    if not done.get("ok"):
        return results.fail(str(done.get("reason") or "restore_failed"),
                            "還原沒有完成，記憶維持原樣。" if done.get("reason") != "restore_not_verified"
                            else "還原後讀回來的內容對不上；說「還原記憶」可以回到還原前。")
    when = done["version"]["when"]
    if done.get("unchanged"):
        summary = (f"最接近那時候的是 {when} 留的版本，和現在的記憶一樣，沒有東西要還原。" if days_ago is not None
                   else f"{when} 那一版和現在的記憶一樣，沒有東西要還原。")
        return results.ok(summary, {"version": done["version"], "answer_text": summary}, executed=True,
                          verified=True, verification_evidence=["same_as_now"])
    lines = _changes(done)
    summary = (f"已把記憶還原到 {when} 的版本：\n" + "\n".join(lines)
               + "\n還原前的樣子也留著，要回去就再說一次「還原記憶」。")
    return results.ok(summary, {"version": done["version"], "undo": done.get("undo"),
                                "back": done["back"], "gone": done["gone"], "changed": done["changed"],
                                "answer_text": summary},
                      executed=True, verified=True, verification_evidence=["memory_reread", "version_matched"])


def _m_versions(args: dict) -> dict:
    return {"action": str(args.get("action") or ""), "version": str(args.get("version") or ""),
            "days_ago": args.get("days_ago")}


register(ToolSpec(
    name="memory_versions", capability_category="system",
    description=("小言對主人的長期記憶：整理、看版本、還原。action=tidy 整理記憶（合併重複的、清掉我自己猜的"
                 "而且已經過期或不成一件事的；主人親口說的不會被刪，只會列出來問）；action=list 列出留下的記憶版本；"
                 "action=restore 還原：不給參數＝回到上一個和現在不一樣的版本（「還原記憶」「剛剛忘掉的記回來」），"
                 "days_ago=1＝回到昨天結束時的記憶，version＝list 給的版本 id。還原前會先把現在的記憶留一版，可以再還原回來。"
                 "要記住或忘記「一件事」用 memory_update，不是這個。整理或還原直接呼叫，不必先列出記憶。"),
    parameters_schema={"type": "object", "required": ["action"], "properties": {
        "action": {"type": "string", "enum": list(_VERSION_ACTIONS)},
        "version": {"type": "string", "description": "要還原的版本 id（restore；從 list 來）"},
        "days_ago": {"type": "integer", "description": "回到幾天前結束時的記憶（restore；1＝昨天）"}}},
    handler=_versions, capability=_available, payload_mapper=_m_versions,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
