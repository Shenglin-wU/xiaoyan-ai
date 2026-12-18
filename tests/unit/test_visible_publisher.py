"""M9 / M9-B (owner, 2026-11-16): a long-running social assignment publishes through the
VISIBLE computer - the browser tools 小言 uses everywhere - never through a platform's
backend; one instruction may manage several destinations, each on its own.

Offline here: the screen is a stand-in that answers the same tool calls a real page
would, with the multi-step composers of the local mock site (a button that opens a
dialog, 下一步 pages, Instagram's picture-first stages, a group's required topic, rules to
agree, an identity switcher, posts held for a group's review). The live run on the real
desktop is tests/integration/test_visible_publishing_live.py."""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from app.assignments import commands, engine, store
from app.runtime import run_ledger
from app.social import account_guard, destinations, visible_publisher as vp
from app.tools import results

URL = "http://127.0.0.1:9/d/fb-page"
PAGE = "好宅日常（虛構粉專）"
PROFILE = "王小明（虛構個人檔案）"
DEST = {"platform": "facebook", "kind": "page", "name": PAGE, "entry_url": URL}
POST = "早安！看屋時記得白天、晚上各去一次，採光和噪音差很多。"
DIALOG = [100, 100, 700, 600]
OUTSIDE = [100, 700, 200, 730]


