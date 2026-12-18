"""learned_review: everything 小言 has learned from use, in one answer, and forgetting it.

小言 learned in a dozen places - principles from corrections, words heard wrong, how a
job got done, where one got stuck, video habits, the way to talk, taught skills - and
none of it could be seen. An owner who cannot see what was learned cannot tell that
anything was, and cannot take back what was learned wrong (owner, 2026-11-10:
「我需要小言有學習能力」).

`list` reads every store and says it in plain words with how to undo each. `forget`
removes one thing or one kind. Nothing here is a second store: each part is read from,
and removed in, the module that owns it.
"""

from __future__ import annotations

import datetime as dt

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

KINDS = ("lesson", "heard_word", "work_note", "route", "usual", "pace", "tone", "video_habit")
_USUAL_ZH = {"app": "程式", "opened": "檔案", "site": "網站", "music": "音樂"}
_SHOWN = 6            # of each kind; the count says how many there are in all
_TONE_ZH = {("humor", "more"): "說話可以幽默一點", ("humor", "less"): "說話正經一點、少開玩笑",
            ("formality", "formal"): "用正式一點的語氣", ("formality", "casual"): "用輕鬆一點的語氣",
            ("directness", "direct"): "直接講重點"}


def _available() -> bool:
    return True


def _day(ts: float) -> str:
    try:
        return dt.datetime.fromtimestamp(float(ts)).strftime("%m/%d")
    except (OverflowError, OSError, ValueError):
        return ""


def _more(shown: int, total: int) -> str:
    return f"（還有 {total - shown} 條，說「全部列出來」可以看）" if total > shown else ""


def gather() -> dict:
    """Every learned store, read where it lives. A store that cannot be read is left out."""
    out: dict = {}

    def part(name: str, read) -> None:
        try:
            value = read()
        except Exception:  # noqa: BLE001 - one unreadable store must not hide the others
            return
        if value:
            out[name] = value

    def lessons():
        from app.agent import lessons as _lessons

        return [str(m.get("value") or "") for m in _lessons.listing() if m.get("value")]

    def rules():
        from app.db import database

        return [str(m.get("value") or "") for m in database.list_user_memories()
                if (str(m.get("key") or "").startswith("rule:") and not str(m.get("key")).startswith("rule:lesson:"))
                or m.get("key") == "reply_style"]

    def facts():
        from app.db import database

        rows = [m for m in database.list_user_memories()
                if not str(m.get("key") or "").startswith("rule:") and m.get("key") != "reply_style"]
        return {"stated": [str(m.get("value") or "") for m in rows if m.get("source") != "inferred"],
                "noticed": [str(m.get("value") or "") for m in rows if m.get("source") == "inferred"]} if rows else None

    def heard():
        from app.voice import learned_words

        return [{"heard": d.get("heard"), "meant": d.get("meant")} for d in learned_words.listing()]

    def notes():
        from app.agent import work_notes

        return work_notes.listing()

    def routes():
        from app.agent import route_lessons

        return [str(m.get("request") or "") for m in route_lessons.listing()]

    def usual():
        from app.agent import usage_habits

        return usage_habits.listing()

    def hours():
        from app.agent import habits

        return habits.usual_hours()

    def pace():
        from app.voice import speaking_pace

        return speaking_pace.describe()

    def tone():
        from app.db import database

        pref = database.get_setting("persona_preference", None) or {}
        return [_TONE_ZH[(k, v)] for k, v in pref.items() if (k, v) in _TONE_ZH]

    def video():
        from app.media import edit_taste

        return [edit_taste.label(k, v) for tool in ("edit", "produce") for k, v in edit_taste.habits(tool).items()]

    def skills():
        from app.agent import skill_inventory_intent as _inventory
        from app.skills.store import list_skills

        return [str(s.get("name") or "") for s in list_skills() if not _inventory._is_builtin(s) and s.get("name")]

    def voice():
        from app.voice import voiceprint

        profile = voiceprint.load_profile() or {}
        learned = len(profile.get("learned") or [])
        return {"learned": learned} if profile else None

    for name, read in (("lessons", lessons), ("rules", rules), ("facts", facts), ("heard_words", heard),
                       ("work_notes", notes), ("route_misses", routes), ("usual", usual), ("hours", hours),
                       ("pace", pace),
                       ("tone", tone), ("video_habits", video), ("skills", skills), ("voice", voice)):
        part(name, read)
    return out


