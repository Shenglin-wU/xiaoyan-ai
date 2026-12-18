"""Posting-style learning tool (Module C1).

learn_posting_style takes a batch of the user's own representative posts, extracts
a structured style profile, saves it (one per install), and reports a summary for
the user to confirm. The profile is later injected into draft generation so 小言
writes in the user's voice. Local + deterministic core (works without an API key).
"""

from __future__ import annotations

from typing import Optional

from app.agent import style_profile
from app.tools import results
from app.tools.contracts import STABLE, STAGED, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult
# S1 pure move: message/reporter layer lives in style_messages. _learn_from_screen uses
# _vision_unavailable; the message-string constants are private to style_messages.
from app.tools.style_messages import _vision_unavailable


def _available() -> bool:
    return True


def _learn(payload: dict) -> ToolResult:
    posts = payload.get("posts") or []
    posts = [str(p).strip() for p in posts if str(p).strip()]
    if len(posts) < 2:
        return results.fail("not_enough_posts",
                            "至少需要 2 篇貼文才能學風格；建議貼 5~10 篇代表作。")
    profile = style_profile.extract_style(posts)
    if not profile.get("sample_count"):
        return results.fail("no_usable_posts", "這些內容無法分析出風格。")
    style_profile.save_profile(profile)
    return results.ok(
        style_profile.summary(profile),
        {"profile": profile},
        executed=True, verified=True,
        verification_evidence=["style_profile_saved", f"samples={profile['sample_count']}"],
    )


def _map(args: dict) -> dict:
    return {"posts": list(args.get("posts") or [])}


# Geometry of the last scoped capture, so a vision-chosen point in the captured-window
# image maps back to absolute screen coords. Empty -> identity (whole-screen / tests).
_LAST_CAPTURE: dict = {}
_LAST_CAPTURE_REASON: dict = {"reason": ""}


def _capture_screen() -> str:
    """Capture ONLY the target browser window (never the whole screen / 小言's own
    control surface) and remember its geometry for coordinate mapping. Returns the
    image path, or "" when there is no legitimate target window (records the reason so
    the caller can stop honestly instead of operating 小言's own UI)."""
    try:
        from app.browser import scoped_capture

        cap = scoped_capture.capture_target_window()
        if not cap.get("ok"):
            _LAST_CAPTURE.clear()
            _LAST_CAPTURE_REASON["reason"] = cap.get("reason", "capture_failed")
            return ""
        _LAST_CAPTURE.clear()
        _LAST_CAPTURE.update(origin=cap["origin"], size=cap["size"],
                             image_size=cap["image_size"])
        _LAST_CAPTURE_REASON["reason"] = ""
        return cap.get("path", "")
    except Exception:  # noqa: BLE001
        _LAST_CAPTURE.clear()
        return ""


def _to_screen_point(pt, capture: Optional[dict] = None) -> Optional[tuple]:
    """Map a vision point (captured-window image space) to absolute screen coords using
    the geometry of the frame the point came FROM. Pass `capture` (that frame's snapshot)
    so a later capture overwriting the global can't corrupt this mapping (IP-1); falls
    back to _LAST_CAPTURE only for legacy callers. The point is still whatever vision
    chose — only the frame of reference is corrected."""
    from app.browser.vision import geometry

    cap = capture if capture is not None else _LAST_CAPTURE
    return geometry.map_point(pt, cap)   # S3: single geometry-mapping source


_REFUSED_IMAGE_MSG = {
    "image_path_blocked": "這個位置屬於系統或敏感資料區，我不會讀它，也不會送去給視覺模型看。",
    "not_an_image": "這不是圖片檔（png / jpg / webp 之類），我沒有讀它。",
    "image_too_large": "這張圖太大了（超過 20MB），我先不看。",
}