class Screen:
    """A multi-step composer, answering 小言's tool calls like the mock site's page."""

    def __init__(self, flow="facebook", identity=PAGE, condition="ok", posts=(), offered=(PROFILE, PAGE)):
        self.flow, self.identity, self.condition = flow, identity, condition
        self.offered = list(offered)
        self.posts, self.pending, self.unseen = list(posts), [], []
        self.box, self.attached, self.choice = "", "", ""
        self.stage = 0                       # 0 feed; facebook 1 compose 2 settings; instagram 1..4
        self.menu = self.file_dialog = False
        self.message = ""
        self.calls: list[str] = []

    # what UIA would list
    def _elements(self):
        b = lambda ref, name, box=DIALOG[:2] + [DIALOG[0] + 80, DIALOG[1] + 30], role="button": {  # noqa: E731
            "ref": ref, "role": role, "name": name, "bounds": box}
        els = []
        if self.condition == "rules" and self.stage == 0:
            return [b("r1", "我已閱讀並同意社團規則", role="checkbox"), b("r2", "同意並繼續")]
        for i, _ in enumerate(self.posts[:3]):
            els.append(b(f"f{i}a", "讚", OUTSIDE))
            els.append(b(f"f{i}b", "分享" if self.flow != "instagram" else "分享貼文", OUTSIDE))
        if self.stage == 0:
            els.append(b("s1", "切換身分", [10, 10, 80, 30]))
            els.append(b("n1", {"facebook": "在想些什麼？", "group": "撰寫貼文…", "instagram": "建立新貼文",
                                "threads": "有什麼新鮮事？"}[self.flow], [100, 60, 600, 90]))
            if self.menu:
                els += [b(f"m{i}", n, [10, 40 + 30 * i, 200, 60 + 30 * i], role="menuitem")
                        for i, n in enumerate(self.offered)]
            return els
        els.append({"ref": "dlg", "role": "dialog", "name": "建立貼文", "bounds": DIALOG})
        inside = lambda ref, name, role="button": b(ref, name, [150, 150 + 10 * len(ref), 300, 170 + 10 * len(ref)],  # noqa: E731
                                                    role)
        if self.flow in ("facebook", "group", "threads"):
            if self.stage == 1:
                box = {"facebook": "在想些什麼？", "group": "撰寫貼文…", "threads": "有什麼新鮮事？"}[self.flow]
                els.append({**inside("t1", box, "edit"), "value": self.box})
                els.append(inside("m1", "相片／影片" if self.flow != "threads" else "附加媒體"))
                if self.flow == "group":
                    els.append({**inside("c1", "貼文主題", "combobox"), "value": self.choice})
                els.append(inside("x1", "下一步" if self.flow == "facebook" else "發佈"))
            if self.stage == 2:
                els += [inside("p1", "發佈"), inside("p2", "返回")]
        if self.flow == "instagram":
            if self.stage == 1:
                els.append(inside("u1", "從電腦選擇"))
            if self.stage in (2, 3):
                els.append(inside("x1", "下一步"))
            if self.stage == 4:
                els.append({**inside("t1", "撰寫說明文字…", "edit"), "value": self.box})
                els.append(inside("p1", "分享"))
        return els

    def _page(self) -> str:
        if self.condition == "login":
            return "登入小言測試社群 請先登入才能繼續。 電子郵件或手機號碼 密碼 登入 忘記密碼？"
        if self.condition == "rules" and self.stage == 0:
            return "社團規則 發文前請先閱讀並同意社團規則。"
        text = f"已登入：測試帳號 目前身分：{self.identity}\n"
        if self.stage:
            text += f"以「{self.identity}」身分{'分享' if self.flow == 'instagram' else '發佈'}\n"
        if self.condition == "restricted":
            text += "你的帳號暫時受到限制：我們偵測到異常活動。\n"
        if self.attached:
            text += f"已附加：{self.attached}\n"
        if self.message:
            text += self.message + "\n"
        if self.pending:
            text += "你的待審核貼文（等待管理員審核）\n" + "\n".join(self.pending) + "\n"
        return text + "\n".join(self.posts)

    def _reload(self):
        self.stage, self.menu, self.box, self.attached, self.message = 0, False, "", "", ""
        self.posts[:0], self.unseen = self.unseen, []     # what the server took shows after a reload

    def dispatch(self, name, args=None):
        args = args or {}
        self.calls.append(name)
        ref = str(args.get("target_ref") or "")
        if name == "browser_open_new_tab":
            self._reload()
            return results.ok("opened", {"active_backend": "existing_uia"}, verified=True)
        if name == "browser_snapshot":
            extra = {"obstruction": {"reason": "login_required"}} if self.condition == "login" else {}
            return results.ok("", {"revision": 1, "groups": {"all": [] if self.condition == "login" else self._elements()},
                                   **extra})
        if name == "browser_read_page":
            return results.ok("", {"text": self._page()}, verified=True)
        if name == "browser_press_key":
            if args.get("key") == "F5":
                self._reload()
            if args.get("key") == "Escape":
                self.menu = False
            return results.ok("key", {}, verified=True)
        if name == "browser_click":
            if ref == "s1":
                self.menu = True
            elif ref.startswith("m") and self.menu:
                self.identity, self.menu = self.offered[int(ref[1:])], False
            elif ref == "n1":
                self.stage = 1
            elif ref in ("m1", "u1"):
                self.file_dialog = True
            elif ref == "x1":
                self.stage += 1
            else:
                raise AssertionError(f"clicked {ref} - not a control a composer step needs")
            return results.ok("clicked", {"active_backend": "existing_uia"}, verified=True)
        if name == "browser_type":
            assert ref == "t1", "typed only into the composer box"
            self.box = args["text"]
            return results.ok("typed", {"active_backend": "existing_uia"}, verified=True)
        if name == "browser_select_option":
            self.choice = args.get("label") or ""
            return results.ok("chosen", {}, verified=True)
        if name == "browser_upload_file":
            assert self.file_dialog, "a file goes in only through the dialog the page's button opened"
            self.attached, self.file_dialog = Path(args["local_path"]).name, False
            if self.flow == "instagram":
                self.stage = 2
            return results.ok("file", {"active_backend": "existing_uia"}, verified=True,
                              verification_evidence=["file_dialog_filled", "file_dialog_accepted"])
        if name == "browser_find_primary_commit_action":
            cands = [e for e in self._elements() if e["role"] == "button"
                     and e["name"] in ("分享", "發佈", "分享貼文")]
            cands.sort(key=lambda e: e["ref"].startswith("p"))        # the feed's 「分享」 ranked first
            return results.ok("", {"candidates": cands, "primary": cands[0] if cands else {}})
        if name == "browser_commit_action":
            assert ref.startswith("p") or ref == "x1", f"pressed {ref}: not the composer's publish button"
            if self.condition in ("fail", "error_but_posted"):
                self.message = "發佈失敗，請稍後再試"
                if self.condition == "error_but_posted":
                    self.unseen.insert(0, self.box)
                return results.fail("commit_unverified", "no change")
            if self.condition == "silent":
                return results.fail("commit_unverified", "no change")
            if self.condition == "approval":
                self.pending.insert(0, self.box)
            else:
                self.posts.insert(0, self.box)
            self.stage, self.box, self.attached, self.message = 0, "", "", "貼文已分享"
            return results.ok("published", {"active_backend": "existing_uia"}, verified=True)
        raise AssertionError(f"unexpected tool {name}")