def describe(found: dict, *, everything: bool = False) -> str:
    """The stores in words. `everything`: no cut at _SHOWN."""
    cut = 10_000 if everything else _SHOWN
    lines: list[str] = []

    def section(title: str, items: list[str], undo: str) -> None:
        if not items:
            return
        lines.append(f"{title}（{len(items)}）")
        lines.extend(f"・{item}" for item in items[:cut])
        tail = _more(min(cut, len(items)), len(items))
        lines.append((tail + " " if tail else "") + f"要拿掉：{undo}")
        lines.append("")

    section("你糾正我之後，我記下的原則", found.get("lessons") or [], "說「忘掉…那條原則」")
    section("你交代的規則", found.get("rules") or [], "說「忘記…」")
    section("聽錯之後學起來的詞",
            [f"「{d['meant']}」（之前聽成「{d['heard']}」）" for d in found.get("heard_words") or []],
            "說「忘掉…這個詞」")
    notes = found.get("work_notes") or []
    done = [n for n in notes if not n["setback"]]
    stuck = [n for n in notes if n["setback"]]
    section("做成功過、下次會照著做的事",
            [f"{n['request']}" + (f"（{_day(n['saved_at'])}，{n['rounds']} 輪"
                                  + (f"，後來用過 {n['used']} 次" if n["used"] else "") + "）")
             for n in done], "說「忘掉…的做法」")
    section("上次沒做完、下次會換方法的事",
            [f"{n['request']}" + (f"（卡在：{n['stuck'][-1]}）" if n["stuck"] else "") for n in stuck],
            "說「忘掉…的做法」")
    section("我用固定方式答錯過、現在會先想清楚的話",
            [f"「{r}」" for r in found.get("route_misses") or []], "說「忘掉…那句的糾正」")
    usual = found.get("usual") or []
    if usual:
        # By kind, in one line each: a list of twenty names is not something to read.
        lines.append(f"你常叫我開的、常聽的（{len(usual)}）——只算你交代我做的，你自己用電腦我不會看")
        for kind in ("app", "folder", "opened", "site", "music"):
            rows = [u for u in usual if (("folder" if u.get("is_dir") else u["kind"]) == kind)]
            if rows:
                lines.append(f"・{'資料夾' if kind == 'folder' else _USUAL_ZH[kind]}："
                             + "、".join(f"{u['label']}（{u['days']} 天）" for u in rows[:cut])
                             + ("；你只說「放音樂」時我會放這一種" if kind == "music" else ""))
        lines.append("要拿掉：說「忘掉常用的…」，或「把常用清單全部忘掉」")
        lines.append("")
    if found.get("hours"):
        lines.append(f"你通常在{found['hours']}之間找我。")
        lines.append("")
    if found.get("pace"):
        lines.append(found["pace"] + "要拿掉：說「忘掉我講話的速度」")
        lines.append("")
    section("跟我說話的方式", found.get("tone") or [], "說「語氣恢復原本的」")
    section("剪影片的習慣", found.get("video_habits") or [], "說「忘掉剪片習慣」")
    section("你教我的技能", found.get("skills") or [], "說「把…這個技能刪掉」")
    facts = found.get("facts") or {}
    stated, noticed = facts.get("stated") or [], facts.get("noticed") or []
    if stated or noticed:
        lines.append(f"關於你的事：你告訴我的 {len(stated)} 件"
                     + (f"，我從對話裡自己記下的 {len(noticed)} 件（可能不準）" if noticed else ""))
        lines.extend(f"・{item}" for item in (noticed + stated)[:cut])
        tail = _more(min(cut, len(noticed) + len(stated)), len(noticed) + len(stated))
        lines.append((tail + " " if tail else "") + "要拿掉：說「忘記…」；想整批清一清說「整理記憶」，"
                     "要回到之前的樣子說「還原記憶」")
        lines.append("")
    voice = found.get("voice")
    if voice:
        lines.append("你的聲音：認得"
                     + (f"，之後又從你平常說話補學了 {voice['learned']} 次" if voice.get("learned") else "")
                     + "。要拿掉：在小言球上按右鍵 →「忘記我的聲音」")
        lines.append("")
    if not lines:
        return ("目前還沒有學到什麼。我會從這些地方學：你糾正我（「不對，我是說…」）、聽錯被你改正的詞、"
                "做成功和卡住的事、你常叫我開的程式和資料夾、你改片的習慣、你教我的技能，還有你說「記住…」的事。")
    return "到目前為止我學到的：\n\n" + "\n".join(lines).rstrip()


_KEPT_AS_A_LIST = ("lesson", "heard_word", "work_note", "route", "usual")