def _learn_from_screen(payload: dict) -> ToolResult:
    """C2 path 3: read the user's OWN visible posts from a screenshot via vision
    (when DOM/UIA reading failed) and learn the style. Honest when no vision
    backend — guides to pasting posts rather than faking."""
    from app.browser import vision_text_reader

    # What vision actually saw, so a failure can say which of three things happened:
    # nothing on screen, text but judged as other people's, or text that came back
    # empty. They used to collapse into one 「讀不到你的貼文」, which is a claim about
    # the user's page made from our own failure to recognise anything.
    seen = {"raw": 0, "reshare": 0, "empty": 0}
    target = int(payload.get("max_posts") or 10)
    fixed = (payload.get("image_path") or "").strip()

    if fixed:
        # A single fixed screenshot (e.g. provided / test) — one read, no exploration.
        res = vision_text_reader.read_posts(fixed, max_posts=target)
        if res.get("reason") in _REFUSED_IMAGE_MSG:
            # Not a vision outage: this file was never read or sent anywhere.
            return results.fail(res["reason"], _REFUSED_IMAGE_MSG[res["reason"]],
                                data={"image_path": fixed})
        if not res.get("available"):
            return _vision_unavailable(res)
        # Only the user's OWN ORIGINAL posts — skip reshares so others' content never
        # pollutes the style.
        raw_posts = res.get("posts") or []
        seen["raw"] = len(raw_posts)
        seen["reshare"] = sum(1 for p in raw_posts if not p.get("authored_by_user", True))
        seen["empty"] = sum(1 for p in raw_posts if not (p.get("text") or "").strip())
        posts = [p["text"] for p in raw_posts if p.get("authored_by_user", True)]
        explored = {"scrolls": 0, "reached_bottom": True}
    else:
        first = _capture_screen()
        if not first:
            reason = _LAST_CAPTURE_REASON.get("reason", "")
            if reason in ("no_target_browser", "target_is_control_surface"):
                # Self-isolation: never screenshot/operate 小言's own interface.
                return results.fail(
                    reason,
                    "我只在『指定的瀏覽器視窗』裡操作，不會對自己的聊天介面截圖或點擊。"
                    "目前找不到可操作的瀏覽器視窗（或前景是助理自己的控制頁面），"
                    "請把要操作的瀏覽器切到前景再試。")
            return results.fail("screenshot_failed", "目前無法擷取畫面來讀取貼文。")
        probe = vision_text_reader.read_posts(first, max_posts=target)
        if not probe.get("available"):  # honest on the very first read — specific reason
            return _vision_unavailable(probe)
        # Proactively scroll + re-read + expand truncated posts (generic exploration)
        # until we have the REQUESTED number of posts or the page bottom — not capped
        # at the screen-1 count.
        from app.browser import content_explorer

        # Stay-on-profile guard: scrolling (PageDown) can't leave the page, so an
        # all-reshares screen reached by scrolling is just the user's own reshare view
        # (not drift). Only a CLICK can navigate away — so the guard lives in the
        # expander: if an expand click lands on someone else's page, go back to the
        # user's OWN profile and discard the wrong page (never learn others' content).
        drift = {"detected": False, "recovers": 0}
        recover = _recover_to_profile((payload.get("platform") or ""), drift)
        # One shared session ties the reader and expander to the same round, so a drift
        # mid-round voids the round's remaining stale items (IP-2). Geometry rides on
        # each item (IP-1), so the style path needs no second global geometry store.
        session = {"round": 0, "aborted_round": None}
        # Let the exploration depth scale with the requested count (content_explorer
        # derives max_scrolls/max_expands from target_count) — don't cap it at 8.
        explored = content_explorer.gather(read=_screen_post_reader(target, session=session, seen=seen),
                                           scroll=_page_scroller(),
                                           expand_item=_post_expander(on_drift=recover, session=session),
                                           target_count=target,
                                           is_cancelled=_style_cancelled)
        posts = explored["items"]

    if explored.get("cancelled") or _style_cancelled():
        return results.fail("cancelled", "已停止讀取，沒有繼續學習或儲存新的風格資料。")

    if len(posts) < 2:
        # If we were pulled onto someone else's page and couldn't get enough of the
        # user's own posts back, say THAT honestly — never learn others' content.
        if not fixed and drift.get("detected"):
            return results.fail(
                "navigated_off_profile",
                "讀取時被導離你的個人頁（可能畫面上點到了別人的連結）；我已嘗試回到你的頁面，"
                "但仍讀不到足夠你本人的貼文。我沒有學任何別人的內容、也沒有編造。")
        # Honest: explored and still couldn't read enough of the user's OWN ORIGINAL
        # posts (reshares don't count). NO paste request, never fabricate.
        # Name what actually happened. Vision judging every post as a reshare is not
        # the same as an empty page, and telling the user the second when the first
        # is true is a claim about their page built out of our own uncertainty.
        bottom = "，而且已經捲到底了" if (explored.get("reached_bottom")
                                                or explored.get("stagnated")) else ""
        if seen["raw"] and seen["reshare"] >= seen["raw"]:
            return results.fail(
                "posts_all_judged_reshares",
                "我在你的頁面上看到 " + str(seen["raw"]) + " 則貼文，"
                "但每一則都被判成「轉貼別人的」，所以沒有拿來學。"
                "如果那些其實是你自己寫的，跟我說一聲，我再讀一次。")
        if seen["raw"] and seen["empty"] >= seen["raw"]:
            return results.fail(
                "posts_read_empty",
                "畫面上看得到貼文的位置，但內文沒有讀出來（可能還在載入）。我沒有編任何內容。")
        return results.fail(
            "no_posts_read",
            "我捲動探索了你的個人頁，但畫面上沒有讀到可以學的貼文" + bottom + "。")
    profile = style_profile.extract_style(posts)
    if not profile.get("sample_count"):
        return results.fail("no_usable_posts", "讀到的內容無法分析出風格。")
    style_profile.save_profile(profile)
    return results.ok(
        style_profile.summary(profile),
        {"profile": profile, "read_post_count": len(posts), "source": "vision",
         "scrolls": explored.get("scrolls", 0)},
        executed=True, verified=True,
        verification_evidence=["vision_read_posts", f"posts={len(posts)}", "style_profile_saved"])


