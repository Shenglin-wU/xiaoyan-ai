"""Publishing a post through the VISIBLE browser (M9, owner 2026-11-16: 「小言 is an AI that
learns to use a computer to complete authorized work, not an integration layer between
APIs」; M9-B the same day: multi-step composers, identity switching, group rules and
approval, interruptions).

Every step goes through 小言's own computer-use tools (`tools.registry.dispatch`), the
same ones the conversation loop uses, on the owner's installed browser in a window of the
job's own (`browser.job_window`): browser_open_new_tab, browser_snapshot +
browser_read_page (Windows UI Automation), browser_click, browser_type,
browser_select_option, browser_upload_file (Windows' own file dialog),
browser_find_primary_commit_action + browser_commit_action, browser_press_key (reload).
This module has no network code: it cannot reach a platform except through the screen.

Not a fixed script. A real composer is several screens - a button that opens a dialog, an
identity to switch to, a picture chosen before the caption (Instagram), 「下一步」 pages, a
required choice (a group's topic) - and they differ between platforms and change over
time. So each round READS the screen and chooses the next action from what is there
(`_next_action`): stop for what is the owner's, switch to the destination's identity,
open the composer, type, attach, choose, go to the next page, publish. The words a
platform uses are DATA (`WORKFLOWS`); what to do next comes from the screen; a publish
button is taken only by its exact name and, when a dialog is open, only inside it.

What it never does: type a password, touch a CAPTCHA or a security check, accept rules or
terms (the owner's agreement), switch to any identity but the destination's own, press
publish twice for one post (`before_press` is written to the run ledger right before the
press; a post already on the destination is reported, not posted again; after an unclear
result it LOOKS again by reloading - it never presses again). The owner-presses mode
stops with everything in place and waits for the owner's own press.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

logger = logging.getLogger("xiaoyan.visible_publisher")

# What each platform's visible interface calls things (zh-TW / English). Data, not code.
WORKFLOWS: dict[str, dict[str, tuple[str, ...]]] = {
    "facebook": {
        "entry": ("在想些什麼", "撰寫貼文", "寫點什麼", "建立公開貼文", "what's on your mind", "write something",
                  "create post"),
        "box": ("在想些什麼", "撰寫貼文", "寫點什麼", "建立公開貼文", "what's on your mind", "write something"),
        "media": ("相片／影片", "相片/影片", "相片", "照片", "photo/video", "photo"),
        "publish": ("發佈", "發布", "post"),
        "next": ("下一步", "next"),
        "switch": ("切換身分", "切換個人檔案", "切換為", "switch profile"),
    },
    "instagram": {
        "entry": ("建立新貼文", "新貼文", "create new post", "new post"),
        "box": ("說明文字", "caption"),
        "media": ("從電腦選擇", "select from computer"),
        "publish": ("分享", "share"),
        "next": ("下一步", "next"),
        "switch": ("切換帳號", "switch accounts"),
    },
    "threads": {
        "entry": ("有什麼新鮮事", "新串文", "start a thread", "what's new"),
        "box": ("有什麼新鮮事", "新串文", "start a thread", "what's new"),
        "media": ("附加媒體", "attach media"),
        "publish": ("發佈", "發布", "post"),
        "next": (),
        "switch": ("切換帳號", "switch accounts"),
    },
}

# Who will post is read by app/social/recognize.identity_status (one rule with the
# read-only recognizer), checked before anything is typed or attached.
_FAILED_RE = re.compile(r"發[佈布]失敗|無法發[佈布]|請稍後再試|something went wrong|couldn.t post|try again", re.I)
_SHARED_RE = re.compile(r"貼文已分享|已發[佈布]|已分享|your post is now|post shared|posted", re.I)
_PENDING_RE = re.compile(r"等待(?:社團)?管理員(?:審核|核准)|待審核|pending (?:admin )?approval|awaiting approval", re.I)
_AGREE_RE = re.compile(r"同意|接受|agree|accept", re.I)
_RULES_RE = re.compile(r"規則|條款|政策|守則|rules|terms|guidelines|policy", re.I)
_HANDOFF = {"login_required": "畫面要求登入", "captcha_detected": "畫面出現機器人驗證（CAPTCHA）",
            "two_factor_required": "畫面要求雙重驗證", "verification_required": "畫面要求驗證身分",
            "security_check": "畫面出現安全檢查",
            # What the page read calls a verification since 2026-12-07 (a code by SMS or mail,
            # an authenticator, a security check). It was missing here, so a scheduled post
            # that met one went on looking for the composer instead of stopping for the owner.
            "security_challenge": "畫面要求帳號安全驗證（驗證碼或安全檢查）"}
_FIELD_ROLES = ("edit", "textbox", "document")
# A menu some platforms show before the composer (Instagram's 「建立」: 貼文 / 限時動態 / Reels).
_ENTRY_MENU = ("貼文", "post", "新貼文")
# Buttons that say 「not now」: an overlay is on the screen that is not the composer.
_NOT_NOW = ("稍後再說", "以後再說", "不用了", "略過", "不，謝謝", "不了，謝謝", "not now", "maybe later", "no thanks",
            "skip")
# A press that failed because the control moved between reading and pressing.
_MOVED = frozenset({"stale_element_ref", "element_not_found", "target_not_found", "not_found", "no_click_point",
                    "element_not_visible", "element_out_of_view"})
_PRESSABLE = ("button", "menuitem", "link", "tab")
_CHOICE_ROLES = ("combobox", "listbox", "list")

PUBLISHED = "published"                 # pressed, and the post is seen on the destination
SUBMITTED = "submitted"                 # pressed, seen waiting for the destination's own review
ALREADY = "already_published"           # it was already there: nothing pressed
UNCERTAIN = "uncertain"                 # pressed, result not seen - never pressed again
NOT_SENT = "not_sent"                   # the page itself said it failed, and a reload shows nothing
BLOCKED = "blocked"                     # stopped before anything went out (wrong identity, no composer…)
NEEDS_OWNER = "needs_owner"             # stopped for the owner: sign-in, CAPTCHA, warning, rules to agree
OWNER_TO_PRESS = "owner_to_press"       # everything in place; the owner presses (and did not, in time)
WINDOW_LOST = "window_lost"             # the job's window went away before the press

MAX_ROUNDS = 16                         # screens looked at for one post


class WindowLost(Exception):
    """The job's own browser window is gone: nothing more may be done (another window
    would be the owner's)."""


class Obstructed(Exception):
    """Something on screen lies over the control about to be pressed or typed into. Never
    clicked through, never dismissed: the post stops there."""

    def __init__(self, why: str, seen: Optional[dict] = None):
        super().__init__(why)
        self.why, self.seen = why, seen or {}


# What lies on top of a control (tests put a stand-in here; nothing else may).
def _default_hit_test(window: str, target: dict) -> dict[str, Any]:
    from app.browser import windows_uia_bridge

    return windows_uia_bridge.what_is_on_top(window, target.get("bounds"), str(target.get("name") or ""))