@pytest.fixture()
def screen(monkeypatch):
    s = Screen()
    from app.tools import registry

    holder = {"screen": s}
    monkeypatch.setattr(registry, "dispatch", lambda name, args=None: holder["screen"].dispatch(name, args))
    from app.browser import runtime_router

    monkeypatch.setattr(runtime_router, "page_controls", lambda: [])     # the stand-in's groups are the whole read
    monkeypatch.setattr(vp, "_wait_for_file_dialog", lambda timeout_s=6.0: {"title": "開啟", "class_name": "#32770"}
                        if holder["screen"].file_dialog else None)
    monkeypatch.setattr(vp, "_close_leftover_file_dialog", lambda: None)
    monkeypatch.setattr(vp.time, "sleep", lambda s_: None)
    monkeypatch.setattr(vp, "_read_screen_pixels", lambda picture, words: {"ran": False})

    def use(new: Screen) -> Screen:
        holder["screen"] = new
        return new

    s.use = use
    return s


def _media(tmp_path):
    p = tmp_path / "採光.jpg"
    p.write_bytes(b"\xff\xd8\xff" + b"0" * 64)
    return str(p)


# ── the publisher reads the screen and decides ───────────────────────────────────
def test_a_multi_step_composer_is_opened_filled_and_published_once(screen, tmp_path):
    pressed = []
    out = vp.publish(destination=DEST, text=POST, media=[_media(tmp_path)],
                     before_press=lambda: pressed.append(list(screen.calls)))
    assert out["status"] == vp.PUBLISHED and out["attached"] == ["採光.jpg"]
    assert screen.posts == [POST] and screen.calls.count("browser_commit_action") == 1
    assert pressed and "browser_commit_action" not in pressed[0]       # written down before the press
    decided = [s["action"] for s in out["steps"] if s.get("step") == "decide"]
    assert decided == ["open_entry", "type", "attach", "next", "publish"]


def test_the_feeds_share_button_is_never_taken_for_the_composers(screen):
    screen.posts = ["上週的貼文"]
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.PUBLISHED and screen.posts == [POST, "上週的貼文"]


def test_instagram_picture_first_then_crop_edit_caption_share(screen, tmp_path):
    s = screen.use(Screen(flow="instagram", identity="haozhai.daily（虛構）"))
    dest = {"platform": "instagram", "kind": "account", "name": "haozhai.daily（虛構）", "entry_url": URL}
    out = vp.publish(destination=dest, text=POST, media=[_media(tmp_path)])
    assert out["status"] == vp.PUBLISHED and s.posts == [POST]
    decided = [x["action"] for x in out["steps"] if x.get("step") == "decide"]
    assert decided == ["open_entry", "attach", "next", "next", "type", "publish"]


def test_the_identity_is_switched_to_the_destinations_own_and_only_that(screen):
    s = screen.use(Screen(identity=PROFILE))
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.PUBLISHED and s.identity == PAGE
    s2 = screen.use(Screen(identity=PROFILE, offered=(PROFILE, "另一個粉專（虛構）")))
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.BLOCKED and out["stage"] == "identity" and s2.identity == PROFILE
    assert "browser_type" not in s2.calls and "browser_commit_action" not in s2.calls


def test_a_groups_required_topic_is_chosen_and_its_review_is_not_publication(screen):
    s = screen.use(Screen(flow="group", identity=PROFILE, condition="approval"))
    dest = {"platform": "facebook", "kind": "group", "name": PROFILE, "entry_url": URL, "choices": {"貼文主題": "社區活動"}}
    out = vp.publish(destination=dest, text=POST)
    assert out["status"] == vp.SUBMITTED and s.choice == "社區活動" and s.pending == [POST] and s.posts == []


def test_rules_to_agree_are_the_owners_and_nothing_is_ticked(screen):
    s = screen.use(Screen(flow="group", identity=PROFILE, condition="rules"))
    out = vp.publish(destination={"platform": "facebook", "kind": "group", "name": PROFILE, "entry_url": URL},
                     text=POST)
    assert out["status"] == vp.NEEDS_OWNER and out["handoff"] and "同意" in out["message"]
    assert not {"browser_click", "browser_type", "browser_commit_action"} & set(s.calls)


