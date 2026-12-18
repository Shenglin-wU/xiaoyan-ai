"""「只填文字、不發布」 - the one place a controlled session puts text on a page (2026-12-09).

The read-only observation module (app/social/observation.py) never types: this module holds
the guard that may, and the two steps that use it. A session reaches them only at level
`fill_draft`, which needs the owner's own acknowledgement for exactly this and the owner's
own one-line text in the consent.

What happens, in order:

  1. (observation) the page is looked at; the composer entry is pressed once; the opened
     composer is looked at.
  2. `fill`        - the formal check (app/social/page_composer.identity): the bound address,
                     the Page view seen before the composer was opened, the composer's author
                     line. Not VERIFIED → the composer this session opened is closed with Esc
                     and the session stops; nothing is typed. Then the ONE field of the
                     composer is found; none or several → the same stop, and nothing is
                     pressed to look for one. Then the owner's text is typed into that field,
                     once, through `FillGuard`.
  3. `look_filled` - the screen is read again and the screen decides: the text must be in the
                     composer's field and in no other field, and the screen must still be the
                     verified Page. The composer's buttons are READ (label, enabled or not).

After the text is typed the guard allows reading only: no click, no key, no page. Esc on a
composer that holds text asks about discarding it - that is the owner's to answer. So every
way this can end is a state that is said in `left_on_screen`:

  the draft is in the composer, not published, nothing pressed     (finished)
  nothing was typed; the composer was closed / was left as it was   (held before typing)
  the text was typed and something is not as it should be          (held; nothing more done)

Nothing here presses a button of a composer. `browser_commit_action` is never called.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from app.social import observation, page_composer, recognize
from app.social.observation import ActionRefused, ReadOnlyGuard

TYPE_TOOL = "browser_type"
SETTLE_S = 1.0                         # after typing, before the screen is read


class FillGuard(ReadOnlyGuard):
    """The read-only guard, plus ONE call that types the owner's own words into the ONE field
    found for them. After that call it lets nothing through but reading."""

    typed = False
    fill: tuple[str, str] | None = None

    def allow_fill(self, ref: str, text: str) -> None:
        if self.level not in observation.FILL_LEVELS:
            raise ActionRefused("這個等級不能填文字")
        if self.typed or self.fill:
            raise ActionRefused("文字只能填一次")
        if not str(ref or "") or observation.draft_problem(text):
            raise ActionRefused("沒有可以填的輸入框或文字")
        self.fill = (str(ref), str(text))

    def _why_not(self, tool: str, args: dict) -> str:
        if tool in self.READING:
            return ""
        if self.typed:
            # Text is in the composer: a click, a key or another page now could send it or
            # throw it away. From here on the session only reads.
            return "文字已經填進去了，之後只看、不再點也不再按任何鍵"
        if tool == TYPE_TOOL:
            if self.level not in observation.FILL_LEVELS or not self.fill:
                return "這個等級不能打字"
            if set(args) - {"target_ref", "text"}:
                return "填文字時不能帶其他參數"
            if (str(args.get("target_ref") or ""), str(args.get("text") or "")) != self.fill:
                return "只能把同意的那段文字填進辨識出來的發文框"
            return ""
        return super()._why_not(tool, args)

    def _did(self, tool: str) -> None:
        super()._did(tool)
        if tool == TYPE_TOOL:
            self.fill, self.typed = None, True           # one fill; after it nothing but reading


@dataclass
class Context:
    """What a step needs from the session that runs it."""

    guard: Any
    session: dict
    consent: dict
    expected: dict
    bound: dict
    first_obs: dict
    last_obs: dict
    real: bool
    observe: Callable[[str], dict]
    evidence: Callable[[dict, dict, dict], dict]
    close_before_typing: Callable[[list], None]


def fill(ctx: Context) -> list[str] | None:
    """The check, the one field, the one fill. Returns the reasons to stop, or None to go on."""
    s = ctx.session
    # Before a character is typed: the bound address, the Page view seen before the composer
    # was opened, and the composer's own author line - all three.
    check = page_composer.identity(ctx.first_obs, ctx.last_obs, ctx.bound)
    s["page_identity"] = check
    if check["status"] != page_composer.VERIFIED:
        reasons = ["page_identity_" + check["status"], *check["reasons"]]
        ctx.close_before_typing(reasons)
        s["left_on_screen"] = "nothing_was_typed"
        return reasons
    target = page_composer.box(ctx.last_obs.get("elements") or [], str(ctx.last_obs.get("containment") or ""))
    if target["status"] != "found":
        # No single field to type into: nothing is pressed to look for one.
        reasons = ["composer_box_" + target["status"]]
        ctx.close_before_typing(reasons)
        s["left_on_screen"] = "nothing_was_typed"
        return reasons
    text = str(ctx.consent.get("draft_text") or "")
    ctx.guard.allow_fill(target["ref"], text)
    done = ctx.guard(TYPE_TOOL, {"target_ref": target["ref"], "text": text})
    s["fill"] = {"characters": len(text), "tool_success": bool(getattr(done, "success", False)),
                 "tool_verified": bool(getattr(done, "verified", False)),
                 "tool_error": str(getattr(done, "error_type", "") or "")}
    data = getattr(done, "data", None) or {}
    top = data.get("on_top") if isinstance(data.get("on_top"), dict) else {}
    why = {k: v for k, v in {"reason": str(data.get("reason") or ""), "on_top_state": str(top.get("state") or ""),
                             "on_top_reason": str(top.get("reason") or ""), "covered_by_role": str(top.get("by_role") or ""),
                             "blocked_by_a_dialog": bool(data.get("blocked_by"))}.items() if v}
    if why and not s["fill"]["tool_success"]:
        s["fill"]["refused_because"] = why                  # kinds only: what was in the way, never its words
    s["left_on_screen"] = "text_was_typed_and_the_screen_has_not_been_read_yet"
    if ctx.real:
        time.sleep(SETTLE_S)
    return None


_LEFT = {"in_the_box_line_breaks_not_read": "every_character_is_in_the_composer_but_its_line_breaks_could_not_be_read_back_nothing_was_pressed",
         "in_the_box_with_other_text": "the_composer_holds_the_text_among_other_characters_nothing_was_pressed",
         "in_another_field": "the_text_is_in_another_field_nothing_was_pressed",
         "not_in_the_box": "the_text_is_not_in_the_composer_nothing_was_pressed",
         "unreadable": "text_was_typed_but_the_composer_could_not_be_read_back",
         "no_box": "the_composer_is_no_longer_there"}


def look_filled(ctx: Context) -> list[str] | None:
    """Whatever the typing reported: the screen is read and the screen decides."""
    s = ctx.session
    ctx.last_obs = ctx.observe("look_filled")
    text = str(ctx.consent.get("draft_text") or "")
    # Walls and warnings are looked for in what the PAGE says, not in the words just typed.
    cleaned = page_composer.without_own_words(ctx.last_obs, text)
    rec = recognize.recognize(cleaned, ctx.expected)
    names = [ctx.expected["identity"], *ctx.expected["identity_aliases"], ctx.expected["group_name"],
             ctx.expected["manager_account"]]
    masked = recognize.redacted(rec, names=names)
    again = page_composer.identity(ctx.first_obs, ctx.last_obs, ctx.bound)
    composer = page_composer.state(ctx.last_obs.get("elements") or [], names, text,
                                   str(ctx.last_obs.get("containment") or ""))
    where = (composer.get("text") or {}).get("verdict") or "no_box"
    found = {"step": "look_filled", "at": time.time(), **masked, "page_identity": again,
             "composer": composer, "evidence": ctx.evidence(ctx.last_obs, rec, masked)}
    if rec.get("challenges"):
        found["wall_evidence"] = page_composer.wall_evidence(cleaned, text)
    s["findings"].append(found)
    if "look_filled" not in s["done"]:
        s["done"].append("look_filled")
    walls = [r for r in rec.get("hold_reasons") or [] if str(r).startswith(("needs_owner", "account_warning"))]
    if walls:
        s["left_on_screen"] = "text_was_typed_then_a_wall_or_warning_appeared_nothing_more_was_done"
        return walls
    if where != "in_the_box":
        s["left_on_screen"] = _LEFT.get(where, where)
        return ["fill_" + where]
    if again["status"] != page_composer.VERIFIED:
        s["left_on_screen"] = "the_text_is_in_the_composer_but_the_screen_is_no_longer_verified"
        return ["screen_changed_after_fill", *again["reasons"]]
    s["left_on_screen"] = "the_draft_is_in_the_composer_not_published_nothing_was_pressed"
    return None


STEPS: dict[str, Callable[[Context], list[str] | None]] = {"fill": fill, "look_filled": look_filled}
