"""Phase 0 (owner, 2026-11-15): the seven safety and reliability fixes, tested without any
paid AI call, real credential, real account or real post.

1. a password is never typed - by program rule, whatever the model decides;
2. a table's values must come from what was read (provenance) before 「done」;
3. an overwrite is asked about truthfully, and recovery still works;
4. a post that may have gone out is never posted again after a crash or restart;
5. a scheduled post more than two hours late is skipped and said;
6. a scheduled run never generates AI media unasked;
7. account warnings, unexpected sign-in walls in scheduled runs and two failures in a
   row pause the account's automation until the owner resumes it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agent import executor, loop, progress, provenance, safety, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.routines import store
from app.runtime import notifications, proactive, run_ledger
from app.safety import credential_guard, spend_guard
from app.social import account_guard, schedule
from app.tools import results

PASSWORD = "Test-Only-2468"          # a made-up value: no real credential anywhere here


# ── 1. passwords ─────────────────────────────────────────────────────────────────
def test_a_password_the_owner_wrote_is_found_and_never_typed():
    said = f"用測試帳號 tester、密碼 {PASSWORD} 登入"
    assert credential_guard.given_secrets(said) == [PASSWORD]
    assert credential_guard.given_secrets("password: abc123xyz") == ["abc123xyz"]
    turn_context.set_owner_text(said)
    try:
        for tool, args in (("browser_type", {"target_ref": "r1", "text": PASSWORD}),
                           ("browser_set_field", {"target_ref": "r1", "value": PASSWORD}),
                           ("desktop_type_text", {"text": PASSWORD}),
                           ("browser_steps", {"steps": [{"do": "type", "ref": "r1", "text": "tester"},
                                                        {"do": "type", "ref": "r2", "text": PASSWORD}]})):
            verdict = safety.evaluate(tool, args)
            assert not verdict["allow"] and verdict["reason"] == credential_guard.REFUSED, tool
        # The user name and ordinary words still go in.
        assert safety.evaluate("browser_type", {"target_ref": "r1", "text": "tester"})["allow"]
    finally:
        turn_context.set_owner_text("")


def test_a_password_field_is_refused_at_the_keyboard(monkeypatch):
    from app.browser import existing_browser_executor as ex
    from app.browser import windows_uia_bridge as bridge

    sent = []
    monkeypatch.setattr(bridge, "focused_value",
                        lambda window=None: {"available": True, "role": "edit", "password": True})
    monkeypatch.setattr(ex.keyboard, "send_text", lambda *a, **k: sent.append(a) or 0)
    monkeypatch.setattr(ex.keyboard, "press_key", lambda *a, **k: sent.append(a) or True)
    r = ex.type_text("anything at all", window=123)
    assert r["error_type"] == credential_guard.REFUSED and not sent


def test_a_password_field_is_refused_in_a_desktop_program(monkeypatch):
    from app.desktop import worker

    monkeypatch.setattr(credential_guard, "focused_is_password", lambda: True)
    assert worker._type_text({"text": "x"})["error_type"] == credential_guard.REFUSED
    assert worker._set_text({"text": "x"})["error_type"] == credential_guard.REFUSED


def test_a_password_field_target_is_refused_before_anything_is_focused(monkeypatch):
    from app.browser import runtime_router as rr

    monkeypatch.setattr(rr, "_revision_of", lambda payload: 1)
    monkeypatch.setattr(rr, "_ref_still_means", lambda revision, ref: True)
    monkeypatch.setitem(rr._OBS, "fused_elements",
                        [{"source": "uia", "ref": "pw", "role": "edit", "name": "密碼", "password": True}])
    focused = []
    monkeypatch.setattr(rr.uia, "focus", lambda h: focused.append(h) or {"foreground": True})
    out = rr._fill_target("1", {"target_ref": "pw", "text": "hello"})
    assert out["error_type"] == credential_guard.REFUSED and not focused


def test_the_prompt_says_one_thing_about_signing_in():
    text = loop.SYSTEM_PROMPT if hasattr(loop, "SYSTEM_PROMPT") else ""
    import inspect

    source = inspect.getsource(loop)
    assert "登入一律交給使用者" in source
    assert "只有真正『登入帳號(輸入帳密)" not in source
    assert text is not None


# ── 3. overwrite ─────────────────────────────────────────────────────────────────
def test_an_overwrite_is_asked_about_naming_what_it_replaces(tmp_path):
    src = tmp_path / "清單_8_1.xlsx"
    dst = tmp_path / "清單_8.xlsx"
    src.write_bytes(b"new")
    dst.write_bytes(b"old")
    v = safety.evaluate("file_move", {"src": str(src), "dst": str(dst), "overwrite": True},
                        allowed_roots=[str(tmp_path)])
    assert v["allow"] and v["requires_confirmation"]
    assert "清單_8_1.xlsx" in v["summary"] and "取代" in v["summary"] and "清單_8.xlsx" in v["summary"]
    assert "復原" in v["summary"]
    dst.unlink()
    v = safety.evaluate("file_move", {"src": str(src), "dst": str(dst), "overwrite": True},
                        allowed_roots=[str(tmp_path)])
    assert "取代" not in v.get("summary", "")


def test_an_overwritten_file_still_comes_back(tmp_path):
    from app.files import service, undo_journal

    src, dst = tmp_path / "a.txt", tmp_path / "b.txt"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")
    op = service.move(str(src), str(dst), overwrite=True)
    assert op.ok and dst.read_text(encoding="utf-8") == "new"
    backup = op.data.get("replaced_backup")
    assert backup and open(backup, encoding="utf-8").read() == "old"
    assert undo_journal is not None


# ── 4 + 5. crash recovery, duplicates, lateness ──────────────────────────────────
def _book_post(text="今天天氣很好，大家出門走走", minutes=1):
    run_at = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    instruction = schedule.instruction_for({"platform": "facebook", "text": text})
    routine = store.create_once(title="排程貼文：Facebook", instruction=instruction, run_at=run_at)
    return routine, run_at


def _recorder(status="done"):
    calls = []

    def handler(message, conversation_id):
        calls.append(message)
        return {"status": status, "friendly_message": "好了"}
    return calls, handler


def _titles():
    return [n["title"] for n in notifications.list_notifications(limit=20)]


def test_a_post_cut_off_after_the_press_is_never_posted_again():
    routine, run_at = _book_post()
    # The process died after pressing 發布: the run and the press were written down first.
    key = proactive._run_key(store.get_routine(routine["id"]))
    run_ledger.begin(key, job=f"routine:{routine['id']}", kind="post", platform="facebook")
    with run_ledger.running(key):
        run_ledger.note_outward("browser_commit_action")
    run_ledger._LIVE.clear()                     # a new process: nothing of it is running
    calls, handler = _recorder()
    out = proactive.tick(handler, now=run_at + timedelta(minutes=3))
    assert calls == []
    assert out["outcomes"][routine["id"]] == "uncertain_not_rerun"
    assert run_ledger.get(key)["status"] == run_ledger.UNCERTAIN
    assert any("可能已經送出" in t for t in _titles())
    # And not on the next tick either.
    proactive.tick(handler, now=run_at + timedelta(minutes=10))
    assert calls == []


def test_a_run_cut_off_before_anything_went_out_may_run_again():
    routine, run_at = _book_post()
    key = proactive._run_key(store.get_routine(routine["id"]))
    run_ledger.begin(key, job=f"routine:{routine['id']}", kind="post", platform="facebook")
    run_ledger._LIVE.clear()
    calls, handler = _recorder()
    proactive.tick(handler, now=run_at + timedelta(minutes=3))
    assert len(calls) == 1
    assert run_ledger.get(key)["status"] == run_ledger.DONE


def test_a_press_without_a_confirmed_result_is_uncertain_not_retried(monkeypatch):
    routine, run_at = _book_post()

    def handler(message, conversation_id):
        run_ledger.note_outward("browser_commit_action")     # pressed, not verified
        return {"status": progress.PARTIAL, "friendly_message": "還沒看到貼文出現"}

    proactive.tick(handler, now=run_at + timedelta(minutes=2))
    entries = run_ledger.recent(kind="post")
    assert entries[0]["status"] == run_ledger.UNCERTAIN
    assert any("結果不確定" in t for t in _titles())
    assert store.get_routine(routine["id"])["enabled"] is False     # a one-off is not retried


def test_an_occurrence_already_finished_is_not_run_twice(monkeypatch):
    routine, run_at = _book_post()
    key = proactive._run_key(store.get_routine(routine["id"]))
    run_ledger.begin(key, job=f"routine:{routine['id']}", kind="post", platform="facebook")
    run_ledger.finish(key, run_ledger.DONE)
    calls, handler = _recorder()
    out = proactive.tick(handler, now=run_at + timedelta(minutes=3))
    assert calls == [] and out["outcomes"][routine["id"]] == "already_ran"


def test_a_post_more_than_two_hours_late_is_skipped_and_said():
    routine, run_at = _book_post()
    calls, handler = _recorder()
    out = proactive.tick(handler, now=run_at + timedelta(hours=2, minutes=5))
    assert calls == [] and out["outcomes"][routine["id"]] == "skipped_late"
    assert any("錯過的排程發文沒有補發" in t for t in _titles())
    assert store.get_routine(routine["id"])["enabled"] is False


def test_a_post_less_than_two_hours_late_still_goes():
    routine, run_at = _book_post()
    calls, handler = _recorder()
    proactive.tick(handler, now=run_at + timedelta(hours=1, minutes=50))
    assert len(calls) == 1


def test_other_routines_are_not_skipped_for_being_late():
    run_at = datetime.now(timezone.utc) + timedelta(minutes=1)
    store.create_once(title="整理下載", instruction="幫我整理下載資料夾", run_at=run_at)
    calls, handler = _recorder()
    proactive.tick(handler, now=run_at + timedelta(hours=5))
    assert calls == ["幫我整理下載資料夾"]


# ── 7. account warnings ──────────────────────────────────────────────────────────
def test_a_paused_account_skips_its_scheduled_posts():
    account_guard.pause("facebook", "平台顯示帳號警告", "您的帳號已被暫時鎖定")
    routine, run_at = _book_post()
    calls, handler = _recorder()
    out = proactive.tick(handler, now=run_at + timedelta(minutes=2))
    assert calls == [] and out["outcomes"][routine["id"]] == "skipped_paused"


def test_two_failed_posts_in_a_row_pause_the_account():
    for minutes in (1, 3):
        routine, run_at = _book_post(text=f"第 {minutes} 篇", minutes=minutes)
        proactive.tick(_recorder(status="failed")[1], now=run_at + timedelta(minutes=1))
    assert account_guard.paused("facebook")


def test_a_warning_on_the_page_pauses_and_acting_is_refused():
    result = {"success": True, "url": "https://www.facebook.com/", "text": "您的帳號已被暫時鎖定，請確認你的身分"}
    assert account_guard.after(result, address=lambda: "", scheduled=False)
    assert account_guard.paused("facebook")
    address = lambda: "https://www.facebook.com/home"    # noqa: E731
    refused = account_guard.before("act_by_ref", address=address)
    assert refused and refused["error_type"] == account_guard.REFUSED
    assert account_guard.before("navigate", address=address) is None          # looking still works
    assert account_guard.before("act_by_ref", address=lambda: "https://www.threads.com/") is None


def test_settings_menu_words_are_not_a_warning():
    for menu in ("安全性檢查", "限制名單", "帳號中心 帳號設定", "隱私設定檢查", "Security Checkup"):
        assert not account_guard.warning_in(menu), menu
    for warning in ("我們偵測到異常活動", "Your account has been suspended", "We suspect automated behavior",
                    "你的帳號目前已被限制", "動作已被封鎖"):
        assert account_guard.warning_in(warning), warning


def test_a_sign_in_wall_pauses_only_a_scheduled_run():
    wall = {"success": True, "url": "https://www.threads.com/login", "obstruction": {"reason": "login_required"}}
    assert not account_guard.after(wall, address=lambda: "", scheduled=False)
    assert not account_guard.paused("threads")
    assert account_guard.after(wall, address=lambda: "", scheduled=True)
    assert account_guard.paused("threads")


def test_only_the_owner_resumes_and_resuming_asks():
    account_guard.pause("facebook", "測試")
    v = safety.evaluate("social_schedule_posts", {"action": "resume", "platform": "facebook"})
    assert v["requires_confirmation"] and "恢復 Facebook" in v["summary"]
    assert not safety.evaluate("social_schedule_posts", {"action": "paused"})["requires_confirmation"]
    assert account_guard.resume("facebook") and not account_guard.paused("facebook")


# ── 6. no unasked AI media ───────────────────────────────────────────────────────
def test_a_scheduled_run_never_draws_or_films(monkeypatch):
    from app.agent.providers import image_gen, video_gen

    def boom(*a, **k):
        raise AssertionError("a paid model was called")

    monkeypatch.setattr(image_gen, "_generate_gemini", boom)
    monkeypatch.setattr(image_gen, "_generate_openai", boom)
    monkeypatch.setattr(video_gen, "_api_key", lambda: "not-a-real-key")
    token = proactive._EXECUTING_ROUTINE.set(True)
    try:
        assert image_gen.generate("a cat")["error"] == spend_guard.REFUSED
        assert video_gen.generate_mp4("a cat")[1] == spend_guard.REFUSED
    finally:
        proactive._EXECUTING_ROUTINE.reset(token)
    assert spend_guard.generation_allowed()          # the owner's own turn still may


def test_an_instagram_post_without_a_picture_is_not_booked():
    when = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d 09:00")
    out = schedule.book([{"platform": "instagram", "when": when, "text": "新品上架"}])
    assert not out["booked"] and "配圖" in out["refused"][0]["why"]
    assert "做一張圖" not in schedule.instruction_for({"platform": "instagram", "text": "x"})


# ── 2. provenance ────────────────────────────────────────────────────────────────
PAGE = ("物件名稱 | 總價 | 地址 | 坪數\n楊梅幸福小鎮三房 | 12,880,000 | 桃園市楊梅區中正路 128 號 5 樓 | 38.6\n"
        "中壢青埔景觀宅 | 18,600,000 | 桃園市中壢區青商路 66 號 12 樓 | 42.3\n")


def _ctx_with(page: str, tool="browser_read_page"):
    ctx: dict = {}
    provenance.note(ctx, tool, results.ok("讀到頁面", {"text": page}, executed=True, verified=True))
    return ctx


def test_values_that_were_read_pass_in_any_honest_form():
    ctx = _ctx_with(PAGE)
    rows = [["楊梅幸福小鎮三房", 1288, "桃園市楊梅區中正路128號5樓", 38.6],
            ["中壢青埔景觀宅", "1,860 萬", "桃園市中壢區青商路 66 號 12 樓", "42.3坪"],
            ["平鎮學區電梯兩房", "待補", "待補", "待補"][:1] + ["待補"] * 3]
    report = provenance.unsourced(ctx, "create_spreadsheet", {"headers": ["名稱"], "rows": rows[:2]})
    assert report == {"values": [], "local_only": []}


def test_invented_names_are_caught():
    ctx = _ctx_with(PAGE)
    rows = [["中正路景觀戶", 12880000, "桃園市楊梅區中正路 128 號 5 樓", 38.6],
            ["青埔質感兩房", 18600000, "桃園市中壢區青商路 66 號 12 樓", 42.3]]
    report = provenance.unsourced(ctx, "create_spreadsheet", {"rows": rows})
    assert report["values"] == ["中正路景觀戶", "青埔質感兩房"]


def test_an_old_file_is_not_the_website():
    ctx = _ctx_with(PAGE, tool="file_read_document")
    rows = [["楊梅幸福小鎮三房", 12880000, "桃園市楊梅區中正路 128 號 5 樓", 38.6]]
    report = provenance.unsourced(ctx, "create_spreadsheet", {"rows": rows},
                                  owner_text="打開瀏覽器，到授權的測試網站 http://127.0.0.1/login 抓物件資料做成 Excel")
    assert report["local_only"] and not report["values"]
    # A file the owner named is a fine source.
    report = provenance.unsourced(ctx, "create_spreadsheet", {"rows": rows},
                                  owner_text="把 物件.xlsx 的資料整理成新的 Excel")
    assert report == {"values": [], "local_only": []}


def _fake_tools(monkeypatch, saved):
    def run_tool(name, args, **kw):
        if name == "browser_read_page":
            return results.ok("讀到頁面", {"text": PAGE}, executed=True, verified=True)
        saved.append(args)
        return results.ok("存好了：物件清單.xlsx", {"name": "物件清單.xlsx"}, executed=True, verified=True,
                          verification_evidence=["rows_read_back:2"])
    monkeypatch.setattr(executor, "run_tool", run_tool)


def test_a_table_of_invented_values_goes_back_once_then_is_said(monkeypatch):
    saved: list = []
    _fake_tools(monkeypatch, saved)
    invented = {"rows": [["中正路景觀戶", 12880000]]}
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "r1")]),
        ProviderResponse(tool_calls=[ToolCall("create_spreadsheet", invented, "c1")]),
        ProviderResponse(tool_calls=[ToolCall("create_spreadsheet", invented, "c2")]),
        ProviderResponse(text="Excel 做好了，6 筆都在。"),
    ])
    res = loop.run_tool_loop(provider, "把網站上的物件整理成 Excel", conversation_id="prov-1")
    assert len(saved) == 1                                   # the first one was sent back unsaved
    assert res["status"] == progress.PARTIAL
    assert "找不到來源" in res["friendly_message"] and "中正路景觀戶" in res["friendly_message"]
    assert "_provenance_sources" not in (res.get("context_update") or {})


def test_a_table_of_read_values_is_saved_at_once_and_done(monkeypatch):
    saved: list = []
    _fake_tools(monkeypatch, saved)
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "r1")]),
        ProviderResponse(tool_calls=[ToolCall("create_spreadsheet",
                                              {"rows": [["楊梅幸福小鎮三房", 12880000, 38.6]]}, "c1")]),
        ProviderResponse(text="Excel 做好了。"),
    ])
    res = loop.run_tool_loop(provider, "把網站上的物件整理成 Excel", conversation_id="prov-2")
    assert len(saved) == 1 and res["status"] == progress.DONE


def test_the_models_own_columns_are_not_checked():
    # The listing table the scenario test made (2026-11-15): notes, what is missing and the
    # ad are the model's own words; the listing columns are still checked.
    ctx = _ctx_with(PAGE)
    args = {"headers": ["物件名稱", "總價(萬元)", "地址", "權狀坪數", "格局/備註", "缺失資料", "廣告文案"],
            "rows": [["中壢青埔景觀宅", 1860, "桃園市中壢區青商路66號12樓", 42.3, "景觀戶（合併業務A與LINE資料，去重）",
                      "無（資料齊全，可補格局如幾房幾廳）", "坐落青埔核心精華圈，高樓景觀視野遼闊！"],
                     ["楊梅幸福小鎮三房", 1288, "桃園市楊梅區中正路128號5樓", 38.6, "三房", "缺少「權狀坪數」", "溫馨三房"]]}
    assert provenance.unsourced(ctx, "create_spreadsheet", args) == {"values": [], "local_only": []}
    args["rows"][0][0] = "青埔質感兩房"
    assert provenance.unsourced(ctx, "create_spreadsheet", args)["values"] == ["青埔質感兩房"]
    # Headers written as the first row are labels too.
    assert provenance.unsourced(ctx, "create_spreadsheet",
                                {"rows": [["名稱", "總價"], ["楊梅幸福小鎮三房", 12880000]]})["values"] == []


@pytest.mark.parametrize("cell", ["待補", "", None, 3, "是", "缺少「坪數」", "無（屋主未提供）", "缺漏", "屋主未定"])
def test_placeholders_and_small_counts_are_not_checked(cell):
    ctx = _ctx_with(PAGE)
    assert provenance.unsourced(ctx, "create_spreadsheet", {"rows": [[cell]]})["values"] == []
