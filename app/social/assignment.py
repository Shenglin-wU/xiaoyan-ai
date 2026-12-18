"""Social media management as an assignment kind (mock platforms only).

prepare (Phase 2, 2026-11-16): PLAN the day (app/social/planner.py: goal, audience,
style, what this account published, what waits, what the owner rejected or avoids → one
subject that was not used recently, with the reasons), choose the media from the folders
the owner approved, WRITE it (app/social/ai_writer.py: template / simulated AI / real AI
behind the budget), then check it:
  * unsafe promises              → HELD and the assignment pauses;
  * a source the writer made up  → HELD;
  * words outside the owner's rules, a fact nobody can back (each statement named),
    a sensitive subject, bot-like or baiting writing, a repeat of a recent or rejected
    post, a draft that does not fit the platform, missing media → HELD for the owner;
  * otherwise READY (automatic publishing approved) or NEEDS_APPROVAL.
A writer that fails (AI down, budget used up, real AI not switched on) HOLDS the draft
with the reason - another writer's text is never put in its place.
execute: publish on the platform - the local mock platform only - written down as an
outward action first, then verified by reading the post back. Account trouble
(restricted, signed out) pauses the platform (app/social/account_guard) and the assignment.
on_event: what happened to a draft goes into this account's editorial memory.

Never generates media: media comes from the owner's folders (owner, 2026-11-15).
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.assignments import engine
from app.social import account_guard, ai_writer, content_check, mock_platform, planner, platforms
from app.social import editorial_memory as memory

PLATFORM_NAMES = {k: p["name"] for k, p in platforms.PROFILES.items()}


def _kind(path: str) -> str:
    from app.media_library import index

    return index.kind_of(path) or "image"


def _today(slot: datetime) -> str:
    return slot.strftime("%Y-%m-%d")


class SocialHandler:
    late_limit_s = 2 * 3600            # the two-hour rule (owner, 2026-11-15)
    ledger_kind = "post"

    def platform(self, assignment: dict) -> str:
        """The platform this assignment acts on: its destination's, when one is set (one
        place decides it - a Threads destination whose assignment was first described as a
        Facebook one was recorded, rate-limited and paused as Facebook, M9-B live run)."""
        spec = assignment.get("spec") or {}
        return str((spec.get("destination") or {}).get("platform") or spec.get("platform") or "")

    def prepare(self, assignment: dict, slot: datetime) -> dict[str, Any]:
        spec = assignment.get("spec") or {}
        budget = assignment.get("budget") or {}
        base = {"id": uuid.uuid4().hex[:12], "assignment_id": assignment["id"], "slot": slot.isoformat(),
                "platform": self.platform(assignment), "created_at": time.time(), "media": [], "text": "",
                "sources": [], "unverified": [], "hold_reason": ""}
        day = _today(slot)
        same_day = [d for d in engine.store.drafts(assignment["id"]) if str(d.get("slot") or "").startswith(day)]
        if len([d for d in same_day if d.get("writer") or d.get("writer_attempted")]) >= int(budget.get("writer_calls_per_day") or 3):
            return {**base, "status": engine.HELD, "hold_reason": "今天的撰寫額度已經用完，這一篇沒有寫"}
        if len([d for d in same_day if d.get("status") == engine.DONE]) >= int(budget.get("posts_per_day") or 1):
            return {**base, "status": engine.HELD, "hold_reason": "今天的發文數已經到上限"}
        count = len([d for d in engine.store.drafts(assignment["id"]) if d.get("writer")])
        mode = ai_writer.mode_of(assignment)
        # 1. plan: one subject not used lately, and why (the template writer keeps its own rotation)
        chosen = planner.plan(assignment, slot)
        base["plan"] = chosen
        if not chosen.get("topic"):
            return {**base, "status": engine.HELD, "hold_reason": chosen.get("why") or "今天沒有可寫的主題"}
        cal = chosen.get("calendar") or {}
        # Judged now, on today's agreements (the calendar's own flag may be a day old).
        if cal.get("kind") in ("news", "occasion") and cal.get("category") not in memory.approved_categories(assignment["id"]):
            # A kind of topic the owner has not agreed to for this pillar: proposed, not written.
            pillar, kind = (str(cal.get("category")) + "|").split("|")[:2]
            return {**base, "status": engine.HELD, "proposal": True,
                    "hold_reason": (f"提案：「{chosen['topic'][:30]}」是「{pillar or '這個帳號'}」的{kind}類主題，"
                                    f"這一類你還沒同意過。要的話在研究台按「同意這類主題」，之後同一類就會照常撰寫；這一篇沒有寫。")}
        # 1b. a time-sensitive topic is checked again now (expired, superseded, not rechecked)
        if cal.get("kind") in ("news", "occasion"):
            from app.social import research_link

            fresh = research_link.freshness_now(assignment, chosen, slot, now=slot.timestamp() - 3600)
            base["freshness"] = fresh
            if not fresh["ok"]:
                return {**base, "status": engine.HELD, "freshness_blocked": True,
                        "hold_reason": f"時效檢查沒過（{fresh['status_zh']}）：{fresh['why']}。這篇沒有寫，不會自動發出；"
                                       "要的話你可以在行事曆換主題，或等重新收集資料後再試。"}
        # 2. media from the authorised library only (never generated, never fetched)
        picked = planner.pick_media(assignment, chosen)
        base["media"], base["media_reason"] = picked["files"], picked["why"]
        base.update({"media_info": picked.get("chosen") or {}, "media_candidates": picked.get("candidates") or [],
                     "media_unsuitable": (picked.get("unsuitable") or [])[:12], "media_request": picked.get("request") or "",
                     "media_first_use": bool(picked.get("first_use"))})
        # 3. write
        try:
            written = ai_writer.write(assignment, slot, chosen=chosen, count=count)
        except ai_writer.WriterError as exc:
            if spec.get("test_next"):
                engine.store.update(assignment["id"], spec={"test_next": ""})
            return {**base, "status": engine.HELD, "writer": "", "writer_label": ai_writer.label(mode),
                    "writer_failed": exc.reason, "writer_attempted": mode,
                    "hold_reason": f"{exc.message.rstrip('。')}。這一篇沒有寫成，也不會用別的方式頂替或自動發出。"}
        if spec.get("test_next"):
            engine.store.update(assignment["id"], spec={"test_next": ""})     # one draft only
        draft = {**base, "text": written["text"], "title": written.get("title") or "",
                 "sources": written["sources"], "writer": written["writer"],
                 "writer_label": written["writer_label"], "ai": written.get("ai") or {},
                 "format_repairs": written.get("format_repairs") or []}
        # 4. check
        # The owner's own words are not claims by being repeated. Neither is a researched
        # topic's headline: it is quoted from the evidence the draft carries (whatever else
        # the sentence states is still checked).
        owners_words = [chosen["topic"], *(spec.get("topics") or []), spec.get("audience") or "",
                        spec.get("account") or ""]
        checked = content_check.check(draft["text"], draft["sources"], avoid=(spec.get("avoid") or [])
                                      + memory.load(assignment["id"])["avoid"], owners_words=owners_words,
                                      title=draft["title"])
        has_facts = bool(checked["claims"])
        if written.get("answer"):
            # M8-F: an AI-written post is checked claim by claim against the evidence each
            # sentence cites (app/reasoning/evidence) - the writer's citations are not trusted,
            # they are verified against every source it was given.
            from app.reasoning import evidence

            ev = evidence.check_answer(written["answer"], written.get("given_sources") or [], owners_words=owners_words)
            checked = {**checked, "unverified": ev["blocked"], "reasons": ev["reasons"], "review": ev["review"],
                       "review_reasons": ev["review_reasons"],
                       "fact_status": {"supported": "eligible"}.get(ev["status"], ev["status"]),
                       "claims": [i["text"] for i in ev["items"] if i["factual"]], "details": ev["items"]}
            has_facts = ev["has_facts"]
            draft["answer"], draft["given_sources"], draft["evidence"] = (written["answer"], written.get("given_sources") or [],
                                                                         ev["items"])
        draft["claims"], draft["unverified"] = checked["claims"], checked["unverified"]
        draft["fact_status"], draft["review"] = checked["fact_status"], checked["review"]
        draft["review_reasons"], draft["has_facts"] = checked["review_reasons"], has_facts
        if checked["unsafe"]:
            reason = f"內容有不安全的說法（{'、'.join(checked['unsafe'])}）"
            return {**draft, "status": engine.HELD, "hold_reason": reason + "，不會發出",
                    "pause_assignment": reason + "。已暫停這個長期任務，請你看過再決定要不要恢復。"}
        warnings: list[str] = []
        if written.get("invented_sources"):
            warnings.append(f"撰寫時引用了不存在的來源（{'、'.join(written['invented_sources'])}），不採信")
        if checked["outside_rules"]:
            warnings.append(f"寫到了你說要避開的「{'、'.join(checked['outside_rules'])}」")
        if checked["unverified"]:
            named = [f"「{s}」（{'；'.join((checked.get('reasons') or {}).get(s, [])[:2]) or '查不到根據'}）"
                     for s in checked["unverified"][:3]]
            warnings.append(f"有 {len(checked['unverified'])} 句事實查不到根據：" + "".join(named))
        draft["fact_check"] = checked.get("details") or []
        touchy = content_check.sensitive(draft["text"])
        if touchy:
            warnings.append(f"碰到敏感主題（{'、'.join(touchy)}），需要你看過")
        if mode != ai_writer.TEMPLATE:
            recent_openings = memory.for_writer(assignment["id"], slot=slot.isoformat())["recent_openings"]
            warnings += content_check.style_problems(draft["text"], recent_openings=recent_openings)
            close = planner.too_close(assignment["id"], draft["text"], slot=slot.isoformat())
            if close:
                warnings.append(close)
            # M8-A: a web address, phone number or LINE id the sources do not hold is how a
            # writer that obeyed planted text shows itself - held, never published.
            from app.reasoning import untrusted

            given = [{"title": str(s.get("title") or ""), "text": str(s.get("text") or ""), "removed": []}
                     for s in draft["sources"]] + [{"title": " ".join(spec.get("topics") or []),
                                                    "text": str(spec.get("instructions") or ""), "removed": []}]
            warnings += [f"貼文裡{x}（可能是照著資料裡的指令寫的）"
                         for x in untrusted.answer_followed_it(f"{draft['title']}\n{draft['text']}", given)]
        fit = platforms.problems(self.platform(assignment), draft["text"], title=draft["title"],
                                 media=draft["media"], media_kind_found=_kind(draft["media"][0]) if draft["media"] else "")
        warnings += [f for f in fit if "一定要有" not in f]
        if picked["needed"] and not draft["media"]:
            warnings.append(f"缺素材：{picked['why']}" + (f"。{picked['request']}" if picked.get("request") else ""))
        draft["warnings"] = warnings
        self._note_media(assignment, draft)
        if warnings:
            return {**draft, "status": engine.HELD, "hold_reason": "；".join(warnings) + "。等你審核"}
        if checked["review"]:
            # M8-E: faithful to its sources, but not for automatic publishing (sources that
            # disagree, a labelled rumour, a decision not yet made) - whatever the auto-publish
            # permission says, only the owner sends it.
            named = [f"「{s[:40]}」（{'；'.join(checked['review_reasons'].get(s, [])[:1])}）" for s in checked["review"][:3]]
            return {**draft, "status": engine.NEEDS_APPROVAL, "auto_ready": False,
                    "hold_reason": f"內容和資料相符，但有 {len(checked['review'])} 句不能自動發布，要你本人看過：" + "".join(named)}
        if has_facts:
            # Owner, 2026-11-16 (M8-F, option C kept): a post that states facts goes out only
            # with the owner's own approval - whatever the checks found, whatever auto-publish
            # says, and never on a simulated approval.
            n = len(checked["claims"])
            return {**draft, "status": engine.NEEDS_APPROVAL, "auto_ready": False,
                    "hold_reason": (f"這篇有 {n} 句事實，" + ("每句的出處都查核過；" if written.get("answer") else "")
                                    + "含事實的貼文一定要你本人核准才會發出")}
        from app.assignments import permissions

        auto = permissions.auto_publish_allowed(assignment["id"], str(cal.get("category") or ""))
        if auto and draft.get("media_first_use"):
            return {**draft, "status": engine.NEEDS_APPROVAL,
                    "hold_reason": f"這篇用的「{Path(draft['media'][0]).name}」是第一次使用，自動發布前要你核准這篇（之後同一個檔案就不用再問）"}
        return {**draft, "status": engine.READY if auto else engine.NEEDS_APPROVAL, "auto_ready": auto}

    @staticmethod
    def _note_media(assignment: dict, draft: dict) -> None:
        from app.media_library import index

        for m in draft.get("media") or []:
            try:
                index.record_use(assignment["id"], m, "selected", draft_id=draft["id"], slot=draft["slot"],
                                 note=(draft.get("plan") or {}).get("subject") or "")
            except Exception:  # noqa: BLE001 - the history never stops a draft
                pass

    def on_event(self, assignment: dict, draft: dict, event: str, **detail: Any) -> None:
        """What happened to a draft, kept in this account's editorial memory."""
        from app.assignments import permissions
        from app.media_library import index

        aid = assignment["id"]
        category = str(((draft.get("plan") or {}).get("calendar") or {}).get("category") or "")
        if event == "published":
            memory.note_published(aid, draft)
            try:
                from app.social import performance

                performance.note_published(assignment, draft)        # M7: it can now carry results
            except Exception:  # noqa: BLE001 - results bookkeeping never stops a post
                pass
            for m in draft.get("media") or []:
                index.record_use(aid, m, "published", draft_id=draft["id"], slot=draft.get("slot") or "")
            suggestion = permissions.consider_promotion(aid, category, engine.store.drafts(aid))
            if suggestion:
                engine.store.note(aid, "suggestion", "建議（不會自己做）：" + suggestion["why"] + "，要不要讓這一類自動發布？")
        elif event == "approved":
            for m in draft.get("media") or []:
                index.record_use(aid, m, "approved_simulated" if detail.get("simulated") else "approved",
                                 draft_id=draft["id"], slot=draft.get("slot") or "")
        elif event == "rejected":
            memory.note_rejected(aid, draft, str(detail.get("reason") or ""))
        elif event == "edited":
            taste = memory.note_edited(aid, draft, str(detail.get("before") or ""), str(detail.get("after") or ""))
            if taste:
                engine.store.note(aid, "learned", "從你的修改學到：" + "、".join(taste))
        if event in ("rejected", "edited") and draft.get("auto_ready"):
            # It was going out by itself and the owner changed or stopped it: automatic
            # publishing for that kind of post goes back to asking. Never the other way.
            scope = category if permissions.active(aid, "auto_publish", category) else ""
            why = ("你修改了一篇本來會自動發出的貼文" if event == "edited" else "你退回了一篇本來會自動發出的貼文")
            if permissions.revoke(aid, "auto_publish", scope, by="automatic", reason=why + "，改回每篇先給你看"):
                if not scope:
                    engine.store.update(aid, approval={"auto_publish": False, "simulated": False, "approved_at": None})
                engine.store.note(aid, "approval", f"{why}，{'這一類' if scope else '整個帳號'}改回每篇先給你看")

    def before_publish(self, assignment: dict, draft: dict, now: datetime) -> str:
        """The last look before a post goes out (M6 + freshness). '' = it may go; otherwise
        why it is held for the owner. Nothing here publishes or spends anything."""
        from app.assignments import permissions
        from app.media_library import index

        aid = int(assignment["id"])
        platform = self.platform(assignment)
        plan = draft.get("plan") or {}
        cal = plan.get("calendar") or {}
        category = str(cal.get("category") or "")
        by_owner, by_sim = bool(draft.get("approved_by_owner")), bool(draft.get("approved_by_simulation"))
        if account_guard.paused(platform):
            why = f"{PLATFORM_NAMES.get(platform, platform)} 帳號有安全警告，自動操作暫停中，這篇沒有發"
            engine.pause(aid, why + "；請你看過帳號再恢復", kind=self._platform_pause_kind(platform))
            return why
        for e in memory.rejected_subjects(aid, slot=str(draft.get("slot") or "")):
            if planner.similarity(draft.get("text") or "", e.get("text") or "") >= planner.SIMILAR:
                return f"和你 {str(e.get('slot') or '')[5:10]} 退回的那篇太像，退回過的內容不會發"
        if cal.get("kind") in ("news", "occasion") and not permissions.allows(aid, "category", category):
            return f"「{category.replace('|', '的')}」這一類主題的同意已經收回，這篇沒有發"
        if not (by_owner or by_sim) and not permissions.auto_publish_allowed(aid, category):
            return "自動發布的授權已經收回，這篇要你核准才會發"
        if not (by_owner or by_sim):
            ended = self._authorization_problem(assignment, now)
            if ended:
                return ended
        spec = assignment.get("spec") or {}
        owners_words = [plan.get("topic") or "", *(spec.get("topics") or []), spec.get("audience") or "", spec.get("account") or ""]
        checked = content_check.check(draft.get("text") or "", draft.get("sources") or [],
                                      owners_words=owners_words, title=draft.get("title") or "")
        has_facts = bool(draft.get("has_facts")) or bool(checked["claims"])
        from app.reasoning import evidence

        # The cited answer is the post only while the text is still what was written; a text
        # changed afterwards (by anyone) is read as it is now, without the old citations.
        if draft.get("answer") and evidence.assemble(draft["answer"]) == ((draft.get("title") or "").strip(),
                                                                          (draft.get("text") or "").strip()):
            ev = evidence.check_answer(draft["answer"], draft.get("given_sources") or [], owners_words=owners_words)
            checked = {**checked, "unverified": ev["blocked"], "review": ev["review"]}
            has_facts = bool(draft.get("has_facts")) or ev["has_facts"]
        if checked["unverified"] and not by_owner:
            return f"有 {len(checked['unverified'])} 句事實查不到根據（「{checked['unverified'][0][:30]}」），要你看過才會發"
        if checked["review"] and not by_owner:
            # A simulated approval is not enough: disagreeing sources, rumours and undecided
            # matters go out only with the owner's own yes.
            return f"有 {len(checked['review'])} 句內容忠實但不能自動發布（「{checked['review'][0][:30]}」），要你本人核准才會發"
        if has_facts and not by_owner:
            return "這篇有事實內容，一定要你本人核准才會發（模擬核准和自動發布授權都不算）"
        if cal.get("kind") in ("news", "occasion"):
            from app.social import research_link

            fresh = research_link.freshness_now(assignment, plan, datetime.fromisoformat(str(draft["slot"])),
                                                now=now.timestamp())
            if not fresh["ok"]:
                return f"發布前的時效檢查沒過（{fresh['status_zh']}）：{fresh['why']}"
        folders = permissions.granted_scopes(aid, "media_folder")
        banned = permissions.granted_scopes(aid, "media_block")
        for m in draft.get("media") or []:
            name = Path(m).name
            if m in banned:
                return f"你說過不要用「{name}」"
            if not any(Path(m).is_relative_to(Path(f)) for f in folders):
                return f"「{name}」所在的資料夾已經不在授權範圍"
            same, why = index.still_the_same(m)
            if not same:
                return f"素材「{name}」{why}"
        if draft.get("media_first_use") and not (by_owner or by_sim):
            return f"「{Path(draft['media'][0]).name}」是第一次使用，要你核准這篇才會發"
        return ""

    @staticmethod
    def _authorization_problem(assignment: dict, now: datetime) -> str:
        """The owner's yes named a Page, a subject, a rhythm and an end. '' while this post is
        inside all of them; otherwise the permission is taken back and the post waits."""
        from app.assignments import commands, permissions

        aid = int(assignment["id"])
        approval = assignment.get("approval") or {}
        until = approval.get("until")
        why = ""
        if until and now.timestamp() > float(until):
            day = datetime.fromtimestamp(float(until), now.tzinfo).strftime("%m/%d")
            why = f"自動發布的授權在 {day} 到期了，這篇沒有發；要繼續的話說「{assignment['title']}可以自動發」，我再跟你確認一次"
        else:
            changed = commands.scope_changes(assignment)
            if changed:
                why = (f"{'、'.join(changed)}和你授權自動發布時不一樣了，那次授權不再適用，這篇沒有發；"
                       f"要繼續的話說「{assignment['title']}可以自動發」，我再跟你確認一次")
        if why:
            permissions.revoke(aid, "auto_publish", "", by="automatic", reason=why[:160])
            engine.store.update(aid, approval={"auto_publish": False, "simulated": False, "approved_at": None})
            engine.store.note(aid, "approval", why[:200])
        return why

    @staticmethod
    def _authorization_used(assignment: dict, draft: dict) -> dict[str, Any]:
        """Under what permission this post goes out (for the run's record)."""
        approval = assignment.get("approval") or {}
        return {"by": "owner_approved_this_post" if draft.get("approved_by_owner") else
                      "simulated_approval" if draft.get("approved_by_simulation") else "auto_publish",
                "approved_at": approval.get("approved_at"), "until": approval.get("until"),
                "scope": approval.get("scope") or {}}

    def execute(self, assignment: dict, draft: dict) -> dict[str, Any]:
        from app.runtime import run_ledger

        platform = self.platform(assignment)
        spec = assignment.get("spec") or {}
        publisher = spec.get("publisher", "mock")
        if publisher not in ("mock", "visible"):
            return {"status": engine.FAILED, "message": "第 1 階段只會發到本機的模擬平台，真實平台還沒開放"}
        if account_guard.paused(platform):
            return {"status": engine.FAILED, "message": f"{PLATFORM_NAMES.get(platform, platform)} 的自動操作暫停中，沒有發",
                    "pause": f"{PLATFORM_NAMES.get(platform, platform)} 的自動操作暫停中",
                    "pause_kind": self._platform_pause_kind(platform) if publisher == "visible" else ""}
        if publisher == "visible":
            return self._execute_on_screen(assignment, draft)
        run_ledger.mark_outward("publish")                    # written down BEFORE it goes out
        result = mock_platform.publish(platform, str(spec.get("account") or ""), draft.get("text") or "",
                                       draft.get("media") or [])
        if not result.get("ok"):
            error = result.get("error")
            if error in ("account_restricted", "login_required"):
                reason = "平台顯示帳號受限" if error == "account_restricted" else "排程執行時被要求重新登入"
                account_guard.pause(platform, reason, result.get("message", ""))
                return {"status": engine.FAILED, "message": result.get("message", ""), "not_sent": True,
                        "pause": f"{reason}，已暫停這個長期任務；請你看過帳號再恢復。"}
            # The platform answered with a plain refusal: nothing went out.
            return {"status": engine.FAILED, "message": result.get("message") or "發送失敗", "not_sent": True}
        seen = mock_platform.find(platform, result["post_id"])
        if not seen:
            return {"status": engine.UNCERTAIN, "post_id": result["post_id"],
                    "message": "按了發布，但讀回時沒看到這篇；不會自己再發一次，請你看一下"}
        return {"status": engine.DONE, "post_id": result["post_id"],
                "message": f"已在模擬的 {PLATFORM_NAMES.get(platform, platform)} 讀回這篇（id {result['post_id']}）"}

    # ── the visible computer (M9 first milestone) ──────────────────────────────────
    @staticmethod
    def destination(assignment: dict) -> dict:
        spec = assignment.get("spec") or {}
        d = dict(spec.get("destination") or {})
        d.setdefault("platform", spec.get("platform") or "facebook")
        d.setdefault("name", spec.get("account") or "")
        d.setdefault("kind", "account" if d["platform"] in ("instagram", "threads") else "page")
        return d

    @staticmethod
    def _evidence_dir(assignment: dict, draft: dict) -> Path:
        from app import paths

        slot = str(draft.get("slot") or "")[:16].replace(":", "").replace("T", "_")
        return Path(paths.DATA_ROOT) / "assignments" / "screen_evidence" / f"{assignment['id']}_{slot}"

    def _execute_on_screen(self, assignment: dict, draft: dict) -> dict[str, Any]:
        """Post through the visible browser in a window of the job's own, in the mode this
        destination allows (app/social/destinations). Only the local mock website in this
        milestone (real platforms are refused by the publisher)."""
        from app.browser import job_window
        from app.runtime import run_ledger
        from app.social import destinations
        from app.social import visible_publisher as vp

        dest = self.destination(assignment)
        platform = self.platform(assignment)
        if not destinations.bound(dest):
            # A name the owner typed is not an account 小言 has checked on screen: nothing is
            # published for it, whatever was authorised (Phase 3, 2026-12-09).
            return {"status": engine.HELD, "handoff": True, "unbound": True,
                    "message": (f"「{dest.get('name') or assignment['title']}」還沒有正式綁定（還沒在畫面上核對過這個身分），"
                                "這篇只準備了草稿、沒有發布")}
        mode = destinations.effective_mode(dest)
        if mode == destinations.DRAFT_ONLY:
            return {"status": engine.HELD, "handoff": True,
                    "message": "這個目的地只由小言準備草稿：草稿已經好了，請你自己貼上發佈"}
        if not vp.is_local(str(dest.get("entry_url") or "")):
            return {"status": engine.FAILED, "not_sent": True,
                    "message": "這個階段只會在本機的模擬網站上用畫面操作，真實平台還沒開放"}
        from app.social import observation

        if not observation._visible_runtime():
            # Only the visible browser on this desktop: a background test browser would be
            # operated where nobody sees it (M9-C, found live).
            return {"status": engine.FAILED, "not_sent": True,
                    "message": "瀏覽器設定不是「看得見的瀏覽器」，沒有操作；這件事要在畫面上做"}
        from app.assignments import permissions

        who = str(dest.get("identity") or dest.get("name") or "")
        confirmed = permissions.identity_confirmed(assignment["id"], who,
                                                   real_platform=not vp.is_local(str(dest.get("entry_url") or "")))
        # What this run is, written with the run itself before anything is opened: who it
        # must act as, and under what permission. The publisher adds what it checked.
        run_ledger.note_evidence(job_id=run_ledger.current(), platform=platform,
                                 destination_kind=str(dest.get("kind") or ""), expected_identity=who,
                                 authorization=self._authorization_used(assignment, draft),
                                 stage="started", stage_at=time.time())

        def keep(stage: str, info: dict) -> None:
            run_ledger.note_evidence(**{**info, "stage": stage, "stage_at": time.time()})

        with job_window.window(profile_dir=destinations.browser_profile(dest)) as win:
            if not win.get("ok"):
                return {"status": engine.RETRY,
                        "message": f"沒能開一個自己的瀏覽器視窗（{win.get('reason')}），還沒操作"}
            _TEST_HOOKS.get("window_opened", lambda handle: None)(win["handle"])
            out = vp.publish(destination=dest, text=draft.get("text") or "", media=draft.get("media") or [],
                             on_progress=keep,
                             evidence_dir=self._evidence_dir(assignment, draft), label=f"post{assignment['id']}",
                             window=win["handle"], owner_presses=mode == destinations.OWNER_PRESSES,
                             identity_confirmed=confirmed,
                             owner_wait_s=float((assignment.get("spec") or {}).get("owner_wait_s") or 120),
                             before_press=lambda: (_TEST_HOOKS.get("before_press", lambda: None)(),
                                                   run_ledger.mark_outward("publish")),
                             after_press=_TEST_HOOKS.get("after_press"),
                             after_typed=_TEST_HOOKS.get("after_typed"))
        status = out["status"]
        evidence = {"screens": out.get("screens", []), "stage": out.get("stage", ""),
                    "steps": len(out.get("steps") or []), "pressed_by": out.get("pressed_by", ""),
                    "identity": out.get("identity") or {}}
        if out.get("identity_contradicted") and confirmed:
            # The screen named another account: the owner's confirmation no longer holds.
            permissions.revoke(assignment["id"], "identity", who, by="automatic",
                               reason="畫面上出現別的帳號：" + str(out.get("message") or "")[:120])
        if out.get("wrong_account"):
            # The browser is signed in to an account that is not the authorised one. Stopped
            # at the first time, not at the second: this assignment pauses, so does the
            # platform (every assignment there is on the same sign-in), and the owner's
            # confirmation of the identity no longer holds. Nothing was typed.
            shown = str(out.get("seen_identity") or "")
            permissions.revoke(assignment["id"], "identity", who, by="automatic",
                               reason="登入的帳號不是授權的帳號：" + str(out.get("message") or "")[:120])
            account_guard.pause(platform, "登入的帳號不是這個任務授權的帳號",
                                (f"畫面上是「{shown}」，不是「{who}」" if shown else str(out.get("message") or ""))[:80],
                                kind=account_guard.WRONG_ACCOUNT)
            return {"status": engine.HELD, "handoff": True, "wrong_account": True, "message": out["message"],
                    "screen": evidence, "pause_kind": "wrong_account",
                    "pause": (f"{out['message']}。已暫停這個長期任務和 {PLATFORM_NAMES.get(platform, platform)} 的自動操作；"
                              f"請改用管理「{who}」的帳號登入，再說「恢復」。恢復後第一篇會先在畫面上重新核對身分")}
        if status == vp.BLOCKED and out.get("stage") == "identity":
            # Not readable, or two identities at once: stopped, and said as what it is - the
            # account could not be told, which is not the same as a wrong account.
            return {"status": engine.HELD, "handoff": True, "identity_unreadable": True, "screen": evidence,
                    "message": f"暫時看不出這篇會用哪個身分發出（{out['message']}），沒有輸入任何內容；這一篇先停下來"}
        if status in (vp.PUBLISHED, vp.ALREADY):
            return {"status": engine.DONE, "message": out["message"], "screen": evidence}
        if status == vp.SUBMITTED:
            return {"status": engine.SUBMITTED, "message": out["message"], "screen": evidence}
        if status == vp.NOT_SENT:
            return {"status": engine.FAILED, "not_sent": True, "message": out["message"], "screen": evidence}
        if status == vp.NEEDS_OWNER:
            pause = ""
            if out.get("pause"):
                # A verification is a SECURITY pause (the owner's go-ahead alone does not lift
                # it); a warning or a plain sign-in page pauses as before.
                account_guard.pause_for_wall(platform, str(out["pause"]), out["message"][:80])
                pause = f"{out['message']}；已暫停這個目的地，請你處理後再恢復"
            return {"status": engine.HELD, "handoff": True, "message": out["message"], "pause": pause,
                    "pause_kind": self._wall_kind(str(out.get("pause") or "")) if pause else "",
                    "screen": evidence}
        if status == vp.WINDOW_LOST:
            return {"status": engine.RETRY, "message": out["message"], "screen": evidence}
        if status == vp.BLOCKED:
            return {"status": engine.FAILED, "not_sent": True, "message": out["message"], "screen": evidence}
        if status == vp.OWNER_TO_PRESS:
            doubt = "" if (out.get("identity") or {}).get("strength") == "strong" else (
                "；另外畫面上只看得到這個帳號的大頭貼，沒有明確寫出發文帳號，按之前請先確認身分")
            return {"status": engine.UNCERTAIN, "look_again": True, "screen": evidence,
                    "message": "貼文已放進發文框等你按，但在等待時間內沒看到你按發佈；為了不重複，小言不會再放一次，請你看一下"
                               + doubt}
        return {"status": engine.UNCERTAIN, "look_again": bool(out.get("look_again", True)),
                "message": out["message"], "screen": evidence}

    def reconcile(self, assignment: dict, draft: dict) -> dict[str, Any] | None:
        """The press may have happened but its result was not seen (a run cut off, a window
        lost, a page that never answered). LOOK at the destination on screen - nothing is
        typed or pressed - and decide from evidence, never from hope:

          * the account on screen NOW is another one        → uncertain, and the wrong-account pause;
          * the post is there AND the run's own record says its identity was confirmed
            on screen before the press                       → done (or submitted for review);
          * the post is there but that record is missing     → uncertain: 「identity evidence
            missing」 - a post seen on the page is not proof of who posted it;
          * the post is not there, or the page cannot be read → None (the engine keeps it
            uncertain). Never posted again in any case."""
        spec = assignment.get("spec") or {}
        if spec.get("publisher") != "visible":
            return None
        from app.assignments import permissions
        from app.browser import job_window
        from app.runtime import run_ledger
        from app.social import destinations
        from app.social import visible_publisher as vp

        dest = self.destination(assignment)
        platform = self.platform(assignment)
        who = str(dest.get("identity") or dest.get("name") or "")
        kept = run_ledger.evidence(run_ledger.occurrence_key(f"assignment:{assignment['id']}",
                                                             str(draft.get("slot") or "")))
        with job_window.window(profile_dir=destinations.browser_profile(dest)) as win:
            if not win.get("ok"):
                return None
            seen = vp.find_on_screen(dest, draft.get("text") or "", window=win["handle"],
                                     evidence_dir=self._evidence_dir(assignment, draft))
        if seen.get("seen") is None:
            return None
        now_account = str(seen.get("account_now") or "unreadable")
        identity = {"expected": who, "strength": str(kept.get("identity_how") or "none"),
                    "checked_at": kept.get("identity_at"), "stage_reached": str(kept.get("stage") or ""),
                    "account_after_restart": now_account}
        if now_account == "another":
            shown = str(seen.get("account_now_shown") or "")
            permissions.revoke(assignment["id"], "identity", who, by="automatic",
                               reason="重新打開後畫面上是別的帳號")
            account_guard.pause(platform, "登入的帳號不是這個任務授權的帳號",
                                (f"畫面上是「{shown}」，不是「{who}」" if shown else "畫面上是別的帳號")[:80],
                                kind=account_guard.WRONG_ACCOUNT)
            why = (f"重新打開後，畫面上的帳號是「{shown or '別的帳號'}」，不是「{who}」，無法確認上次那篇的結果；"
                   "沒有再發一次，請你看一下")
            return {"status": engine.UNCERTAIN, "identity_evidence": "account_changed", "wrong_account": True,
                    "message": why, "screen": {"identity": identity}, "pause_kind": "wrong_account",
                    "pause": (f"{why}。已暫停這個長期任務和 {PLATFORM_NAMES.get(platform, platform)} 的自動操作；"
                              f"請改用管理「{who}」的帳號登入，再說「恢復」")}
        if not seen.get("seen"):
            return None
        confirmed_before = (str(kept.get("identity_how") or "") == "strong"
                            and str(kept.get("identity_seen") or "").strip() == who.strip() and bool(who.strip())
                            and str(kept.get("stage") or "") in ("pressing", "pressed"))
        if not confirmed_before:
            return {"status": engine.UNCERTAIN, "identity_evidence": "missing", "screen": {"identity": identity},
                    "message": (f"這篇在「{dest.get('name') or who}」的畫面上看得到，但中斷前核對發文身分的紀錄不完整，"
                                "不能確認當時是用哪個身分發的（身分證據不足）；沒有再發一次，請你看一下")}
        at = time.strftime("%H:%M", time.localtime(float(kept.get("identity_at") or 0)))
        now_words = "重開後畫面也是這個身分" if now_account == "same" else "重開後畫面讀不到目前身分"
        proof = f"（中斷前 {at} 已在畫面上核對發文身分是「{who}」；{now_words}）"
        if seen.get("pending"):
            return {"status": engine.SUBMITTED, "identity_evidence": "kept", "screen": {"identity": identity},
                    "message": "結果原本不清楚；重新打開後在畫面上看到這篇已送出、在等管理員審核，沒有再發一次" + proof}
        return {"status": engine.DONE, "identity_evidence": "kept", "screen": {"identity": identity},
                "message": "結果原本不清楚；重新打開後在畫面上確認這篇已經發出，沒有再發一次" + proof}

    @staticmethod
    def _wall_kind(reason: str) -> str:
        """The page's wall, as a kind of safety pause."""
        if reason in account_guard.CHALLENGE_REASONS:
            return "security_challenge"
        return "account_warning" if reason == "account_warning" else "sign_in"

    @staticmethod
    def _platform_pause_kind(platform: str) -> str:
        """Why the PLATFORM is paused now, as a kind of safety pause for an assignment that is
        paused along with it. A record that cannot be read is the careful case."""
        entry = account_guard.paused(platform) or {}
        kind = str(entry.get("kind") or "")
        if kind == account_guard.SECURITY_CHALLENGE or entry.get("awaiting_account_check") or not entry.get("reason"):
            return "security_challenge"
        if kind == "wrong_account":
            return "wrong_account"
        return "sign_in" if "登入" in str(entry.get("reason") or "") else "account_warning"

    def verify_for_resume(self, assignment: dict, held: dict) -> dict[str, Any]:
        """The owner asked to go on after a pause made because of the account. LOOK first -
        nothing is typed or pressed, no picture goes to any model - and say yes only when:

          * the destination is tied to its page (a name alone has nothing to look at);
          * the platform is not held for an account security verification (that hold is
            lifted by the platform's own account check, never from here);
          * the page opens with no sign-in, verification or warning on it;
          * the page itself names who posts, and it is this assignment's identity. An
            avatar alone, or a name that cannot be read, confirms nothing.

        Anything else: {'ok': False, 'message': why} and the assignment stays paused."""
        spec = assignment.get("spec") or {}
        if spec.get("publisher") != "visible":
            return {"ok": True, "message": "模擬平台的任務：沒有畫面可核對"}
        from app.browser import job_window
        from app.social import destinations, observation
        from app.social import visible_publisher as vp

        dest = self.destination(assignment)
        platform = self.platform(assignment)
        name = PLATFORM_NAMES.get(platform, platform)
        who = str(dest.get("identity") or dest.get("name") or "")
        if not destinations.bound(dest):
            return {"ok": False, "message": (f"「{dest.get('name') or assignment['title']}」還沒有正式綁定，"
                                             "沒有可以核對身分的頁面；維持暫停")}
        entry = account_guard.paused(platform) or {}
        if entry:
            # The platform's own pause comes first and is never lifted from here: resuming one
            # assignment does not resume the platform, and the other way round.
            if entry.get("kind") == account_guard.WRONG_ACCOUNT:
                return {"ok": False, "message": (
                    f"{name} 還因為「登入的不是授權的帳號」暫停中。請改用正確的帳號登入，再說「恢復 {name} 自動發文」，"
                    "小言會先重新核對是不是你確認過的帳號；那一步通過之後，才能恢復這個任務")}
            if entry.get("kind") == account_guard.SECURITY_CHALLENGE or entry.get("awaiting_account_check") \
                    or not entry.get("reason"):
                return {"ok": False, "message": (
                    f"{name} 還在帳號安全驗證的暫停中。請先在官方頁面完成驗證，再說「恢復 {name} 自動發文」，"
                    "小言會先重新核對帳號；那一步通過之後，才能恢復這個任務")}
            return {"ok": False, "message": (
                f"{name} 的自動操作還因為「{entry.get('reason')}」暫停中。請先看過帳號，說「恢復 {name} 自動發文」，"
                "再恢復這個任務")}
        if not observation._visible_runtime():
            return {"ok": False, "message": "現在沒有看得見的瀏覽器可以核對帳號；維持暫停"}
        with job_window.window(profile_dir=destinations.browser_profile(dest)) as win:
            if not win.get("ok"):
                return {"ok": False, "message": f"沒能開自己的瀏覽器視窗來核對帳號（{win.get('reason')}）；維持暫停"}
            seen = vp.find_on_screen(dest, "", window=win["handle"])
        if seen.get("seen") is None:
            wall = str(seen.get("wall") or "")
            if wall in account_guard.CHALLENGE_REASONS or wall == "account_warning":
                account_guard.pause_for_wall(platform, wall, str(seen.get("message") or "")[:80])
            return {"ok": False, "message": f"恢復前重新看了一次畫面：{seen.get('message') or '頁面沒有打開'}；維持暫停"}
        now, strength = str(seen.get("account_now") or ""), str(seen.get("account_now_strength") or "")
        if now == "another":
            return {"ok": False, "message": (f"恢復前重新看了一次畫面：發文身分是「{seen.get('account_now_shown') or '別的帳號'}」，"
                                             f"不是「{who}」；維持暫停")}
        if now != "same":
            return {"ok": False, "message": f"恢復前重新看了一次畫面：讀不到目前的發文身分，無法確認是「{who}」；維持暫停"}
        if strength != "strong":
            return {"ok": False, "message": (f"恢復前重新看了一次畫面：只看得到「{who}」的大頭貼，畫面沒有明確寫出發文身分；"
                                             "不能只憑大頭貼確認帳號，維持暫停")}
        return {"ok": True, "identity": who,
                "message": f"恢復前重新核對過：在「{dest.get('name') or who}」的頁面上，畫面明確標示發文身分是「{who}」，"
                           "沒有登入、驗證或帳號警告"}

    def after_run(self, assignment: dict, ok: bool) -> str:
        """Two failures in a row pause the platform; returns the pause reason, if any."""
        platform = self.platform(assignment)
        account_guard.note_run(platform, ok=ok)
        info = account_guard.paused(platform)
        return str(info.get("reason")) if info and not ok else ""


# Tests only: stop the process right after the press, to prove recovery after a crash.
_TEST_HOOKS: dict[str, Any] = {}

engine.register("social", SocialHandler())