def _review(payload: dict) -> ToolResult:
    action = payload.get("action") or "list"
    if action == "list":
        found = gather()
        text = describe(found, everything=bool(payload.get("everything")))
        counts = {k: (len(v) if isinstance(v, list) else 1) for k, v in found.items()}
        return results.ok(text, {"learned": counts, "answer_text": text, "answer_ready": True},
                          verified=True, verification_evidence=["stores_read"])
    kind, match = payload.get("kind") or "", payload.get("match") or ""
    if kind not in KINDS:
        return results.fail("unknown_kind", "要說忘掉哪一種：糾正學到的原則、聽錯學的詞、做法、答錯過的話、常用的程式／檔案／網站／音樂、講話速度、語氣、剪片習慣。"
                                             "關於你的事用 memory_update 的 forget，技能用刪除技能。")
    if kind in _KEPT_AS_A_LIST and not str(match).strip() and not payload.get("everything"):
        # A whole list goes only when that is what was said: a model that left `match`
        # empty on 「忘掉那個原則」 wiped every lesson, with no question asked - the tool
        # reads and takes back 小言's own notes, so safety never asks (review, 2026-11-11).
        return results.fail("which_one", "要忘掉哪一條？說出那一條裡的幾個字；整類都要忘掉，就明說「全部忘掉」"
                                         "（那時才用 everything=true）。可以先列出來看看有哪些。")
    before = gather()
    removed = 0
    if kind == "lesson":
        from app.agent import lessons
        from app.db import database

        for m in lessons.listing():
            if not match or match in str(m.get("value") or ""):
                removed += 1 if database.delete_user_memory(int(m["id"])) else 0
    elif kind == "heard_word":
        from app.voice import learned_words

        removed = learned_words.forget(match)
    elif kind == "work_note":
        from app.agent import work_notes

        removed = work_notes.forget_matching(match)
    elif kind == "route":
        from app.agent import route_lessons

        removed = route_lessons.forget(match)
    elif kind == "usual":
        from app.agent import usage_habits

        removed = usage_habits.forget(match)
    elif kind == "pace":
        from app.voice import speaking_pace

        removed = 1 if speaking_pace.forget() else 0
    elif kind == "tone":
        from app.db import database

        removed = 1 if (database.get_setting("persona_preference", None) or {}) else 0
        database.set_setting("persona_preference", {})
    elif kind == "video_habit":
        from app.media import edit_taste

        removed = edit_taste.forget()
    if not removed:
        return results.fail("not_found", "沒有找到符合的；可以先列出來看看有哪些。")
    after = gather()
    name = {"lesson": "lessons", "heard_word": "heard_words", "work_note": "work_notes", "tone": "tone",
            "video_habit": "video_habits", "route": "route_misses", "usual": "usual", "pace": "pace"}[kind]
    left = 0 if kind == "pace" else len(after.get(name) or [])
    if kind == "pace" and after.get("pace"):
        return results.fail("verification_failed", "沒有成功拿掉。")
    # The usual list shows only what was used on several days; something counted once is
    # forgotten too, and the list reads the same after.
    if left >= len(before.get(name) or []) and kind not in ("video_habit", "usual", "pace"):
        return results.fail("verification_failed", "沒有成功拿掉。")
    what = {"lesson": "原則", "heard_word": "學起來的詞", "work_note": "做法", "tone": "語氣偏好（恢復原本的說話方式）",
            "video_habit": "剪片習慣", "route": "答錯過的話的紀錄", "usual": "常用紀錄",
            "pace": "你講話速度的紀錄（停頓的等待時間恢復一般）"}[kind]
    listed = kind in ("lesson", "heard_word", "work_note", "route", "usual")
    summary = ("已經忘掉" + (f"有「{match}」的" if match else "全部的") * listed
               + what + (f"（{removed} 條）" if listed else "")
               + (f"，這一類還剩 {left} 條。" if left else "。"))
    return results.ok(summary, {"removed": removed, "left": left, "answer_text": summary, "answer_ready": True},
                      executed=True, verified=True, verification_evidence=["read_back_after_forgetting"])


def _map(args: dict) -> dict:
    action = str(args.get("action") or "list").strip().lower()
    return {"action": action if action in ("list", "forget") else "list",
            "kind": str(args.get("kind") or "").strip().lower(),
            "match": " ".join(str(args.get("match") or "").split()),
            "everything": bool(args.get("everything"))}


register(ToolSpec(
    name="learned_review", capability_category="system",
    description=("小言從使用中學到了什麼：action=list 一次列出全部（糾正後記下的原則、交代的規則、聽錯後學起來的詞、"
                 "做成功和卡住的做法、常叫小言開的程式／資料夾／檔案／網站和常聽的音樂、說話方式、剪片習慣、"
                 "教過的技能、關於使用者的事），每一類都附怎麼拿掉；"
                 "使用者問「你學到了什麼」「你有在學習嗎」「你記住了哪些做法」「我常用什麼」就用這個，不要憑印象回答。"
                 "action=forget 忘掉某一類裡的一條（kind + match 關鍵字）；使用者明說整類都忘掉時才 everything=true："
                 "kind 是 lesson（原則）、heard_word（聽錯學的詞）、work_note（做法）、"
                 "route（用固定方式答錯過的話）、usual（常用的程式／檔案／網站／音樂）、"
                 "pace（使用者講話的速度，語音收音的停頓等待跟著它調）、tone（語氣）、video_habit（剪片習慣）。"
                 "關於使用者的事用 memory_update，技能用刪除技能。"),
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": ["list", "forget"], "description": "預設 list"},
        "kind": {"type": "string", "enum": list(KINDS), "description": "forget 時要忘掉哪一類"},
        "match": {"type": "string", "description": "forget 時那一條裡的關鍵字"},
        "everything": {"type": "boolean", "description": "list 時每一類全部列出（預設各列前幾條）；"
                                                         "forget 時＝整類都忘掉（使用者明說「全部」才用）"}}},
    handler=_review, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