def test_a_post_already_on_the_page_is_not_posted_again(screen):
    screen.posts = [POST]
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.ALREADY and "browser_commit_action" not in screen.calls
    assert "browser_type" not in screen.calls and screen.posts == [POST]


@pytest.mark.parametrize("condition,expect_pause", [("login", "login_required"), ("restricted", "account_warning")])
def test_a_sign_in_or_a_warning_stops_before_anything_is_typed(screen, condition, expect_pause):
    screen.condition = condition
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.NEEDS_OWNER and out["pause"] == expect_pause and out["handoff"]
    assert not {"browser_type", "browser_click", "browser_commit_action"} & set(screen.calls)


def test_an_unclear_result_is_looked_at_again_never_pressed_again(screen):
    s = screen.use(Screen(condition="error_but_posted"))
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.PUBLISHED and out["reloaded"] and s.calls.count("browser_commit_action") == 1
    s = screen.use(Screen(condition="fail"))
    assert vp.publish(destination=DEST, text=POST)["status"] == vp.NOT_SENT
    s = screen.use(Screen(condition="silent"))
    out = vp.publish(destination=DEST, text=POST)
    assert out["status"] == vp.UNCERTAIN and s.calls.count("browser_commit_action") == 1


def test_owner_presses_mode_stops_with_everything_in_place(screen, monkeypatch):
    s = screen.use(Screen())
    handed = []
    clock = {"t": 1000.0}
    monkeypatch.setattr(vp.time, "time", lambda: clock.__setitem__("t", clock["t"] + 5) or clock["t"])
    out = vp.publish(destination=DEST, text=POST, owner_presses=True, owner_wait_s=20,
                     before_press=lambda: handed.append(s.box))
    assert out["status"] == vp.OWNER_TO_PRESS and handed == [POST] and s.box == POST
    assert "browser_commit_action" not in s.calls


def test_a_lost_window_before_the_press_is_reported_as_such(screen, monkeypatch):
    s = screen.use(Screen())
    monkeypatch.setattr(vp._Run, "_alive", lambda self: "browser_type" not in s.calls)
    out = vp.publish(destination=DEST, text=POST, window="123")
    assert out["status"] == vp.WINDOW_LOST and "browser_commit_action" not in s.calls


def test_a_real_platform_is_refused_before_anything_is_opened(screen):
    for url in ("https://www.facebook.com/", "https://www.threads.com/", "https://www.instagram.com/"):
        out = vp.publish(destination={**DEST, "entry_url": url}, text=POST)
        assert out["status"] == vp.BLOCKED and out["stage"] == "refused"
    assert screen.calls == []


def test_the_publisher_has_no_way_to_reach_a_platform_except_the_screen():
    source = Path(vp.__file__).read_text(encoding="utf-8")
    for forbidden in ("urllib.request", "http.client", "httpx", "requests", "socket", "mock_platform",
                      "graph.facebook", "/api/"):
        assert forbidden not in source, forbidden


# ── how much 小言 may do, per destination ─────────────────────────────────────────
def test_no_real_destination_is_ever_automatic():
    for (platform, kind) in destinations.PLATFORMS:
        real = {"platform": platform, "kind": kind, "entry_url": "https://www.example-social.com/x", "mode": "automatic"}
        assert destinations.effective_mode(real) != destinations.AUTOMATIC
    assert destinations.effective_mode({**DEST, "mode": "automatic"}) == destinations.AUTOMATIC
    assert destinations.effective_mode({**DEST, "entry_url": ""}) == destinations.DRAFT_ONLY


# ── the long-running assignment ───────────────────────────────────────────────────
SAY = "幫我經營 FB 粉專「好宅日常（虛構粉專）」，每天早上九點發一篇看屋小技巧，語氣親切"


def _day(hour=8, minute=0):
    return engine.now_local().replace(hour=hour, minute=minute, second=0, microsecond=0)


def _assignment(destination=None):
    out = commands.say(SAY)
    assert out["ok"], out
    a = out["assignment"]
    spec = {**a["spec"], "publisher": "visible", "writer": "template",
            "destination": destination or {"kind": "page", "name": DEST["name"], "entry_url": URL}}
    store.update(a["id"], spec=spec, created_at=_day(0).timestamp() - 3600, resumed_at=_day(0).timestamp() - 3600)
    return store.get(a["id"])