def _recover_to_profile(platform: str, drift: dict, *, budget: int = 3):
    """Navigate back to the user's OWN profile after drifting onto another page.
    Re-uses browser_open_my_profile (current-login only). Bounded by `budget`."""
    def recover() -> bool:
        from app.agent import executor

        drift["detected"] = True
        if drift.get("recovers", 0) >= budget:
            return False
        drift["recovers"] = drift.get("recovers", 0) + 1
        r = executor.run_tool("browser_open_my_profile", {"platform": platform}, confirmed=True)
        return bool(getattr(r, "success", False) and getattr(r, "verified", False))

    return recover


def _screen_post_reader(max_posts: int, session: Optional[dict] = None,
                        seen: Optional[dict] = None):
    """A content_explorer reader: capture the current view and vision-read its posts,
    returning only the user's OWN-ORIGINAL ones (reshares filtered) with their
    truncated flag + expand point. Reading after a scroll never navigates, so it does
    NOT trigger drift recovery — an all-reshares screen here is just the user's own
    reshare view (the click-time guard in _post_expander handles real drift).

    Each item carries its OWN frame's capture geometry (a snapshot taken now), so the
    expander maps that item's point with the frame it was READ from — never a later
    frame that overwrote the global (IP-1). A `session` marks round boundaries so a
    drift mid-round can void the round's remaining stale items (IP-2)."""
    from app.browser import profile_guard, vision_text_reader

    def read():
        if session is not None:
            session["round"] = session.get("round", 0) + 1
            session["aborted_round"] = None   # a fresh frame clears any prior abort
        path = _capture_screen()
        if not path:
            return []
        frame = dict(_LAST_CAPTURE)           # snapshot THIS frame's geometry (IP-1)
        raw = vision_text_reader.read_posts(path, max_posts=max_posts).get("posts") or []
        if seen is not None:
            seen["raw"] += len(raw)
            seen["reshare"] += sum(1 for p in raw if not p.get("authored_by_user", True))
            seen["empty"] += sum(1 for p in raw if not (p.get("text") or "").strip())
        return [{"text": p.get("text", ""), "truncated": bool(p.get("truncated")),
                 "item_ref": {"point": p.get("expand"), "capture": frame}}
                for p in profile_guard.own_posts(raw)]

    return read


