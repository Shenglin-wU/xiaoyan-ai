"""Step 3 (2026-12-13): after 「只填文字」, ONE press on the composer's 「繼續／下一步」 and a look
at the page it leads to - then nothing more.

Kept apart from app/social/draft_fill.py on purpose: that module can type once and never
clicks (a test holds it to that). This one adds exactly one click, and only:

  - after the fill was read back exactly, the screen still the verified Page and no wall
    (draft_fill.look_filled returned nothing to stop for);
  - on the ONE button of the composer (known by the accessibility tree) whose name is exactly
    「繼續」 or 「下一步」, enabled, never one that names publishing, sharing, scheduling or
    promoting (page_composer.continue_target / NEVER_PRESS_RE);
  - through the runtime, whose hit test refuses a covered button.

Afterwards the next page is read (page_composer.after_continue) and the session ends there:
a next page is recorded; a post that seems to have gone out, a press that changed nothing, a
composer that vanished or a wall is said as it is and held. Never pressed: 發佈, Enter, Esc,
or anything on the next page. `browser_commit_action` is never called.
"""

from __future__ import annotations

import time
from typing import Callable

from app.social import page_composer, recognize
from app.social.draft_fill import Context, FillGuard
from app.social.observation import ActionRefused


class ContinueGuard(FillGuard):
    """The fill guard, plus ONE press - after the text was typed and read back - on the ONE
    button of the composer named exactly 「繼續／下一步」. After that press: reading only."""

    pressed = False
    cont: str | None = None

    def allow_continue(self, ref: str, label: str) -> None:
        if self.level != CONTINUE_LEVEL:
            raise ActionRefused("這個等級不能按繼續")
        if not self.typed:
            raise ActionRefused("文字還沒填好，不能按繼續")
        if self.pressed or self.cont:
            raise ActionRefused("繼續只能按一次")
        if (str(label or "").strip().lower() not in page_composer.CONTINUE_LABELS
                or page_composer.NEVER_PRESS_RE.search(str(label or ""))):
            raise ActionRefused("只能按名稱就是「繼續」或「下一步」的按鈕")
        if not str(ref or ""):
            raise ActionRefused("沒有可以按的繼續按鈕")
        self.cont = str(ref)

    def _why_not(self, tool: str, args: dict) -> str:
        if tool in self.READING:
            return ""
        if (tool == "browser_click" and self.typed and not self.pressed and self.cont
                and set(args) <= {"target_ref"} and str(args.get("target_ref") or "") == self.cont):
            return ""
        if self.pressed:
            return "已經按過繼續了，之後只看、不再點也不再按任何鍵"
        return super()._why_not(tool, args)

    def _did(self, tool: str) -> None:
        super()._did(tool)
        if tool == "browser_click" and self.cont:
            self.cont, self.pressed = None, True         # one press; after it nothing but reading


CONTINUE_LEVEL = "fill_and_continue"


def press_continue(ctx: Context) -> list[str] | None:
    """Step 3 (2026-12-13): the ONE press on 「繼續／下一步」 - only after `look_filled` found the
    text exactly in the field, the screen verified and no wall. The button must be the one of
    its name inside the composer (by the accessibility tree), enabled, never one that names
    publishing; the press itself goes through the runtime, whose hit test refuses a covered
    button. Not found or refused: nothing is pressed and it stops there."""
    s = ctx.session
    target = page_composer.continue_target(ctx.last_obs.get("elements") or [], str(ctx.last_obs.get("containment") or ""))
    s["continue"] = {"target": {k: v for k, v in target.items() if k not in ("element", "ref")}}
    if target["status"] != "found":
        s["left_on_screen"] = "the_draft_is_in_the_composer_continue_was_not_pressed"
        return ["continue_" + target["status"]]
    ctx.guard.allow_continue(target["ref"], target["label"])
    done = ctx.guard("browser_click", {"target_ref": target["ref"]})
    data = getattr(done, "data", None) or {}
    s["continue"].update(pressed_label=target["label"], tool_success=bool(getattr(done, "success", False)),
                         tool_error=str(getattr(done, "error_type", "") or ""),
                         refused_because=str(data.get("reason") or ""))
    if not s["continue"]["tool_success"]:
        # The runtime refused it (covered, outside the dialog, moved): never tried again.
        s["left_on_screen"] = "the_draft_is_in_the_composer_continue_was_refused_nothing_else_was_pressed"
        return ["continue_refused"]
    s["left_on_screen"] = "continue_was_pressed_and_the_screen_has_not_been_read_yet"
    if ctx.real:
        time.sleep(CONTINUE_SETTLE_S)
    return None


CONTINUE_SETTLE_S = 1.5
_AFTER = {"second_page": "the_next_page_is_open_not_published_nothing_more_was_pressed",
          "unchanged": "continue_was_pressed_but_the_composer_did_not_change_it_was_not_pressed_again",
          "posted": "THE_POST_MAY_HAVE_GONE_OUT_continue_published_it_nothing_more_was_done",
          "gone": "the_composer_closed_after_continue_whether_it_was_posted_is_unclear"}


def look_after_continue(ctx: Context) -> list[str] | None:
    """Read the page 「繼續」 led to - and press nothing more. A next page is recorded and the
    session ends there; anything else is said as it is and held."""
    s = ctx.session
    before = ctx.last_obs.get("elements") or []
    ctx.last_obs = ctx.observe("look_after_continue")
    text = str(ctx.consent.get("draft_text") or "")
    names = [ctx.expected["identity"], *ctx.expected["identity_aliases"], ctx.expected["group_name"],
             ctx.expected["manager_account"]]
    cleaned = page_composer.without_own_words(ctx.last_obs, text)
    rec = recognize.recognize(cleaned, ctx.expected)
    masked = recognize.redacted(rec, names=names)
    after = page_composer.after_continue(before, ctx.last_obs.get("elements") or [], text, names,
                                         str(ctx.last_obs.get("containment") or ""))
    who = page_composer.author(ctx.last_obs.get("elements") or [], ctx.expected["identity"],
                               ctx.expected["identity_aliases"], str(ctx.last_obs.get("containment") or ""))
    found = {"step": "look_after_continue", "at": time.time(), **masked, "after_continue": after,
             "author_on_this_page": who.get("status"), "evidence": ctx.evidence(ctx.last_obs, rec, masked)}
    if rec.get("challenges"):
        found["wall_evidence"] = page_composer.wall_evidence(cleaned, text)
    s["findings"].append(found)
    if "look_after_continue" not in s["done"]:
        s["done"].append("look_after_continue")
    walls = [r for r in rec.get("hold_reasons") or [] if str(r).startswith(("needs_owner", "account_warning"))]
    if walls:
        s["left_on_screen"] = "continue_was_pressed_then_a_wall_or_warning_appeared_nothing_more_was_done"
        return walls
    s["left_on_screen"] = _AFTER.get(after["verdict"], after["verdict"])
    if after["verdict"] != "second_page":
        return ["after_continue_" + after["verdict"]]
    return None


STEPS: dict[str, Callable[[Context], list[str] | None]] = {
    "continue": press_continue, "look_after_continue": look_after_continue}
