"""Carry out what the owner said about an assignment (read by app/assignments/intent).

Creating, pausing, resuming and changing happen at once and say what was done.
Permanently stopping and approving automatic publishing are asked first (`confirm`), the
same as every other action that is hard to take back or that lets something go out.
"""

from __future__ import annotations

from typing import Any, Optional

from app.assignments import engine, intent, store

DEFAULT_BUDGET = {"posts_per_day": 1, "writer_calls_per_day": 3, "media_generation": False}
_PLATFORM_NAMES = {"facebook": "Facebook", "threads": "Threads（脆）", "instagram": "Instagram",
                   "youtube": "YouTube", "tiktok": "TikTok"}
_VIDEO_PLATFORMS = ("youtube", "tiktok")


def _find(target: str, text: str) -> tuple[Optional[dict], str]:
    """The assignment meant, or (None, why)."""
    live = [a for a in store.all_assignments() if a.get("status") != store.STOPPED]
    if target:
        named = [a for a in live if target in (a.get("title") or "") or target == (a.get("spec") or {}).get("account")]
        if len(named) == 1:
            return named[0], ""
    named = [a for a in live if a.get("title") and a["title"] in text
             or (a.get("spec") or {}).get("account") and a["spec"]["account"] in text]
    if len(named) == 1:
        return named[0], ""
    platform = intent.platform_of(text)
    if platform:
        on = [a for a in live if (a.get("spec") or {}).get("platform") == platform]
        if len(on) == 1:
            return on[0], ""
    if len(live) == 1:
        return live[0], ""
    if not live:
        return None, "目前沒有長期任務。"
    return None, "有好幾個長期任務，是哪一個？（" + "、".join(f"「{a['title']}」" for a in live) + "）"


def _describe(a: dict) -> str:
    spec, sched = a.get("spec") or {}, a.get("schedule") or {}
    times = "、".join(sched.get("times") or ["09:00"])
    days = "每天" if not sched.get("weekdays") else "每週" + "".join("一二三四五六日"[d] for d in sched["weekdays"])
    parts = [f"{_PLATFORM_NAMES.get(spec.get('platform'), spec.get('platform') or '?')}「{spec.get('account') or a['title']}」",
             f"{days} {times}"]
    if spec.get("topics"):
        parts.append("主題：" + "、".join(spec["topics"]))
    if spec.get("audience"):
        parts.append("對象：" + spec["audience"])
    if spec.get("style"):
        parts.append("語氣：" + spec["style"])
    if spec.get("avoid"):
        parts.append("避開：" + "、".join(spec["avoid"]))
    if spec.get("media_folders"):
        parts.append("素材：" + "、".join(spec["media_folders"]))
    return "；".join(parts)


_KIND_NAMES = {"page": "粉專", "profile": "個人檔案", "group": "社團", "account": ""}