def _page_scroller():
    """A content_explorer scroll: page the current browser view down (generic)."""
    def scroll():
        from app.browser import runtime_router

        r = runtime_router.execute("scroll", {"direction": "down", "times": 1})
        return bool(r.get("success"))

    return scroll


def _style_cancelled() -> bool:
    """The direct style-learning route shares the global active task token."""
    from app.agent import cancellation

    return cancellation.active_cancelled()


def _record_experience(point, capture, outcome: str) -> None:
    """Record an expand outcome to the experience memory (situation→action→outcome).
    Independent + safe-degraded: never touches the per-frame geometry/session and never
    raises — the experience system can't disturb the live operation."""
    try:
        from app.agent import experience_memory as exp

        fs = (capture or {}).get("image_size")
        exp.record({"page_type": "profile", "stage": "read_posts"},
                   {"role": "expand_control",
                    "position": exp.position_bucket(point=point, frame_size=fs)},
                   outcome)
    except Exception:  # noqa: BLE001
        pass


def _ref_point_capture(item_ref):
    """Unpack an item_ref into (point, capture). Supports the reader's dict form
    {point, capture} and a legacy raw [x,y] (capture=None -> global fallback)."""
    if isinstance(item_ref, dict):
        return item_ref.get("point"), item_ref.get("capture")
    return item_ref, None


def _post_expander(on_drift=None, session: Optional[dict] = None):
    """A content_explorer expand_item: click the post's expand control (its [x,y]),
    re-read, and return the now-full text. We only ever click an EXPAND control the
    reader supplied (never an avatar/name link). If the click still navigated away
    (view became someone else's page), navigate back via on_drift and DISCARD the
    wrong-page text (return None) — never use another person's content.

    IP-1: map each point with ITS OWN frame's geometry (carried on item_ref), not the
    global. IP-2: once this round has drifted+recovered, the round's remaining items
    are based on a now-stale frame — never click their old coords on the recovered
    page; drop them so the next round re-reads fresh."""
    from app.browser import existing_browser_executor as uia
    from app.browser import profile_guard, vision_text_reader, vision_trace

    def expand(item_ref):
        # IP-2: this round already drifted -> remaining stale items must not be clicked.
        if session is not None and session.get("aborted_round") == session.get("round"):
            return None
        point, capture = _ref_point_capture(item_ref)
        if not point or len(point) < 2:
            return None
        # IP-1: absolute coords from the frame THIS item was read in (no global reliance).
        pt = _to_screen_point(point, capture=capture) or (int(point[0]), int(point[1]))
        try:
            uia.click_at(int(pt[0]), int(pt[1]))
        except Exception:  # noqa: BLE001
            return None
        path = _capture_screen()
        if not path:
            return None
        raw = vision_text_reader.read_posts(path, max_posts=10).get("posts") or []
        if profile_guard.is_off_profile(raw):     # the click navigated off the profile
            vision_trace.record("expand", screenshot=path, decision="drifted_off_profile_discarded",
                                meta={"clicked_point": list(point)})
            _record_experience(point, capture, "drifted_off_profile")   # learn: this kind drifted
            if session is not None:
                session["aborted_round"] = session.get("round")  # void rest of this round
            if on_drift:
                on_drift()                        # return to the user's own profile
            return None                           # discard — never read others' content
        vision_trace.record("expand", screenshot=path, decision="expanded",
                            meta={"clicked_point": list(point)})
        _record_experience(point, capture, "expanded")                  # learn: this worked
        texts = [p.get("text", "") for p in profile_guard.own_posts(raw)]
        return max(texts, key=len) if texts else None  # the expanded post is now full

    return expand


def _map_screen(args: dict) -> dict:
    return {"image_path": str(args.get("image_path") or ""),
            "max_posts": int(args.get("max_posts") or 10),
            "platform": str(args.get("platform") or "")}