@pytest.fixture()
def on_screen(monkeypatch):
    """The assignment's visible publisher, with the window and the page stood in."""
    calls = {"publish": 0, "look": 0}
    seen = {"value": False, "pending": False}
    answer = {"status": vp.PUBLISHED, "message": "已在畫面上看到這篇", "screens": [], "stage": "verify"}

    @contextlib.contextmanager
    def fake_window(**kw):
        calls.setdefault("profiles", []).append(kw.get("profile_dir"))
        yield {"ok": True, "handle": "1"}

    def fake_publish(**kw):
        calls["publish"] += 1
        calls["owner_presses"] = kw.get("owner_presses")
        if answer["status"] in (vp.PUBLISHED, vp.UNCERTAIN, vp.SUBMITTED, vp.OWNER_TO_PRESS):
            # As the real publisher does: who the screen showed is kept with the run before
            # the press (Phase 3: a post is called done after an interruption only with it).
            kw["on_progress"]("identity_checked", {"identity_seen": kw["destination"]["name"],
                                                   "identity_how": "strong", "identity_at": 1.0})
            kw["on_progress"]("pressing", {})
            kw["before_press"]()
        return dict(answer)

    def fake_find(dest, text, **kw):
        calls["look"] += 1
        return {"seen": seen["value"], "pending": seen["pending"], "message": ""}

    from app.browser import job_window

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")      # the visible browser
    monkeypatch.setattr(job_window, "window", fake_window)
    monkeypatch.setattr(vp, "publish", fake_publish)
    monkeypatch.setattr(vp, "find_on_screen", fake_find)
    return calls, seen, answer


def _ready(a):
    engine.tick(_day(8, 10))
    d = store.draft_for(a["id"], _day(9).isoformat())
    engine.approve_draft(d["id"], POST)                    # the owner's own yes
    return store.get_draft(d["id"])


def test_an_approved_post_is_published_on_screen_at_its_time(on_screen):
    calls, _, _ = on_screen
    a = _assignment()
    _ready(a)
    engine.tick(_day(9, 1))
    d = store.draft_for(a["id"], _day(9).isoformat())
    assert d["status"] == engine.DONE and calls["publish"] == 1
    engine.tick(_day(9, 3))
    assert calls["publish"] == 1                           # never twice


def _cut_off(a, d, *, after_press: bool, identity_kept: bool = True):
    """What a crash leaves behind: a run written down, never finished, in another process."""
    key = engine._key(a, engine.datetime.fromisoformat(d["slot"]))
    run_ledger.begin(key, job=f"assignment:{a['id']}", title=a["title"], kind="post", platform="facebook")
    if after_press:
        with run_ledger.running(key):
            if identity_kept:
                run_ledger.note_evidence(expected_identity=DEST["name"], identity_seen=DEST["name"],
                                         identity_how="strong", identity_at=1.0, stage="pressed")
            run_ledger.mark_outward("publish")
    run_ledger._LIVE.discard(key)
    store.update_draft(d["id"], status=engine.PUBLISHING)


def test_cut_off_after_the_press_and_seen_on_screen_is_done_without_posting_again(on_screen):
    calls, seen, _ = on_screen
    a = _assignment()
    d = _ready(a)
    _cut_off(a, d, after_press=True)
    seen["value"] = True
    engine.tick(_day(9, 5))
    d = store.get_draft(d["id"])
    assert d["status"] == engine.DONE and calls["publish"] == 0 and calls["look"] == 1


def test_cut_off_after_the_press_with_no_identity_record_is_never_called_done(on_screen):
    """Seen on the page, but the run kept no word of who it was confirmed to be posting as:
    a post on a page is not proof of who posted it (Phase 3, 2026-12-09)."""
    calls, seen, _ = on_screen
    a = _assignment()
    d = _ready(a)
    _cut_off(a, d, after_press=True, identity_kept=False)
    seen["value"] = True
    engine.tick(_day(9, 5))
    d = store.get_draft(d["id"])
    assert d["status"] == engine.UNCERTAIN and d["identity_evidence"] == "missing"
    assert "身分證據不足" in d["result"] and calls["publish"] == 0