def _create_group(parsed: dict[str, Any], text: str, simulate: bool = True) -> dict[str, Any]:
    """One sentence, several destinations: one group whose destinations are each an
    assignment of its own (identity, schedule, permissions, drafts, style, media, history).
    Shared at the start: what the owner said about topics, audience, style and what to
    avoid; from then on each destination is changed and approved on its own."""
    from app.social import ai_writer

    schedule = parsed.get("schedule") or {"times": ["09:00"]}
    members = []
    for d in parsed["destinations"]:
        platform, kind = d["platform"], d["kind"]
        where = _PLATFORM_NAMES.get(platform, platform) + (_KIND_NAMES.get(kind) or "")
        account = d.get("account") or f"我的 {where}"
        spec = {"platform": platform, "account": account, "publisher": "mock" if simulate else "visible",
                "destination": {"platform": platform, "kind": kind, "name": account},
                "goal": "、".join(parsed.get("topics") or []) or "分享", "topics": parsed.get("topics") or [],
                "audience": parsed.get("audience") or "", "style": parsed.get("style") or "親切",
                "avoid": parsed.get("avoid") or [], "media_folders": parsed.get("media_folders") or [],
                "media_kind": parsed.get("media_kind") or ("image" if platform == "instagram"
                                                           else "video" if platform in _VIDEO_PLATFORMS else "text"),
                "source_folder": "", "writer": ai_writer.DEFAULT_MODE}
        members.append({"kind": "social", "title": f"{account}（{where}）", "spec": spec, "schedule": schedule,
                        "budget": {**DEFAULT_BUDGET, "posts_per_day": max(1, len(schedule.get("times") or [1]))}})
    title = "、".join(m["spec"]["account"] for m in members)[:60]
    group = engine.create_group(title, members, said=text)
    listed = "；".join(f"{i}. {_describe(a)}" for i, a in enumerate(group["assignments"], 1))
    return {"ok": True, "group": group, "assignment": group["assignments"][0],
            "message": (f"記住了，這個長期任務管理 {len(members)} 個目的地：{listed}。"
                        "每個目的地的身分、排程、授權和紀錄都分開；核准其中一個自動發布，不會算到其他的。"
                        "每篇會先準備好、檢查過，還沒核准前發出去前都會先給你看。"
                        + ("（目前只發到本機的模擬平台；撰寫用模擬 AI，不呼叫真的 AI、不花錢）" if simulate else
                           "這些目的地都還沒有正式綁定：綁定之前只會準備草稿、通知你，不會發布。"
                           "（撰寫目前用模擬 AI，不呼叫真的 AI、不花錢）"))}


def _page_meant(parsed: dict[str, Any]) -> str:
    """The Facebook Page a sentence means: the one it names, else the ONE Page known for the
    account the owner confirmed. '' when it cannot be told - then it is asked, never guessed:
    the name is what the screen is held to before every post."""
    if parsed.get("account"):
        return str(parsed["account"])
    try:
        from app.social import identity

        known = identity.known_pages("facebook")
    except Exception:  # noqa: BLE001 - not known is asked
        known = []
    return known[0] if len(known) == 1 else ""


def _schedule_words(schedule: dict) -> str:
    times = "、".join(schedule.get("times") or ["09:00"])
    days = "每天" if not schedule.get("weekdays") else "每週" + "".join("一二三四五六日"[d] for d in schedule["weekdays"])
    return f"{days} {times}"


def scope_of(assignment: dict) -> dict[str, Any]:
    """What a permission to publish is tied to: the platform, the place and its name, what
    the posts are about, when and how many. Compared before every post - a permission given
    for one Page, subject or rhythm does not cover another."""
    spec, schedule = assignment.get("spec") or {}, assignment.get("schedule") or {}
    dest = spec.get("destination") or {}
    return {"platform": str(dest.get("platform") or spec.get("platform") or ""),
            "kind": str(dest.get("kind") or ""), "name": str(dest.get("name") or spec.get("account") or ""),
            "topics": sorted(str(t) for t in spec.get("topics") or []),
            "times": sorted(str(t) for t in schedule.get("times") or ["09:00"]),
            "weekdays": sorted(int(d) for d in schedule.get("weekdays") or []),
            "posts_per_day": int((assignment.get("budget") or {}).get("posts_per_day") or 1)}


_SCOPE_ZH = {"platform": "平台", "kind": "目的地種類", "name": "粉專／帳號", "topics": "主題", "times": "時間",
             "weekdays": "星期", "posts_per_day": "每天篇數"}


def scope_changes(assignment: dict) -> list[str]:
    """What differs now from what the owner's yes named ([] = still what was authorised, or
    a permission given before scopes were kept)."""
    given = (assignment.get("approval") or {}).get("scope")
    if not isinstance(given, dict):
        return []
    now = scope_of(assignment)
    return [_SCOPE_ZH.get(k, k) for k in now if given.get(k) != now[k]]