# ── C3: learn style by reading the user's OWN posts from the profile DOM (S2-4) ──
def _assemble_from_read(read: dict, platform: str = "") -> ToolResult:
    """The site is named by the caller, not assumed.

    These messages said Facebook whatever page was actually being read, so a user
    on Threads or LinkedIn was told to log in to Facebook. The tool takes a
    platform argument; the messages just never received it.
    """
    """Pure decision over a `read_profile_posts` worker result → ToolResult.

    Conservative, honest, never fabricates (S2-4):
      - a checkpoint/anomaly verdict → STOP, learn nothing, report honestly;
      - fewer than 2 of the user's OWN-ORIGINAL posts → honest 'not enough', never
        pad with reshares or invent text;
      - otherwise extract + save the style from ONLY the own-original post texts.
    Offline-testable: takes the worker dict, returns the ToolResult, no browser.
    """
    site = (platform or "").strip() or "這個網站"
    if not isinstance(read, dict) or not read.get("success"):
        error_type = (read.get("error_type", "read_failed")
                      if isinstance(read, dict) else "read_failed")
        if error_type == "not_own_profile":
            return results.fail(
                error_type,
                "目前頁面不是已驗證的本人個人頁，我已停止，沒有讀取或學習這個頁面的貼文。",
            )
        return results.fail(
            error_type,
            "我沒能讀到你個人頁上的貼文文字。我沒有亂讀別的頁，也沒有編造內容。",
        )
    ck = read.get("checkpoint") or {}
    if ck.get("checkpoint"):
        # Any security checkpoint / verification → stop immediately, do not learn.
        return results.fail(
            "checkpoint_detected",
            "我一偵測到" + site + "出現安全驗證／異常檢查的畫面就立刻停下來了，"
            "完全沒有繼續讀、也沒有學任何內容，更不會去點它。請你親手處理那個驗證，"
            "確認沒問題後再讓我繼續。")
    own = [str(p.get("text") or "").strip()
           for p in (read.get("own_posts") or []) if str(p.get("text") or "").strip()]
    if len(own) < 2:
        # Diagnostic: distinguish 'page had nothing' (likely not logged in / not loaded) from
        # 'read some but too few own' (sparse posts or mis-classification) so the next step is clear.
        total = len([p for p in (read.get("posts") or []) if str(p.get("text") or "").strip()])
        if total == 0:
            msg = ("我到了你的個人頁，但頁面上一篇貼文都沒讀到。最可能是這個背景瀏覽器還沒登入" + site + "，"
                   "或貼文還沒載入。請先在我開的那個瀏覽器視窗登入" + site + "，再叫我一次。我沒有編造任何內容。")
        else:
            msg = (f"我讀到了 {total} 篇貼文，但只有 {len(own)} 篇判定是你本人原創（轉貼他人的我不算），"
                   "不足以分析風格（至少要 2 篇）。可能是你的原創貼文偏少，或頁面結構讓我少抓了幾篇。"
                   "你可以多發幾篇，或直接貼上 5~10 篇代表作讓我學。我沒有硬湊、也沒有編造。")
        return results.fail("not_enough_own_posts", msg)
    profile = style_profile.extract_style(own)
    if not profile.get("sample_count"):
        return results.fail("no_usable_posts", "讀到的內容無法分析出風格。")
    style_profile.save_profile(profile)
    return results.ok(
        style_profile.summary(profile),
        {"profile": profile, "read_post_count": len(own), "source": "profile_dom",
         "stopped_reason": read.get("stopped_reason"), "scrolls": read.get("scrolls", 0)},
        executed=True, verified=True,
        verification_evidence=["profile_dom_read", f"own_posts={len(own)}", "style_profile_saved"])