HIT_TEST: dict[str, Callable[[str, dict], dict]] = {"fn": _default_hit_test}


def is_local(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1") or host.endswith(".localhost") or host.endswith(".test")


def _plain(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _norm(text: str) -> str:
    return re.sub(r"[\s：:…\.。？?！!]+", "", text or "").lower()


def snippet(text: str, n: int = 24) -> str:
    """The words looked for on screen: the post's opening, without spacing."""
    return _plain(text)[:n]


# ── the live record (what the page shows while a post is being made) ─────────────
def _live_path() -> Path:
    from app import paths

    return Path(paths.DATA_ROOT) / "assignments" / "live_operation.json"


def live_operation() -> dict[str, Any]:
    try:
        return json.loads(_live_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


class _Run:
    def __init__(self, evidence_dir: Optional[Path], label: str, *, window: str = "",
                 destination: Optional[dict] = None):
        self.dir = Path(evidence_dir) if evidence_dir else None
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.label = label
        self.window = str(window or "")
        self.destination = destination or {}
        self.steps: list[dict[str, Any]] = []
        self.screens: list[str] = []
        self.started = time.time()
        self.state = "running"                  # "waiting_for_owner" while the owner is to press
        self.identity_state: Optional[dict] = None     # the post's own state, for the record
        self.identity_who = ""
        self._live({})

    def _alive(self) -> bool:
        if not self.window:
            return True
        try:
            import ctypes

            return bool(ctypes.windll.user32.IsWindow(int(self.window)))
        except Exception:  # noqa: BLE001 - unknown is taken as alive; the tools say more
            return True

    def _live(self, extra: dict) -> None:
        try:
            from app.files import atomic

            atomic.write_text(_live_path(), json.dumps({
                "label": self.label, "destination": {k: self.destination.get(k) for k in ("platform", "kind", "name")},
                "started_at": self.started, "updated_at": time.time(),
                "steps": [{"step": s.get("step"), "ok": s.get("ok", True), "tool": s.get("tool", ""),
                           "summary": s.get("summary") or s.get("why") or ""} for s in self.steps[-40:]],
                "screen": self.screens[-1] if self.screens else "", "state": self.state, **extra},
                ensure_ascii=False))
        except Exception:  # noqa: BLE001 - the live view is a courtesy
            pass

    def _ours(self) -> bool:
        """The browser window every action goes to is still the job's own (M9-D: another
        window made 「the window in use」 mid-way got the rest of the post's steps)."""
        if not self.window:
            return True
        try:
            from app.browser import runtime_router

            win = runtime_router._window_we_work_in() or {}
            return str(win.get("window_handle") or "") == self.window
        except Exception:  # noqa: BLE001 - not knowing is not ours
            return False

    def do(self, step: str, tool: str, args: dict) -> Any:
        from app.tools.registry import dispatch

        if not self._alive() or not self._ours():
            raise WindowLost(step)
        started = time.time()
        if tool == "browser_snapshot":
            # Never a picture model on social pages (2026-11-17): a read of a real page
            # sent a screenshot to Gemini while real AI was off. Accessibility only.
            args = {**args, "want_vision": False}
        r = dispatch(tool, args)
        data = r.data if isinstance(r.data, dict) else {}
        self.steps.append({"step": step, "tool": tool, "ok": bool(r.success), "executed": bool(r.executed),
                           "verified": bool(r.verified), "error": r.error_type or "",
                           "backend": str(data.get("active_backend") or ""),
                           "evidence": list(r.verification_evidence or []),
                           "summary": str(r.summary or "")[:160], "ms": int((time.time() - started) * 1000)})
        self._live({})
        return r

    def note(self, step: str, **info: Any) -> None:
        self.steps.append({"step": step, "tool": "", **info})
        self._live({})

    def screen(self, name: str) -> str:
        """A picture of the job's window as it is now (only that window, never the desktop)."""
        if not self.dir or not self._alive():
            return ""
        try:
            from app.browser import runtime_router
            from app.desktop import window_capture

            win = runtime_router._window_we_work_in() or {}
            handle = self.window or win.get("window_handle")
            if not handle:
                return ""
            cap = window_capture.capture_window(handle)
            if not cap.get("ok") or not cap.get("path"):
                return ""
            dest = self.dir / f"{len(self.screens) + 1:02d}_{self.label}_{name}.png"
            shutil.copyfile(cap["path"], dest)
            self.screens.append(str(dest))
            self._live({})
            return str(dest)
        except Exception as exc:  # noqa: BLE001 - a missing picture never stops the job
            logger.warning("screen capture failed: %s", exc)
            return ""

    def result(self, status: str, message: str, **extra: Any) -> dict[str, Any]:
        out = {"status": status, "message": message, "steps": self.steps, "screens": self.screens, **extra}
        if "identity" not in out and self.identity_state is not None:
            # Every result says who the screen showed as posting and how it was known - a
            # published post's record held no word of the account it was checked against.
            out["identity"] = {**_identity_summary(self.identity_state), "expected": self.identity_who,
                               "switch_attempts": int(self.identity_state.get("switched") or 0)}
        if self.dir:
            (self.dir / f"{self.label}_steps.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                                               encoding="utf-8")
        self._live({"state": "finished", "status": status, "message": message})
        return out


# ── reading the screen ───────────────────────────────────────────────────────────
def _elements(snap) -> list[dict]:
    """Every control of this read. The snapshot's groups are capped (20 a kind, for the
    model): a busy page lost its composer entry behind 45 shortcuts (M9-D, 40 of 84 kept).
    So the whole UIA read of the same page (`runtime_router.page_controls`) is used, with
    what the groups add (a field's value); the groups alone when there is no whole read."""
    groups = (snap.data or {}).get("groups") or {} if getattr(snap, "success", False) else {}
    capped = [e for items in groups.values() for e in (items or []) if isinstance(e, dict)]
    try:
        from app.browser import runtime_router

        whole = runtime_router.page_controls() if getattr(snap, "success", False) else []
    except Exception:  # noqa: BLE001 - the capped read still says something
        whole = []
    if not whole:
        return capped
    extra = {str(e.get("ref")): e for e in capped}
    merged = [{**e, **{k: v for k, v in (extra.get(str(e.get("ref"))) or {}).items() if k in ("value", "enabled")}}
              for e in whole]
    have = {str(e.get("ref")) for e in whole}
    return merged + [e for e in capped if str(e.get("ref")) not in have]


def _has(name: str, words: tuple[str, ...]) -> bool:
    low = (name or "").lower()
    return any(w.lower() in low for w in words)


def _is(name: str, words: tuple[str, ...]) -> bool:
    n = _norm(name)
    return bool(n) and any(n == _norm(w) for w in words)


def _identity(els: list[dict], text: str, who: str, aliases) -> dict[str, Any]:
    from app.social import recognize

    return recognize.identity_status(els, text, who, aliases)


def _check_reachable(run: _Run, step: str, target: dict, *, must_know: bool = False) -> Optional[dict]:
    """Before pressing or typing: is the control read from the page what is on top at its
    place on screen? (M9-D follow-up, owner 2026-11-17: an unexpected popup must be found
    without relying on its 「not now」 button.) The control's own place is hit-tested
    through UIA; when something else is there, the job window's pixels in that area are
    read with Windows' own OCR to say what it shows (a canvas or a picture has no
    accessible text). Raises Obstructed; nothing is clicked, closed or dismissed.

    A control that MOVED is not a covered one (the page re-arranged between the read and
    the action, M9-D's shifting layout): before calling it covered, the page is read
    again and the same control - exact name and kind, exactly one - is checked where it
    is now. Returns {target, snap} when the control is to be used at its new place, else
    None (clear where it was read)."""
    if not run.window:
        return None
    if not run._alive() or not run._ours():
        raise WindowLost(step)
    seen = _hit_and_note(run, target)
    state = str(seen.get("state") or "unknown")
    if state == "clear":
        return None
    if state == "covered":
        moved = _same_control_now(run, step, target)
        if moved:
            again = _hit_and_note(run, moved["target"])
            if str(again.get("state")) == "clear":
                run.note("moved_not_covered", name=str(target.get("name") or "")[:40],
                         old=target.get("bounds"), new=moved["target"].get("bounds"))
                return moved
            target, seen = moved["target"], again
            state = str(seen.get("state") or "unknown")
    what = str(target.get("name") or "那個按鈕")[:30]
    if state == "covered":
        by = seen.get("by") or {}
        tb = target.get("bounds") or []
        words = _words_on_top(run, target) if len(tb) == 4 else ""
        shown = str(by.get("name") or "").strip()
        if _covers_whole_page(by, run.window):
            shown = ""                          # the page itself (an invisible layer): its title says nothing
        if words:
            desc = f"上面寫著「{words[:40]}」" + (f"（{shown[:30]}）" if shown and shown not in words else "")
        elif shown:
            desc = f"「{shown[:40]}」"
        else:
            desc = "一層看不出內容的東西"
        run.screen("covered")
        raise Obstructed(f"「{what}」被畫面上別的東西蓋住了（{desc}），不知道它要做什麼，先停下來，沒有點它也沒有關掉它",
                         {**seen, "ocr": words})
    if must_know:
        why = {"other_window_on_top": "被另一個程式的視窗擋住"}.get(str(seen.get("reason") or ""), "沒辦法確認")
        run.screen("cannot_check")
        raise Obstructed(f"按「{what}」之前要先確認沒有東西蓋住它，但{why}，所以沒有按", seen)
    return None


def _hit_and_note(run: _Run, target: dict) -> dict:
    seen = HIT_TEST["fn"](run.window, target) or {}
    run.note("on_top_check", target=str(target.get("name") or "")[:40], role=str(target.get("role") or ""),
             bounds=target.get("bounds"), state=str(seen.get("state") or "unknown"),
             by=str((seen.get("by") or {}).get("name") or "")[:40],
             by_bounds=(seen.get("by") or {}).get("bounds"), reason=str(seen.get("reason") or ""))
    return seen


def _same_control_now(run: _Run, step: str, target: dict) -> Optional[dict]:
    """Read the page again: the one control of the same exact name and kind, if it is now
    somewhere else. None when it is where it was, gone, or not the only one."""
    fresh, _ = _look(run, step + "_recheck")
    run.els = _elements(fresh)
    same = [e for e in run.els if str(e.get("role") or "") == str(target.get("role") or "")
            and _norm(str(e.get("name") or "")) == _norm(str(target.get("name") or "")) and e.get("ref")]
    if len(same) != 1:
        return None
    from app.browser import windows_uia_bridge

    if windows_uia_bridge._same_box(same[0].get("bounds"), target.get("bounds")):
        return None
    return {"target": same[0], "snap": fresh}


_TEXT_ROLES = ("text", "statictext")


def _words_on_top(run: _Run, target: dict) -> str:
    """What the thing covering `target` says. First the page's own text near it that is
    itself on top (hit-tested like the control - text under the cover is not it); then
    words seen on screen there that the page cannot read at all (drawn in a picture or a
    canvas: Windows' own OCR of the job window). '' when neither says anything."""
    tb = target.get("bounds")
    near = [tb[0] - 300, tb[1] - 240, tb[2] + 300, tb[3] + 240]
    close = [tb[0] - 60, tb[1] - 60, tb[2] + 60, tb[3] + 60]     # page text this close and on top
    cx, cy = (tb[0] + tb[2]) / 2, (tb[1] + tb[3]) / 2
    texts = []
    for e in getattr(run, "els", None) or []:
        b, n = e.get("bounds"), str(e.get("name") or "").strip()
        if str(e.get("role") or "") in _TEXT_ROLES and n and isinstance(b, (list, tuple)) and len(b) == 4 \
                and b[2] > close[0] and b[0] < close[2] and b[3] > close[1] and b[1] < close[3]:
            texts.append((abs((b[0] + b[2]) / 2 - cx) + abs((b[1] + b[3]) / 2 - cy), e))
    on_top = []
    for _, e in sorted(texts, key=lambda t: t[0])[:4]:
        if str((HIT_TEST["fn"](run.window, e) or {}).get("state")) == "clear":
            on_top.append(str(e.get("name")).strip())
    if on_top:
        return " ".join(on_top)[:60]
    # Only the page's own area: the browser's tab strip and address bar are not the page.
    tops = [e["bounds"][1] for e in getattr(run, "els", None) or []
            if isinstance(e.get("bounds"), (list, tuple)) and len(e["bounds"]) == 4]
    if tops:
        near[1] = max(near[1], min(tops))
    known = "\n".join([getattr(run, "page_text", "")] + [str(e.get("name") or "") for e in getattr(run, "els", None) or []])
    drawn = [w for w in _read_area(run, near).splitlines() if len(_bare(w)) >= 3 and not _readable_on_page(w, known)]
    return " ".join(" ".join(drawn).split())[:60]


def _covers_whole_page(by: dict, window: str) -> bool:
    """The covering element is the page itself or a page-sized layer (what UIA reports for
    an invisible layer: it has no element of its own, so the point lands on the document,
    whose name is only the page title)."""
    try:
        from app.desktop import window_capture

        region = window_capture.window_region(window) or {}
        ww, wh = region.get("size") or (0, 0)
        b = by.get("bounds")
        return bool(ww and wh) and (b[2] - b[0]) * (b[3] - b[1]) >= 0.5 * ww * wh
    except Exception:  # noqa: BLE001 - not knowing: keep what UIA called it
        return False


def _read_area(run: _Run, bounds) -> str:
    """Windows' own OCR (on this computer) of one area of the job window."""
    if not bounds or len(bounds) != 4 or not run.window:
        return ""
    try:
        from PIL import Image

        from app.desktop import window_capture
        from app.media import ocr

        cap = window_capture.capture_window(run.window)
        if not cap.get("ok") or not cap.get("path"):
            return ""
        ox, oy = cap.get("origin") or (0, 0)
        img = Image.open(cap["path"])
        box = (max(0, int(bounds[0]) - ox), max(0, int(bounds[1]) - oy),
               min(img.width, int(bounds[2]) - ox), min(img.height, int(bounds[3]) - oy))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            return ""
        part = Path(cap["path"]).with_name(Path(cap["path"]).stem + "_area.png")
        img.crop(box).save(part)
        lines = ocr.read_lines(part, timeout=30) or []
        try:
            part.unlink()
        except OSError:
            pass
        return "\n".join(re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", line.strip())
                         for line in lines if line.strip())
    except Exception as exc:  # noqa: BLE001 - no words read is said as such
        logger.warning("area OCR failed: %s", exc)
        return ""


def _bare(text: str) -> str:
    """Letters and digits only, width-folded: OCR reads 「（」 as 「(」 and drops spaces."""
    import unicodedata

    return "".join(ch for ch in unicodedata.normalize("NFKC", text or "").lower() if ch.isalnum())


def _readable_on_page(line: str, known: str) -> bool:
    """Is this OCR line text the page itself holds (allowing for OCR's small misreads)?
    Two-character pieces: most of them found in the page's readable text."""
    p, k = _bare(line), _bare(known)
    pairs = [p[i:i + 2] for i in range(len(p) - 1)]
    return bool(pairs) and sum(1 for x in pairs if x in k) >= 0.6 * len(pairs)


def _look(run: _Run, step: str) -> tuple[Any, str]:
    snap = run.do(step + "_controls", "browser_snapshot", {"goal": "發文 身分 相片 下一步 發佈 分享"})
    page = run.do(step + "_text", "browser_read_page", {"max_chars": 20000})
    text = str((page.data or {}).get("text") or "") if page.success else ""
    run.page_text = text
    return snap, text


def _stop_reason(snap, text: str, els: list[dict]) -> tuple[str, str]:
    """(why it must stop for the owner, pause reason or "") - a sign-in, a CAPTCHA, an
    account warning, or rules / terms to agree to."""
    from app.social import account_guard

    obstruction = (snap.data or {}).get("obstruction") or {} if getattr(snap, "success", False) else {}
    reason = str(obstruction.get("reason") or "") if isinstance(obstruction, dict) else ""
    if reason in _HANDOFF:
        return f"{_HANDOFF[reason]}，這要你本人處理；小言沒有輸入任何帳號或密碼", reason
    warning = account_guard.warning_in(text)
    if warning:
        return f"畫面上有帳號警告「{warning}」，先停下來，不發文", "account_warning"
    # Rules or terms to agree to: a box or button that itself says 「同意…規則／條款」
    # (a footer's 「隱私政策」 beside a friend request's 「接受」 is not one).
    agree = [e for e in els if str(e.get("role") or "") in ("checkbox", "button")
             and _AGREE_RE.search(str(e.get("name") or "")) and _RULES_RE.search(str(e.get("name") or ""))]
    if agree:
        return (f"畫面要求同意「{str(agree[0].get('name') or '')[:30]}」，同意規則或條款要你本人決定；"
                "小言沒有勾選、也沒有按同意"), ""
    return "", ""


def _times_seen(text: str, words: str) -> int:
    return _plain(text).count(words) if words else 0


def _inside(bounds, box) -> bool:
    try:
        return bounds[0] >= box[0] - 2 and bounds[1] >= box[1] - 2 and bounds[2] <= box[2] + 2 and bounds[3] <= box[3] + 2
    except (TypeError, IndexError):
        return False


# A web page's dialog reaches UIA as a 「window」 inside the page's document (Chrome,
# measured on the mock site 2026-11-17: the composer 「建立貼文」 is role window); every
# element here comes from the page's own documents, never the browser's frame.
_DIALOG_ROLES = ("dialog", "alertdialog", "window")


def _dialog_box(els: list[dict]):
    boxes = [e.get("bounds") for e in els if str(e.get("role") or "") in _DIALOG_ROLES
             and isinstance(e.get("bounds"), (list, tuple)) and len(e["bounds"]) == 4]
    return boxes[-1] if boxes else None


def _pick(els: list[dict], *, roles: tuple[str, ...], words: tuple[str, ...], exact: bool = False,
          within=None) -> Optional[dict]:
    match = _is if exact else _has
    found = [e for e in els if str(e.get("role") or "") in roles and match(str(e.get("name") or ""), words)
             and e.get("enabled", True) is not False]
    if within is not None:
        inside = [e for e in found if _inside(e.get("bounds"), within)]
        found = inside or ([] if exact else found)
    return found[0] if found else None


def find_on_screen(destination: dict, text: str, **kw: Any) -> dict[str, Any]:
    """Open the destination and look whether this post is on it. {seen: True|False|None,
    pending: bool, message}. None = could not look (sign-in wall, warning, the page did
    not open). Looking only: nothing is typed or pressed; no picture to any AI model."""
    from app.browser import runtime_router

    with runtime_router.no_picture_model():
        return _find_on_screen(destination, text, **kw)


def _find_on_screen(destination: dict, text: str, *, evidence_dir: Optional[Path] = None,
                    window: str = "") -> dict[str, Any]:
    url = str(destination.get("entry_url") or "")
    if not is_local(url):
        return {"seen": None, "message": "這個階段只看本機的模擬網站"}
    run = _Run(evidence_dir, "recheck", window=window, destination=destination)
    try:
        opened = run.do("open", "browser_open_new_tab", {"url": url})
        if not opened.success:
            return {"seen": None, "message": "目的地頁面沒有打開", "steps": run.steps}
        time.sleep(1.0)
        snap, page_text = _look(run, "look")
        why, wall = _stop_reason(snap, page_text, _elements(snap))
        run.screen("recheck")
    except WindowLost:
        return {"seen": None, "message": "看的時候視窗被關掉了", "steps": run.steps}
    if why:
        return {"seen": None, "message": why, "wall": wall or "page_needs_the_owner", "steps": run.steps,
                "screens": run.screens}
    seen = _times_seen(page_text, snippet(text)) > 0
    pending = seen and bool(_PENDING_RE.search(page_text))
    # Who the screen shows NOW (looking only): ok / weak_ok, another account, or not readable.
    who = str(destination.get("identity") or destination.get("name") or "")
    ident = _identity(_elements(snap), page_text, who, [str(a) for a in destination.get("identity_aliases") or [] if a])
    status = str(ident.get("status") or "")
    account_now = ("same" if status in ("ok", "weak_ok") else "another" if status in ("mismatch", "wrong_account")
                   else "unclear" if status == "conflict" else "unreadable")
    return {"seen": seen, "pending": pending, "account_now": account_now,
            # 「same」 by a sign that names who posts, or only by an avatar (never enough alone).
            "account_now_strength": "strong" if status == "ok" else "avatar_only" if status == "weak_ok" else "none",
            "account_now_shown": str((ident.get("other") or [""])[0]) if account_now == "another" else "",
            "message": ("畫面上看到了這篇（在等管理員審核）" if pending else "畫面上看到了這篇") if seen else "畫面上沒有這篇",
            "steps": run.steps, "screens": run.screens}


# ── publishing ───────────────────────────────────────────────────────────────────
def publish(**kw: Any) -> dict[str, Any]:
    """`_publish` with no picture of the screen sent to any AI model on the way (the
    publish-button search and the look after the press included): accessibility and
    Windows' own OCR only (2026-11-17, see runtime_router.no_picture_model)."""
    from app.browser import runtime_router

    # Its own account rule in its own window: the P0b press checks step aside only here.
    with runtime_router.no_picture_model(), runtime_router.own_account_rule():
        return _publish(**kw)


def _publish(*, destination: dict, text: str, media: list[str] | tuple[str, ...] = (),
            evidence_dir: Optional[Path] = None, label: str = "post",
            before_press: Optional[Callable[[], None]] = None,
            after_press: Optional[Callable[[], None]] = None,
            after_typed: Optional[Callable[[], None]] = None,
            window: str = "", owner_presses: bool = False,
            owner_wait_s: float = 120.0, identity_confirmed: bool = False,
            on_progress: Optional[Callable[[str, dict], None]] = None) -> dict[str, Any]:
    """Post `text` (and media) to `destination` through the visible browser.

    `on_progress(stage, info)`: told when the identity on screen was confirmed, when the text
    is in, right before the press and right after it - the caller keeps it with its own run
    record, so a run cut off half-way still says what had been checked.

    destination: {platform, kind, name, entry_url, identity?, choices?} - `identity` is who
    the post is posted as (a group's posts are posted as the owner's profile; default: the
    destination's name). `owner_presses`: stop with
    everything in place and wait up to `owner_wait_s` for the owner's own press.
    `identity_confirmed`: the owner recently confirmed this destination's account
    (app/assignments/permissions 「identity」) - the only thing besides a strong sign on
    screen that lets an avatar alone stand for the account when nobody presses (M9-D
    follow-up, owner 2026-11-17).
    Returns {status, message, steps, screens, stage, pause?, handoff?}. Raises nothing.
    """
    run = _Run(evidence_dir, label, window=window, destination=destination)
    platform = str(destination.get("platform") or "facebook")
    words = WORKFLOWS.get(platform) or WORKFLOWS["facebook"]
    name = str(destination.get("name") or "")
    who = str(destination.get("identity") or name)
    aliases = [str(a) for a in destination.get("identity_aliases") or [] if a]
    url = str(destination.get("entry_url") or "")
    if not is_local(url):
        return run.result(BLOCKED, "這個階段只會在本機的模擬網站上操作，真實平台還沒開放", stage="refused")
    words_on_screen = snippet(text)
    state = {"typed": False, "media_left": [str(m) for m in media or ()], "attached": [],
             "choices_left": dict(destination.get("choices") or {}), "identity_ok": False, "switched": 0,
             "checked_already": False, "opened_entry": 0, "nexts": 0, "snippet": words_on_screen,
             "menu_chosen": 0, "identity_strong": False, "identity_weak": False,
             # An avatar alone is enough only when the owner presses (and sees who posts)
             # or confirmed this account recently; never for a press nobody watches.
             "weak_identity_enough": bool(owner_presses or identity_confirmed),
             "identity_confirmed": bool(identity_confirmed)}
    run.identity_state, run.identity_who = state, who

    def told(stage: str, **info: Any) -> None:
        if on_progress is None:
            return
        try:
            on_progress(stage, info)
        except Exception as exc:  # noqa: BLE001 - keeping a note never stops the post
            logger.warning("progress note failed at %s: %s", stage, exc)

    pressed = False
    try:
        opened = run.do("open_destination", "browser_open_new_tab", {"url": url})
        if not opened.success:
            return run.result(BLOCKED, f"目的地頁面沒有打開：{opened.summary}", stage="open")
        time.sleep(1.0)
        for round_no in range(1, MAX_ROUNDS + 1):
            snap, page_text = _look(run, f"look{round_no}")
            els = _elements(snap)
            run.els = els
            if round_no == 1:
                run.screen("opened")
            why, pause = _stop_reason(snap, page_text, els)
            if why:
                run.screen("owner_needed")
                return run.result(NEEDS_OWNER, why, stage="read_page", pause=pause, handoff=True)
            action = _next_action(state, els, page_text, words, who, aliases)
            run.note("decide", round=round_no, action=action["do"], why=action.get("why", ""))
            if state["identity_ok"] and not state.get("identity_told"):
                state["identity_told"] = True
                told("identity_checked", identity_seen=who, identity_at=time.time(),
                     identity_how=_identity_summary(state)["strength"])
            if action["do"] == "stop" and action.get("stage") == "identity_unconfirmed":
                run.screen("identity_unconfirmed")
                return run.result(NEEDS_OWNER, action["why"], stage="identity_unconfirmed", pause="", handoff=True,
                                  identity=_identity_summary(state))
            if action["do"] == "stop":
                run.screen("stopped")
                return run.result(BLOCKED, action["why"], stage=action.get("stage", "decide"),
                                  identity_contradicted=bool(action.get("contradicts")),
                                  wrong_account=bool(action.get("wrong_account")),
                                  seen_identity=str(action.get("shown") or ""))
            if action["do"] == "already":
                run.screen("already_there")
                return run.result(ALREADY, f"「{name}」上已經看得到這篇，沒有再發一次", stage="dedupe", verified=True)
            if action["do"] == "switch":
                ok = _switch_identity(run, action["switcher"], who)
                state["switched"] += 1
                if not ok:
                    run.screen("no_such_identity")
                    # The account on screen is another one and it cannot become ours: the
                    # browser is signed in to an account that is not the authorised one.
                    return run.result(BLOCKED, f"畫面上的身分是「{action.get('shown') or '別的帳號'}」，切換身分的選單裡沒有「{who}」，"
                                               "沒有用別的身分發文", stage="identity", wrong_account=True,
                                      identity_contradicted=True, seen_identity=str(action.get("shown") or ""))
                time.sleep(1.2)
                continue
            if action["do"] == "choose_menu":
                state["menu_chosen"] += 1
                r = _act(run, "choose_post_in_menu", "browser_click", action["target"], snap, {})
                if not r.success:
                    return run.result(BLOCKED, f"選單裡的「{action['target'].get('name')}」沒有按成：{r.summary}",
                                      stage="composer")
                time.sleep(0.8)
                continue
            if action["do"] == "open_entry":
                state["opened_entry"] += 1
                r = _act(run, "open_composer", "browser_click", action["target"], snap, {})
                if not r.success:
                    return run.result(BLOCKED, f"打不開發文框：{r.summary}", stage="composer")
                time.sleep(0.8)
                continue
            if action["do"] == "type":
                r = _act(run, "type_post", "browser_type", action["target"], snap, {"text": text})
                if not r.success:
                    return run.result(BLOCKED, f"沒能把內容打進發文框：{r.summary}", stage="composer")
                state["typed"] = True
                told("typed")
                run.screen("typed")
                if after_typed:
                    after_typed()
                continue
            if action["do"] == "attach":
                path = state["media_left"][0]
                done = _attach(run, action["target"], path, snap)
                if not done.get("ok"):
                    return run.result(BLOCKED, done["why"], stage="media")
                state["media_left"].pop(0)
                state["attached"].append(Path(path).name)
                continue
            if action["do"] == "choose":
                label, value = action["label"], state["choices_left"][action["label"]]
                r = _act(run, "choose_" + label, "browser_select_option", action["target"], snap, {"label": value})
                if not r.success:
                    return run.result(BLOCKED, f"「{label}」沒能選成「{value}」：{r.summary}", stage="choice")
                state["choices_left"].pop(label)
                continue
            if action["do"] == "next":
                state["nexts"] += 1
                r = _act(run, "next_page", "browser_click", action["target"], snap, {})
                if not r.success:
                    return run.result(BLOCKED, f"「下一步」沒有按成：{r.summary}", stage="next")
                time.sleep(0.8)
                continue
            if action["do"] == "publish":
                if owner_presses:
                    return _wait_for_owner(run, destination, words, words_on_screen, state, before_press,
                                           owner_wait_s)
                found = run.do("find_publish_button", "browser_find_primary_commit_action", {"action_type": "publish"})
                cands = (found.data or {}).get("candidates") or [] if found.success else []
                chosen = action["target"]
                # The publish tool's own list must hold the very button read from the screen.
                same = next((c for c in cands if str(c.get("ref")) == str(chosen.get("ref"))), None) or next(
                    (c for c in cands if _is(str(c.get("name") or ""), words["publish"])
                     and (action.get("within") is None or _inside(c.get("bounds"), action["within"]))), None)
                if not same:
                    return run.result(BLOCKED, "發佈按鈕和畫面上看到的對不上，沒有按", stage="find_publish")
                # The press itself: what is on top at the button must be known to be the button.
                if _check_reachable(run, "press_publish",
                                    {**chosen, **{k: v for k, v in same.items() if k == "bounds" and v}},
                                    must_know=True):
                    continue                   # it moved: decide again on the fresh screen
                told("pressing")
                if before_press:
                    before_press()
                pressed = True
                committed = run.do("press_publish", "browser_commit_action", {"target_ref": same["ref"],
                                                                               "action_type": "publish"})
                told("pressed")
                if after_press:
                    after_press()                      # (tests stop the process here on purpose)
                return _verify(run, destination, words, words_on_screen, state, committed)
        run.screen("too_many_screens")
        return run.result(BLOCKED, f"看了 {MAX_ROUNDS} 個畫面還沒走到發佈，先停下來", stage="rounds")
    except Obstructed as obstructed:
        return run.result(BLOCKED, obstructed.why, stage="obstructed", obstruction=obstructed.seen,
                          identity=_identity_summary(state))
    except WindowLost as lost:
        return run.result(UNCERTAIN if pressed else WINDOW_LOST,
                          ("按下發佈之後視窗被關掉或換掉了，沒能確認結果；不會再按一次" if pressed
                           else f"操作到「{lost}」時，小言自己的瀏覽器視窗被關掉或不再是工作視窗，還沒按發佈；"
                                "不會改用別的視窗"),
                          stage="window", look_again=pressed)
    except Exception as exc:  # noqa: BLE001 - a crash in the middle is reported, never hidden
        logger.warning("visible publish failed: %s", exc)
        pressed_already = pressed or any(s.get("tool") == "browser_commit_action" for s in run.steps)
        return run.result(UNCERTAIN if pressed_already else BLOCKED, f"操作中出錯：{type(exc).__name__}",
                          stage="error", look_again=pressed_already)


def _overlay(els: list[dict], words: dict) -> str:
    """The name of something on screen that is in the way and not the composer: a dialog
    that is not a composer, or 「not now」 buttons of a popup. '' when there is none."""
    composer_words = tuple(words.get("entry") or ()) + ("建立貼文", "建立新貼文", "新串文", "create post", "new post")
    for e in els:
        role, n = str(e.get("role") or ""), str(e.get("name") or "")
        if role in _DIALOG_ROLES and n and not _has(n, composer_words):
            return f"視窗「{n[:30]}」"
    for e in els:
        if str(e.get("role") or "") in _PRESSABLE and _is(str(e.get("name") or ""), _NOT_NOW):
            # Chrome often does not mark a popup as a dialog; its 「not now」 button gives it away.
            return f"提示（上面有「{e.get('name')}」按鈕）"
    return ""


def _next_action(state: dict, els: list[dict], page_text: str, words: dict, name: str,
                 aliases=()) -> dict[str, Any]:
    """What to do on this screen. Pure: decided from what is on screen and what is done.
    Not sure is never a reason to try something: an identity in doubt, a dialog that is
    not the composer, a control that is not there - it stops."""
    within = _dialog_box(els)
    ident = _identity(els, page_text, name, aliases)
    nothing_entered = not state["typed"] and not state["attached"]
    if ident["status"] == "conflict":
        return {"do": "stop", "stage": "identity", "contradicts": True,
                "why": f"畫面上同時出現兩個身分（{'、'.join(ident['seen'][:3])}），看不出這篇會用哪個發出，先停下來"}
    if ident["status"] == "mismatch":
        shown = ident["other"][0]
        switcher = _pick(els, roles=_PRESSABLE, words=words.get("switch") or ())
        if switcher and nothing_entered and state["switched"] < 1:
            return {"do": "switch", "switcher": switcher, "shown": shown,
                    "why": f"畫面上的身分是「{shown}」，要換成「{name}」"}
        return {"do": "stop", "stage": "identity", "contradicts": True, "wrong_account": True, "shown": shown,
                "why": f"畫面上的發文身分是「{shown}」，不是「{name}」，沒有發"}
    if ident["status"] == "ok":
        state["identity_ok"] = state["identity_strong"] = True
    elif ident["status"] == "weak_ok":
        state["identity_ok"] = state["identity_weak"] = True
    blocking = _overlay(els, words)
    if blocking:
        return {"do": "stop", "stage": "dialog",
                "why": f"畫面上出現不認得的{blocking}，不知道它要做什麼，先停下來，沒有點它"}
    box = _pick(els, roles=_FIELD_ROLES, words=words["box"], within=within)
    media_button = _pick(els, roles=_PRESSABLE, words=words["media"], within=within)
    if (box or media_button) and not state["identity_ok"]:
        return {"do": "stop", "stage": "identity", "why": "畫面上看不出這篇會用哪個身分發出，先停下來"}
    if ((box and not state["typed"]) or (state["media_left"] and media_button)) and nothing_entered \
            and not state["identity_strong"] and not state.get("weak_identity_enough"):
        # About to put something in: an avatar is all that says who would post it (a feed
        # shows every author's avatar), and nobody watches the press. Ask, never assume.
        return {"do": "stop", "stage": "identity_unconfirmed",
                "why": (f"畫面上只看得到「{name}」的大頭貼，沒有看到「以…身分發佈」這類明確寫出發文帳號的字，"
                        f"無法確定這篇會用「{name}」發出；沒有輸入任何內容。請你確認登入的是「{name}」"
                        "（在小言的管理頁按「確認發文身分」），或改成由你本人按發佈")}
    if state["identity_ok"] and not state["checked_already"]:
        state["checked_already"] = True
        if not state["typed"] and _times_seen(page_text, snippet_of(state)) > 0:
            return {"do": "already"}
    if box and not state["typed"]:
        return {"do": "type", "target": box, "why": "發文框在畫面上"}
    if state["media_left"] and media_button:
        return {"do": "attach", "target": media_button, "why": "要附加已核准的素材"}
    for label in list(state["choices_left"]):
        field = _pick(els, roles=_CHOICE_ROLES, words=(label,), within=within)
        if field:
            return {"do": "choose", "target": field, "label": label, "why": f"「{label}」要選"}
    ready = state["typed"] and not state["media_left"]
    next_button = _pick(els, roles=_PRESSABLE, words=words.get("next") or (), exact=True, within=within)
    publish_button = _pick(els, roles=_PRESSABLE, words=words["publish"], exact=True, within=within)
    if ready and not state["choices_left"] and publish_button:
        return {"do": "publish", "target": publish_button, "within": within, "why": "內容都放好了"}
    if next_button and state["nexts"] < 4 and (ready or (state["attached"] and not box)):
        return {"do": "next", "target": next_button, "why": "這一頁做完了，到下一頁"}
    if not box and not state["typed"] and not media_button and state["opened_entry"] and state["menu_chosen"] < 1:
        option = _pick(els, roles=("menuitem", "option"), words=_ENTRY_MENU, exact=True)
        if option:
            return {"do": "choose_menu", "target": option, "why": "入口先跳出選單，選「貼文」"}
    if not box and not state["typed"] and state["opened_entry"] < 2:
        entry = _pick(els, roles=_PRESSABLE, words=words["entry"])
        if entry:
            return {"do": "open_entry", "target": entry, "why": "先打開發文框"}
    if state["media_left"] and not media_button and state["typed"]:
        return {"do": "stop", "stage": "media", "why": "畫面上找不到加入相片的按鈕"}
    if state["choices_left"]:
        return {"do": "stop", "stage": "choice",
                "why": f"畫面上找不到「{'、'.join(state['choices_left'])}」可以選"}
    if ready and not publish_button:
        return {"do": "stop", "stage": "find_publish", "why": "畫面上找不到發佈按鈕"}
    return {"do": "stop", "stage": "composer", "why": "畫面上找不到發文框"}


def _act(run: _Run, step: str, tool: str, target: dict, snap, args: dict) -> Any:
    """Press / type / choose on a control read from the screen. When it moved between the
    read and the action (the page re-rendered, a layout shifted), read again and find THE
    SAME control by its exact name and kind; act once more only when exactly one is there.
    Never a coordinate, never a guess. Before each try, what lies on top at the control's
    place is checked (`_check_reachable`)."""
    moved = _check_reachable(run, step, target)
    if moved:
        target, snap = moved["target"], moved["snap"]
    r = run.do(step, tool, {**args, "target_ref": target.get("ref"), "revision": (snap.data or {}).get("revision")})
    if r.success or str(r.error_type or "") not in _MOVED:
        return r
    fresh, _ = _look(run, step + "_reread")
    run.els = _elements(fresh)
    same = [e for e in run.els if str(e.get("role") or "") == str(target.get("role") or "")
            and _norm(str(e.get("name") or "")) == _norm(str(target.get("name") or "")) and e.get("ref")]
    if len(same) != 1:
        run.note("not_found_again", name=str(target.get("name") or "")[:40], count=len(same))
        return r
    run.note("found_again", name=str(target.get("name") or "")[:40], old_ref=str(target.get("ref")),
             new_ref=str(same[0].get("ref")))
    again = _check_reachable(run, step + "_again", same[0])
    if again:
        same, fresh = [again["target"]], again["snap"]
    return run.do(step + "_again", tool, {**args, "target_ref": same[0]["ref"],
                                          "revision": (fresh.data or {}).get("revision")})


def snippet_of(state: dict) -> str:
    return str(state.get("snippet") or "")


def _identity_summary(state: dict) -> dict[str, Any]:
    return {"strength": "strong" if state.get("identity_strong") else "avatar_only" if state.get("identity_weak")
            else "none", "confirmed_by_owner": bool(state.get("identity_confirmed"))}


def _switch_identity(run: _Run, switcher: dict, name: str) -> bool:
    """Open the page's own identity switcher and choose the destination's identity - that
    one only, by its exact name. False when it is not offered (nothing else is chosen)."""
    moved = _check_reachable(run, "open_identity_menu", switcher)
    if moved:
        switcher = moved["target"]
    r = run.do("open_identity_menu", "browser_click", {"target_ref": switcher["ref"]})
    if not r.success:
        return False
    time.sleep(0.6)
    snap = run.do("read_identity_menu", "browser_snapshot", {"goal": "切換身分 " + name})
    option = next((e for e in _elements(snap) if str(e.get("role") or "") in ("menuitem", "option", "button", "radio", "link")
                   and _plain(str(e.get("name") or "")) == _plain(name)), None)
    run.note("identity_menu", offered=[str(e.get("name") or "") for e in _elements(snap)
                                       if str(e.get("role") or "") in ("menuitem", "option", "radio")][:8],
             wanted=name, found=bool(option))
    if not option:
        run.do("close_identity_menu", "browser_press_key", {"key": "Escape"})
        return False
    run.screen("identity_menu")
    moved = _check_reachable(run, "choose_identity", option)
    if moved:
        option, snap = moved["target"], moved["snap"]
    chosen = run.do("choose_identity", "browser_click", {"target_ref": option["ref"],
                                                         "revision": (snap.data or {}).get("revision")})
    return bool(chosen.success)


def _attach(run: _Run, button: dict, path: str, snap) -> dict[str, Any]:
    moved = _check_reachable(run, "open_file_dialog", button)
    if moved:
        button, snap = moved["target"], moved["snap"]
    run.do("open_file_dialog", "browser_click", {"target_ref": button["ref"],
                                                 "revision": (snap.data or {}).get("revision")})
    dialog = _wait_for_file_dialog()
    run.note("file_dialog", appeared=bool(dialog), title=str((dialog or {}).get("title") or ""),
             window_class=str((dialog or {}).get("class_name") or ""))
    if not dialog:
        return {"ok": False, "why": "按了加入相片，但沒有出現選擇檔案的視窗"}
    run.screen("file_dialog")
    up = run.do("choose_file", "browser_upload_file", {"local_path": str(path)})
    if not up.success:
        _close_leftover_file_dialog()
        return {"ok": False, "why": f"檔案沒有放進去：{up.summary}"}
    time.sleep(0.8)
    _, after_text = _look(run, "check_attached")
    if Path(path).name not in after_text:
        return {"ok": False, "why": f"畫面上沒看到「{Path(path).name}」已附加"}
    run.screen("attached")
    return {"ok": True}


def _seen_now(run: _Run, words: dict, words_on_screen: str, step: str) -> dict[str, Any]:
    snap, text = _look(run, step)
    els = _elements(snap)
    box_now = _pick(els, roles=_FIELD_ROLES, words=words["box"])
    in_box = words_on_screen in _plain(str((box_now or {}).get("value") or ""))
    seen = _times_seen(text, words_on_screen) - (1 if in_box else 0) > 0
    return {"seen": seen, "in_box": in_box, "pending": seen and bool(_PENDING_RE.search(text)),
            "shared": bool(_SHARED_RE.search(text)), "failed": bool(_FAILED_RE.search(text)), "text": text}


def _verify(run: _Run, destination: dict, words: dict, words_on_screen: str, state: dict, committed) -> dict[str, Any]:
    """Look at the result on screen; if it is not clear, reload and LOOK again - never press again."""
    name = str(destination.get("name") or "")
    time.sleep(1.2)
    now = _seen_now(run, words, words_on_screen, "verify")
    shot = run.screen("after_publish")
    ocr = _read_screen_pixels(shot, words_on_screen)
    reloaded = False
    if not now["seen"]:
        # Unclear (no answer, or the page said it failed): reload and look - the page as
        # the platform has it now. Looking only.
        run.do("reload_to_look", "browser_press_key", {"key": "F5"})
        time.sleep(2.0)
        now = {**_seen_now(run, words, words_on_screen, "verify_after_reload"), "failed_before": now["failed"]}
        run.screen("after_reload")
        reloaded = True
    run.note("on_screen_check", post_seen=now["seen"], waiting_for_review=now["pending"],
             composer_still_holds_it=now["in_box"], confirmation_message=now["shared"], reloaded=reloaded,
             commit_tool_verified=bool(getattr(committed, "verified", False)), ocr=ocr)
    stage = {"stage": "verify", "attached": state["attached"], "commit_verified": bool(getattr(committed, "verified", False)),
             "post_seen": now["seen"], "reloaded": reloaded, "ocr": ocr}
    if now["seen"] and now["pending"]:
        return run.result(SUBMITTED, f"已送出到「{name}」，畫面顯示在等管理員審核（還不是公開發布）",
                          verified=True, **stage)
    if now["seen"]:
        return run.result(PUBLISHED, f"已在「{name}」的畫面上看到這篇" + ("（含圖片）" if state["attached"] else "")
                          + ("（重新整理後確認）" if reloaded else ""), verified=True, **stage)
    if now.get("failed_before") or now["failed"]:
        return run.result(NOT_SENT, "頁面顯示發佈失敗，重新整理後畫面上也沒有這篇，判定沒有發出去", **stage)
    return run.result(UNCERTAIN, "按了發佈，但畫面上（重新整理後也）沒看到這篇；不會再按一次，請你看一下", **stage)


def _wait_for_owner(run: _Run, destination: dict, words: dict, words_on_screen: str, state: dict,
                    before_press: Optional[Callable[[], None]], wait_s: float) -> dict[str, Any]:
    """Owner-presses mode: everything is in place; the owner presses publish. 小言 watches
    the screen (reading only) until the post appears or the wait ends."""
    name = str(destination.get("name") or "")
    if before_press:
        before_press()                          # handed over: from here it may go out
    run.screen("ready_for_owner")
    doubt = "" if state.get("identity_strong") else (
        f"注意：畫面上只看得到「{name}」的大頭貼，沒有明確寫出發文帳號；按發佈前請先確認是用「{name}」發出")
    run.note("handed_to_owner", why="內容、素材都已就緒，最後的「發佈」由你本人按" + (f"。{doubt}" if doubt else "，身分已確認"))
    run.state = "waiting_for_owner"
    run._live({})
    deadline = time.time() + max(5.0, float(wait_s))
    while time.time() < deadline:
        time.sleep(2.0)
        now = _seen_now(run, words, words_on_screen, "watch_owner_press")
        if now["seen"]:
            run.screen("owner_pressed")
            return run.result(SUBMITTED if now["pending"] else PUBLISHED,
                              f"你按了發佈，已在「{name}」的畫面上看到這篇" + ("（在等管理員審核）" if now["pending"] else ""),
                              verified=True, pressed_by="owner", stage="owner_press")
    return run.result(OWNER_TO_PRESS, f"已經把貼文放進「{name}」的發文框，等你看過後自己按「發佈」；畫面還開著"
                      + (f"。{doubt}" if doubt else ""), stage="owner_press", handoff=True,
                      identity=_identity_summary(state))


def _wait_for_file_dialog(timeout_s: float = 6.0) -> Optional[dict]:
    from app.browser import runtime_router
    from app.desktop import service as desktop

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        wins = (desktop.execute("list_windows", {"max_windows": 80}) or {}).get("windows", [])
        dialog = runtime_router._find_file_dialog(wins)
        if dialog:
            return dialog
        time.sleep(0.3)
    return None


def _close_leftover_file_dialog() -> None:
    import ctypes

    dialog = _wait_for_file_dialog(timeout_s=0.5)
    if dialog:
        from app.runtime import input_gate

        input_gate.dispatch("window_close", "leftover file dialog",
                            lambda: ctypes.WinDLL("user32").PostMessageW(int(dialog.get("window_handle") or 0), 0x0010, 0, 0))


def _read_screen_pixels(picture: str, words: str) -> dict[str, Any]:
    """Read the window's screenshot again with Windows' own OCR (on this computer, no AI
    service) - a second, pixel-level look at whether the post's words are on screen."""
    if not picture:
        return {"ran": False, "why": "no_screenshot"}
    try:
        from app.media import ocr

        lines = ocr.read_lines(Path(picture), timeout=60)
    except Exception as exc:  # noqa: BLE001
        return {"ran": False, "why": type(exc).__name__}
    if lines is None:
        return {"ran": False, "why": "ocr_unavailable"}
    joined = _plain("".join(lines))
    probe = words[:10]
    import difflib

    best = 0.0
    for i in range(0, max(1, len(joined) - len(probe) + 1)):
        best = max(best, difflib.SequenceMatcher(None, probe, joined[i:i + len(probe)]).ratio())
        if best >= 0.99:
            break
    return {"ran": True, "lines": len(lines), "post_words_read": round(best, 2),
            "shared_message_read": bool(_SHARED_RE.search("".join(lines)))}