def _until(text: str, start: float | None = None) -> float:
    import time as _time

    return (start if start is not None else _time.time()) + intent.authorized_days(text) * 86400


def _day(ts: float) -> str:
    import time as _time

    return _time.strftime("%Y-%m-%d", _time.localtime(ts))


def authorization_line(parsed: dict[str, Any]) -> str:
    """The ONE question that sets a posting assignment up and lets it publish: who, where,
    when, how much, until when, and what still stops for the owner. What the yes covers is
    exactly this."""
    platform = parsed.get("platform") or ""
    kind = _KIND_NAMES.get(str(parsed.get("destination_kind") or ""), "")
    schedule = parsed.get("schedule") or {"times": ["09:00"]}
    per_day = max(1, len(schedule.get("times") or [1]))
    days = intent.authorized_days(parsed.get("text") or "")
    return (f"建立長期任務並授權自動發布：{_PLATFORM_NAMES.get(platform, platform)}{kind}「{parsed.get('account') or ''}」，"
            f"{_schedule_words(schedule)}，一天最多 {per_day} 篇，主題：{'、'.join(parsed.get('topics') or [])}，"
            f"授權到 {_day(_until(parsed.get('text') or ''))} 為止（{days} 天，到期會先問你）。"
            "只用這個身分發文；之後檢查通過的貼文到時間就直接發，不再每篇問你。"
            "含事實的貼文、缺素材、不安全的內容仍會先給你看；"
            "遇到登入、驗證碼或帳號警告會立刻暫停並通知你，結果不清楚時不會自己重發")


def _not_bound_note(a: dict) -> str:
    """Said whenever an assignment is made for a place that is not tied to its real page yet:
    a name the owner typed is not an account 小言 has checked."""
    from app.social import destinations

    dest = (a.get("spec") or {}).get("destination") or {}
    if destinations.bound(dest):
        return ""
    return (f"「{dest.get('name') or a.get('title')}」還沒有正式綁定（還沒在畫面上核對過這個身分）："
            "綁定之前我只會每天把草稿準備好、通知你，不會發布。"
            f"要綁定時說「綁定「{dest.get('name') or a.get('title')}」的網址」加上那個頁面的網址，我會先看一次再問你。")