def _learn_from_profile_dom(payload: dict) -> ToolResult:
    """Open the user's OWN profile (S2-1/S2-2 verified), read OWN-ORIGINAL post text
    from the DOM (read-only, checkpoint-guarded, ≤5 posts), then learn the style.
    Never logs in, never clicks/interacts, never reads others' content."""
    from app.agent import executor
    from app.browser import runtime_router

    platform = (payload.get("platform") or "facebook").strip()
    max_posts = max(1, min(int(payload.get("max_posts") or 5), 5))

    opened = executor.run_tool("browser_open_my_profile", {"platform": platform}, confirmed=True)
    if not (getattr(opened, "success", False) and getattr(opened, "verified", False)):
        # Honest: surface the open_my_profile reason (login_required / not reached …).
        msg = getattr(opened, "error_message", "") or \
            "我沒能可靠到你本人的個人檔案頁，所以沒有開始讀貼文（不硬衝、不亂讀別的頁）。"
        return results.fail(getattr(opened, "error_type", "profile_not_reached") or "profile_not_reached", msg)

    read = runtime_router.execute("read_profile_posts", {"max_posts": max_posts}, timeout=60)
    if _style_cancelled():
        return results.fail("cancelled", "已停止讀取，沒有繼續學習或儲存新的風格資料。")
    return _assemble_from_read(read, platform)


def _map_profile_dom(args: dict) -> dict:
    return {"platform": str(args.get("platform") or "facebook"),
            "max_posts": int(args.get("max_posts") or 5)}


_SPECS = [
    ToolSpec(
        name="learn_posting_style",
        description="學習並儲存使用者的發文風格（語氣、句長、emoji 與 hashtag 習慣、開頭結尾與用詞），"
                    "存成風格檔；之後寫貼文草稿時系統會自動注入此風格，不必再提醒。"
                    "當使用者說『學我的風格／照我的語氣寫貼文』時啟動。取得使用者貼文的優先順序（不要動不動就要連結）："
                    "① 先用 browser_open_my_profile 進到使用者『自己的個人頁』，讀他自己近 5~10 篇貼文 → "
                    "② 頁面結構讀不到時改用 learn_style_from_screen 以視覺讀畫面上的貼文 → "
                    "③ 都讀不到，才請使用者直接貼上 5~10 篇代表貼文。把取得的貼文文字（list，至少 2 篇）交給本工具即完成學習。",
        parameters_schema={"type": "object", "properties": {
            "posts": {"type": "array", "items": {"type": "string"},
                      "description": "使用者本人的數篇貼文全文（建議 5~10 篇）"}},
            "required": ["posts"]},
        handler=_learn, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="style",
    ),
    ToolSpec(
        name="learn_style_from_screen",
        description="用視覺讀取使用者本人、已登入頁面（如 Facebook）上看得到的貼文文字並學習其風格。"
                    "當 DOM／頁面結構讀不到貼文時改用這個（會擷取畫面交給視覺模型讀文字，只把讀到的文字用來學風格，"
                    "不外流）。讀不到或沒有視覺模型時會誠實回報，請改用 learn_posting_style 貼上代表貼文。",
        parameters_schema={"type": "object", "properties": {
            "image_path": {"type": "string",
                           "description": "可選：已擷取的頁面截圖路徑；省略則擷取目前畫面"},
            "max_posts": {"type": "integer", "description": "最多讀取幾篇（預設 10）"}}},
        handler=_learn_from_screen, capability=_available, payload_mapper=_map_screen,
        risk_level="low", state=STABLE, has_integration_test=True, domain="style",
    ),
    ToolSpec(
        name="learn_style_from_profile_dom",
        description="讀取使用者本人個人頁上『自己原創』的貼文文字（DOM 純文字、唯讀，不點不互動、"
                    "最多 5 篇、一遇安全驗證即停）並學習其風格。當頁面結構可直接讀到貼文時優先使用。"
                    "讀不到、被導離本人頁或遇到驗證時會誠實回報，不硬湊、不編造。",
        parameters_schema={"type": "object", "properties": {
            "platform": {"type": "string", "description": "平台（預設 facebook）"},
            "max_posts": {"type": "integer", "description": "最多讀取幾篇本人原創貼文（上限 5，預設 5）"}}},
        handler=_learn_from_profile_dom, capability=_available, payload_mapper=_map_profile_dom,
        # STAGED: registered + executable for tests, but NOT exposed to the LLM until the
        # real-machine FB read is done (with the user watching) and records manifest
        # evidence. The deterministic core + DOM extraction are offline/integration-tested.
        risk_level="low", state=STAGED, has_integration_test=False, domain="style",
    ),
]

for _spec in _SPECS:
    register(_spec)