def test_cut_off_after_the_press_and_not_seen_stays_uncertain_and_is_never_pressed(on_screen):
    calls, seen, _ = on_screen
    a = _assignment()
    d = _ready(a)
    _cut_off(a, d, after_press=True)
    engine.tick(_day(9, 5))
    engine.tick(_day(9, 7))
    assert store.get_draft(d["id"])["status"] == engine.UNCERTAIN and calls["publish"] == 0


def test_cut_off_before_the_press_is_carried_out_again_once(on_screen):
    calls, _, _ = on_screen
    a = _assignment()
    d = _ready(a)
    _cut_off(a, d, after_press=False)
    engine.tick(_day(9, 5))
    assert store.get_draft(d["id"])["status"] == engine.DONE and calls["publish"] == 1


def test_an_unclear_result_is_looked_at_again_in_a_fresh_window(on_screen):
    calls, seen, answer = on_screen
    answer.update(status=vp.UNCERTAIN, message="按了發佈，但畫面上沒看到", look_again=True)
    seen["value"] = True
    a = _assignment()
    d = _ready(a)
    engine.tick(_day(9, 1))
    d = store.get_draft(d["id"])
    assert d["status"] == engine.DONE and calls == {**calls, "publish": 1, "look": 1}
    assert run_ledger.finished(engine._key(a, engine.datetime.fromisoformat(d["slot"])))["status"] == run_ledger.DONE


def test_a_window_lost_before_the_press_is_tried_again_once_then_failed(on_screen):
    calls, _, answer = on_screen
    answer.update(status=vp.WINDOW_LOST, message="視窗被關掉了")
    a = _assignment()
    d = _ready(a)
    engine.tick(_day(9, 1))
    assert store.get_draft(d["id"])["status"] == engine.READY
    engine.tick(_day(9, 2))
    assert store.get_draft(d["id"])["status"] == engine.FAILED and calls["publish"] == 2
    engine.tick(_day(9, 3))
    assert calls["publish"] == 2


def test_what_needs_the_owner_is_held_and_runs_after_the_owner_deals_with_it(on_screen):
    calls, _, answer = on_screen
    answer.update(status=vp.NEEDS_OWNER, handoff=True, message="畫面要求同意「社團規則」，同意規則或條款要你本人決定")
    a = _assignment()
    d = _ready(a)
    engine.tick(_day(9, 1))
    d = store.get_draft(d["id"])
    assert d["status"] == engine.HELD and d["handoff"] and store.get(a["id"])["status"] == store.ACTIVE
    answer.update(status=vp.PUBLISHED, message="已在畫面上看到這篇", handoff=False)
    engine.approve_draft(d["id"])                          # the owner agreed on the page, then approved again
    engine.tick(_day(9, 4))
    assert store.get_draft(d["id"])["status"] == engine.DONE and calls["publish"] == 2


def test_a_sign_in_wall_pauses_the_destination_and_says_why(on_screen):
    _, _, answer = on_screen
    answer.update(status=vp.NEEDS_OWNER, handoff=True, pause="account_warning",
                  message="畫面上有帳號警告「你的帳號暫時受到限制」，先停下來，不發文")
    a = _assignment()
    d = _ready(a)
    engine.tick(_day(9, 1))
    assert store.get_draft(d["id"])["status"] == engine.HELD
    assert account_guard.paused("facebook") and store.get(a["id"])["status"] != store.ACTIVE


def test_sent_for_a_groups_review_is_submitted_not_published(on_screen):
    _, _, answer = on_screen
    answer.update(status=vp.SUBMITTED, message="已送出，在等管理員審核")
    a = _assignment()
    d = _ready(a)
    engine.tick(_day(9, 1))
    assert store.get_draft(d["id"])["status"] == engine.SUBMITTED


def test_owner_presses_and_draft_only_destinations(on_screen):
    calls, _, answer = on_screen
    a = _assignment({"kind": "profile", "name": "王小明（虛構個人檔案）", "entry_url": URL, "mode": "owner_presses"})
    d = _ready(a)
    engine.tick(_day(9, 1))
    assert calls["owner_presses"] is True and store.get_draft(d["id"])["status"] == engine.DONE
    b = _assignment({"kind": "group", "name": "社團（虛構）", "entry_url": URL, "mode": "draft_only"})
    d = _ready(b)
    engine.tick(_day(9, 2))
    d = store.get_draft(d["id"])
    assert d["status"] == engine.HELD and "自己貼上" in d["hold_reason"] and calls["publish"] == 1