def apply(parsed: dict[str, Any], *, confirm: bool = False, simulate: bool = True) -> dict[str, Any]:
    """`simulate` (the preview page and its tests): the assignment publishes to the in-process
    mock platform. The chat and its tool pass False: the assignment is the real kind - it
    acts on the visible screen, and only once its destination is bound."""
    action = parsed.get("action") or ""
    text = parsed.get("text") or ""
    if action == "create" and len(parsed.get("destinations") or []) >= 2:
        return _create_group(parsed, text, simulate)
    if action == "create":
        platform = parsed.get("platform") or ""
        if not platform:
            return {"ok": False, "message": "要經營哪個平台？Facebook、Threads（脆）、Instagram、YouTube 還是 TikTok？"}
        kind = str(parsed.get("destination_kind") or ("page" if platform == "facebook" else "account"))
        authorize = bool(parsed.get("authorize_publish"))
        missing = []
        if platform == "facebook" and kind == "page":
            page = _page_meant(parsed)
            if not page:
                missing.append("是哪一個粉絲專頁（名稱要和 Facebook 上顯示的一樣，發文前我會用它核對身分）")
            parsed = {**parsed, "account": page}
        if authorize and not parsed.get("topics"):
            missing.append("要寫哪方面的內容")
        if missing:
            # Asked once, nothing saved: a post is never prepared for 「some Page」 or about
            # 「something」 (Phase 3, 2026-12-09).
            return {"ok": False, "needs_details": True,
                    "message": ("還差一點資訊：" + "；".join(missing) + "？"
                                "可以一次說完，例如「每天早上九點幫我的 Facebook 粉絲專頁『名稱』發布一篇看屋小技巧」。")}
        if not simulate:
            # One place, one assignment: said again, it is the one that is already there.
            name = parsed.get("account") or f"我的 {_PLATFORM_NAMES.get(platform, platform)}"
            for old in store.all_assignments():
                dest = (old.get("spec") or {}).get("destination") or {}
                if (old.get("status") != store.STOPPED and (old.get("spec") or {}).get("publisher") != "mock"
                        and (dest.get("platform"), dest.get("kind"), dest.get("name")) == (platform, kind, name)):
                    return {"ok": True, "assignment": old, "already": True,
                            "message": (f"「{name}」已經有一個長期任務了：{_describe(old)}。沒有再建立第二個；"
                                        "要改時間或主題、要它自動發布或暫停，直接跟我說就好。")}
        if authorize and not confirm:
            return {"ok": True, "needs_confirmation": True, "message": "確定要" + authorization_line(parsed) + "嗎？"}
        account = parsed.get("account") or f"我的 {_PLATFORM_NAMES.get(platform, platform)}"
        from app.social import ai_writer

        spec = {"platform": platform, "account": account, "publisher": "mock" if simulate else "visible",
                "destination": {"platform": platform, "kind": kind, "name": account},
                "goal": "、".join(parsed.get("topics") or []) or "分享", "topics": parsed.get("topics") or [],
                "audience": parsed.get("audience") or "", "style": parsed.get("style") or "親切",
                "avoid": parsed.get("avoid") or [], "media_folders": parsed.get("media_folders") or [],
                "media_kind": parsed.get("media_kind") or ("image" if platform == "instagram"
                                                           else "video" if platform in _VIDEO_PLATFORMS else "text"),
                "source_folder": "", "writer": ai_writer.DEFAULT_MODE}
        schedule = parsed.get("schedule") or {"times": ["09:00"]}
        budget = {**DEFAULT_BUDGET, "posts_per_day": max(1, len(schedule.get("times") or [1]))}
        a = engine.create("social", account, spec, schedule, budget, said=text)
        tail = ("（目前只發到本機的模擬平台；撰寫用模擬 AI，不呼叫真的 AI、不花錢）" if simulate
                else _not_bound_note(a) + "（撰寫目前用模擬 AI，不呼叫真的 AI、不花錢）")
        if authorize:
            # The owner's yes to the question above: the assignment and its permission to
            # publish are set in one step, within exactly what the question named.
            until = _until(text, float(a.get("created_at") or 0) or None)
            engine.approve_auto_publish(a["id"], True, scope=scope_of(a), until=until)
            a = store.get(a["id"]) or a
            return {"ok": True, "assignment": a, "authorized": True,
                    "message": (f"記住了，從現在起我負責經營：{_describe(a)}。自動發布的授權到 {_day(until)} 為止：每篇準備好、檢查通過，"
                                "到時間我就用這個身分去發，之後在畫面上確認再跟你回報。"
                                "含事實的貼文、缺素材、不安全的內容會先給你看；遇到登入、驗證碼或帳號警告會立刻暫停。"
                                "說「暫停」「改成…」「每篇都先給我看」「永久停止」都可以。" + tail)}
        asked = ("你說要直接發布：說「" + account + "可以自動發」，我會跟你確認一次授權範圍，之後到時間就自己發。"
                 if parsed.get("publish_asked") else "")
        return {"ok": True, "assignment": a,
                "message": (f"記住了，從現在起我負責經營：{_describe(a)}。每篇會先準備好、檢查過；"
                            "你還沒核准自動發布，所以每篇發出前都會先給你看。" + asked
                            + "說「暫停」「恢復」「改成…」「永久停止」都可以。" + tail)}
    if action in ("pause", "resume", "stop", "approve", "revoke", "modify", "status", "bind", "unbind"):
        if action == "status" and not (parsed.get("target") or intent.platform_of(text)):
            items = [a for a in store.all_assignments() if a.get("status") != store.STOPPED]
            if not items:
                return {"ok": True, "message": "目前沒有長期任務。"}
            return {"ok": True, "message": "；".join(f"「{a['title']}」{ {'active': '執行中', 'paused': '暫停中'}.get(a['status'], a['status'])}"
                                                    for a in items)}
        a, why = _find(parsed.get("target") or "", text)
        if a is None:
            return {"ok": False, "message": why}
        if action == "pause":
            engine.pause(a["id"])
            return {"ok": True, "assignment": store.get(a["id"]), "message": f"「{a['title']}」暫停了，說「恢復」就會接著做。"}
        if action == "resume":
            if a.get("status") == store.ACTIVE:
                return {"ok": True, "assignment": a, "message": f"「{a['title']}」本來就在執行。"}
            from app.social import account_guard

            platform = (a.get("spec") or {}).get("platform") or ""
            engine.resume(a["id"])
            now = store.get(a["id"]) or a
            if now.get("status") != store.ACTIVE:
                # Paused because of the account: looked again first, and it was not confirmed.
                why = str((now.get("resume_refused") or {}).get("why") or "沒有確認到正確的帳號")
                return {"ok": False, "assignment": now, "resume_refused": True,
                        "message": f"「{a['title']}」還不能恢復：{why}"}
            held = account_guard.paused(platform)
            note = (f"另外 {_PLATFORM_NAMES.get(platform, platform)} 的自動操作還因為「{held.get('reason')}」暫停中，"
                    "要在下面的平台狀態另外解除。") if held else ""
            checked = "恢復前重新核對過帳號。" if a.get("safety_pause") else ""
            return {"ok": True, "assignment": now, "message": f"「{a['title']}」恢復了。{checked}{note}"}
        if action == "stop":
            if not confirm:
                return {"ok": True, "needs_confirmation": True, "assignment": a,
                        "message": f"確定要永久停止「{a['title']}」嗎？停止後不會再自動準備或發文，紀錄會保留。"}
            engine.stop(a["id"])
            return {"ok": True, "assignment": store.get(a["id"]), "message": f"「{a['title']}」已永久停止，紀錄都還在。"}
        if action == "approve":
            if not confirm:
                return {"ok": True, "needs_confirmation": True, "assignment": a,
                        "message": (f"確定要讓「{a['title']}」自動發布嗎？之後檢查通過的貼文到時間就直接發，不再每篇問你；"
                                    "查不到根據的事實、缺素材、不安全的內容仍然會先停下來給你看。")}
            if (a.get("spec") or {}).get("publisher") == "mock":
                engine.approve_auto_publish(a["id"], True)
                return {"ok": True, "assignment": store.get(a["id"]), "message": f"「{a['title']}」已核准自動發布。"}
            # The real kind: the yes is tied to what the assignment is now, and it ends.
            until = _until(text)
            engine.approve_auto_publish(a["id"], True, scope=scope_of(a), until=until)
            a = store.get(a["id"]) or a
            return {"ok": True, "assignment": a,
                    "message": f"「{a['title']}」的自動發布核准了，到 {_day(until)} 為止。" + _not_bound_note(a)}
        if action == "bind":
            from app.social import binding

            url = str(parsed.get("url") or "")
            if not confirm:
                if not url:
                    return {"ok": False, "assignment": a,
                            "message": f"要把「{a['title']}」綁定到哪個頁面？請把那個頁面的完整網址（http 開頭）和這句話一起給我。"}
                return {**binding.propose(a, url), "assignment": a}
            out = binding.confirm(a, url)
            if not out.get("ok"):
                return {**out, "assignment": a}
            rec = out["binding"]
            where = "本機測試頁" if rec["local"] else "頁面"
            return {"ok": True, "assignment": out["assignment"],
                    "message": (f"「{a['title']}」已綁定到{where} {rec['address']}。"
                                "綁定不等於可以自動發布：那要你另外授權，而且每次發布前我都會再核對一次發文身分。")}
        if action == "unbind":
            from app.social import binding

            out = binding.unbind(a, why="你說要解除")
            if out is None:
                return {"ok": False, "assignment": a, "message": f"「{a['title']}」本來就沒有綁定頁面。"}
            return {"ok": True, "assignment": out,
                    "message": f"「{a['title']}」已解除綁定。之後我只會準備草稿、通知你，不會打開任何頁面。"}
        if action == "revoke":
            engine.approve_auto_publish(a["id"], False)
            return {"ok": True, "assignment": store.get(a["id"]), "message": f"「{a['title']}」改回每篇先給你看。"}
        if action == "modify":
            spec = {k: parsed[k] for k in ("topics", "audience", "style", "avoid", "media_folders", "media_kind", "platform")
                    if parsed.get(k)}
            if "topics" in spec:
                spec["goal"] = "、".join(spec["topics"])
            a2 = engine.modify(a["id"], spec=spec or None, schedule=parsed.get("schedule") or None)
            changed = scope_changes(a2) if (a2.get("approval") or {}).get("auto_publish") else []
            if changed:
                # The yes named the Page, the subject and the rhythm as they were.
                engine.approve_auto_publish(a2["id"], False)
                a2 = store.get(a2["id"]) or a2
                return {"ok": True, "assignment": a2,
                        "message": (f"改好了：{_describe(a2)}。{'、'.join(changed)}和你授權自動發布時不一樣了，"
                                    f"所以改回每篇先給你看；要繼續自動發，說「{a2['title']}可以自動發」，我再跟你確認一次。")}
            return {"ok": True, "assignment": a2, "message": f"改好了：{_describe(a2)}"}
        if action == "status":
            nexts = engine.upcoming(a)
            recent = [d for d in store.drafts(a["id"])][-3:]
            return {"ok": True, "assignment": a,
                    "message": (f"「{a['title']}」{ {'active': '執行中', 'paused': '暫停中'}.get(a['status'], a['status'])}；"
                                + (f"下一次 {nexts[0].strftime('%m/%d %H:%M')}；" if nexts else "")
                                + "最近：" + ("、".join(f"{d['slot'][5:16].replace('T', ' ')} {engine.status_zh(d['status'])}"
                                                      for d in recent) or "還沒有"))}
    return {"ok": False, "message": "聽不懂這句是要對長期任務做什麼。可以說「幫我經營 FB 粉專『名稱』，每天早上九點發一篇…」，或「暫停」「恢復」「改成每天晚上八點」「永久停止」。"}


def confirmation_line(text: str) -> str:
    """What the one question names, for the two actions that are asked first."""
    parsed = intent.parse(text)
    a, _ = _find(parsed.get("target") or "", text)
    name = f"「{a['title']}」" if a else "這個長期任務"
    if parsed.get("action") == "stop":
        return f"永久停止長期任務{name}（不再準備或發文，紀錄保留）"
    if parsed.get("action") == "approve":
        scope = ""
        if a and (a.get("spec") or {}).get("publisher") != "mock":
            now = scope_of(a)
            scope = (f"：{_PLATFORM_NAMES.get(now['platform'], now['platform'])}「{now['name']}」，"
                     f"{_schedule_words(a.get('schedule') or {})}，一天最多 {now['posts_per_day']} 篇，"
                     f"主題：{'、'.join(now['topics']) or '（還沒定）'}，授權到 {_day(_until(text))} 為止")
        return (f"讓長期任務{name}自動發布{scope}（檢查通過的貼文到時間直接發；查不到根據、缺素材、"
                "不安全的內容仍會先給你看）")
    return ""


def say(text: str, *, confirm: bool = False, simulate: bool = True) -> dict[str, Any]:
    return apply(intent.parse(text), confirm=confirm, simulate=simulate)