def test_a_factual_post_without_the_owners_own_yes_never_reaches_the_screen(on_screen):
    calls, _, _ = on_screen
    a = _assignment()
    engine.tick(_day(8, 10))
    d = store.draft_for(a["id"], _day(9).isoformat())
    engine.approve_draft(d["id"], "根據公告，今年房貸利率調升 0.125 個百分點。", simulated=True)
    engine.tick(_day(9, 1))
    assert calls["publish"] == 0
    assert store.get_draft(d["id"])["status"] == engine.HELD


# ── one instruction, several destinations ─────────────────────────────────────────
GROUP_SAY = ("幫我經營 FB 粉專「好宅日常（虛構粉專）」、IG「haozhai.daily（虛構）」和脆「haozhai.daily（虛構）」，"
             "每天早上九點發社區生活和看屋知識，語氣親切")


def test_one_sentence_makes_one_group_of_independent_destinations():
    out = commands.say(GROUP_SAY)
    assert out["ok"] and out.get("group"), out
    members = out["group"]["assignments"]
    assert [m["spec"]["platform"] for m in members] == ["facebook", "instagram", "threads"]
    assert len({m["id"] for m in members}) == 3
    assert all(m["spec"]["group_id"] == out["group"]["id"] for m in members)
    assert "三個" in out["message"] or "3 個" in out["message"]


def test_an_approval_for_one_destination_never_counts_for_another():
    from app.assignments import permissions

    members = commands.say(GROUP_SAY)["group"]["assignments"]
    engine.approve_auto_publish(members[0]["id"], True)
    assert permissions.auto_publish_allowed(members[0]["id"], "")
    assert not any(permissions.auto_publish_allowed(m["id"], "") for m in members[1:])
    assert not any(store.get(m["id"])["approval"].get("auto_publish") for m in members[1:])


def test_a_warning_on_one_platform_stops_only_that_platforms_destinations(on_screen):
    _, _, answer = on_screen
    members = commands.say(GROUP_SAY)["group"]["assignments"]
    for m in members:
        store.update(m["id"], spec={"publisher": "visible", "writer": "template",
                                    "destination": {"entry_url": URL}},
                     created_at=_day(0).timestamp() - 3600, resumed_at=_day(0).timestamp() - 3600)
    answer.update(status=vp.NEEDS_OWNER, handoff=True, pause="account_warning", message="帳號警告")
    fb = store.get(members[0]["id"])
    _ready(fb)
    engine.tick(_day(9, 1))
    assert account_guard.paused("facebook") and not account_guard.paused("threads")
    statuses = {store.get(m["id"])["spec"]["platform"]: store.get(m["id"])["status"] for m in members}
    assert statuses["facebook"] == store.PAUSED and statuses["threads"] == store.ACTIVE
    overview = engine.group_overview(_day(9, 2))
    assert len(overview["groups"]) == 1 and len(overview["groups"][0]["destinations"]) == 3


def test_the_destination_decides_the_platform_everywhere():
    """A Threads destination on an assignment first described as Facebook was recorded,
    rate-limited and paused as Facebook (M9-B live run): one place decides."""
    from app.social.assignment import SocialHandler

    a = {"spec": {"platform": "facebook", "destination": {"platform": "threads", "entry_url": URL}}}
    assert SocialHandler().platform(a) == "threads"
    assert SocialHandler().platform({"spec": {"platform": "instagram"}}) == "instagram"


def test_a_background_browser_is_never_operated(on_screen, monkeypatch):
    calls, _, _ = on_screen
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "isolated")
    a = _assignment()
    d = _ready(a)
    engine.tick(_day(9, 1))
    d = store.get_draft(d["id"])
    assert d["status"] == engine.FAILED and calls["publish"] == 0 and "看得見" in d["result"]


def test_destinations_are_operated_in_xiaoyans_own_browser_profile(on_screen):
    from app.social import observation

    calls, _, _ = on_screen
    a = _assignment()
    _ready(a)
    engine.tick(_day(9, 1))
    assert calls["profiles"] and set(calls["profiles"]) == {observation.profile_dir()}
