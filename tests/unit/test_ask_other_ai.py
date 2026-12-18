"""ask_other_ai: which AI a name means, what of the page is the answer, and the steps."""

from __future__ import annotations

from app.agent import site_catalog
from app.browser import ask_ai


def test_a_name_finds_its_chat():
    assert site_catalog.ai_chat("去問 ChatGPT")[0] == "chatgpt"
    assert site_catalog.ai_chat("gemini")[0] == "gemini"
    assert site_catalog.ai_chat("Claude")[0] == "claude"
    assert site_catalog.ai_chat("不知道的東西")[0] == ""


def test_only_the_answer_is_kept():
    page = "林 森\nPlus\n你說：\n台灣最高的山是哪座？一句話回答\nChatGPT 說：\n台灣最高的山是\n玉山主峰\n，海拔\n3,952\n公尺\nChatGPT 可能會出錯。請查證重要資訊。\n問問 ChatGPT"
    chrome = {"林 森", "Plus", "ChatGPT 可能會出錯。請查證重要資訊。", "問問 ChatGPT"}
    got = ask_ai.extract_answer(page, "台灣最高的山是哪座？一句話回答", chrome)
    assert got == "台灣最高的山是玉山主峰，海拔3,952公尺"


def test_list_items_stay_apart():
    got = ask_ai.extract_answer("問題是什麼\n1. 第一點\n2. 第二點", "問題是什麼", set())
    assert got == "1. 第一點\n2. 第二點"


class _FakeBrowser:
    def __init__(self, answer_after: int = 2, type_ok: bool = True):
        self.calls, self.reads, self.sent = [], 0, False
        self.answer_after, self.type_ok = answer_after, type_ok

    def __call__(self, action, payload=None, timeout=30):
        self.calls.append((action, payload))
        if action == "open_url_new_tab":
            return {"success": True}
        if action == "type":
            if self.type_ok:
                self.value = payload["text"]
            return {"success": self.type_ok}
        if action == "focused_field":
            return {"success": True, "editable": self.type_ok, "value": getattr(self, "value", "")}
        if action == "press_key":
            self.sent, self.value = True, ""
            return {"success": True}
        if action == "snapshot":
            return {"groups": {"forms": []}, "revision": 1}
        if action == "read_page":
            if not self.sent:
                return {"text": "測試AI\n請登入" if not self.type_ok else "測試AI\n問問測試AI"}
            self.reads += 1
            body = "測試AI\n你好嗎"
            if self.reads >= self.answer_after:
                body += "\n我很好，謝謝你的關心。"
            return {"text": body + "\n問問測試AI"}
        return {"success": False}


def _ask(fake, **kw):
    t = [0.0]

    def sleep(s):
        t[0] += s

    return ask_ai.ask("chatgpt", "你好嗎", execute=fake, sleep=sleep, clock=lambda: t[0],
                      cancelled=lambda: False, **kw)


def test_it_types_sends_waits_and_reads_back():
    fake = _FakeBrowser()
    r = _ask(fake)
    assert r["success"] and r["complete"] and r["answer"] == "我很好，謝謝你的關心。"
    acts = [a for a, _ in fake.calls]
    # Typed into the box like a person, never put in the address (the owner's ChatGPT
    # asked for a verification code after four such chats, 2026-11-07).
    assert acts[0] == "open_url_new_tab" and "q=" not in fake.calls[0][1]["url"]
    assert "press_key" in acts


def test_a_sign_in_wall_is_said():
    fake = _FakeBrowser(type_ok=False)
    r = ask_ai.ask("gemini", "你好嗎", execute=fake, sleep=lambda s: None, clock=lambda: 0.0,
                   cancelled=lambda: False)
    assert not r["success"] and r["error_type"] == "login_required"


def test_an_unknown_ai_lists_the_known_ones():
    r = ask_ai.ask("不存在AI", "你好", execute=_FakeBrowser(), sleep=lambda s: None,
                   clock=lambda: 0.0, cancelled=lambda: False)
    assert r["error_type"] == "unknown_ai" and "ChatGPT" in r["error_message"]


def test_the_pages_labels_around_an_answer_are_dropped():
    page = "日本最高的山是哪座？\nGemini 說了 富士山，海拔 3,776 公尺。\n問問 Gemini"
    assert ask_ai.extract_answer(page, "日本最高的山是哪座？", set(), "Gemini") == "富士山，海拔 3,776 公尺。"


def test_one_call_that_asks_and_reads_back_finishes_the_whole_plan():
    from app.agent import task_graph

    graph = {"subtasks": [{"step_id": s, "action": s, "status": "pending", "tool_signatures": []}
                          for s in ("open_service", "ask_question", "read_answer")],
             "current_step": "open_service", "completed_steps": [], "artifacts": [], "status": "in_progress"}
    out = task_graph.note_tool_result(graph, signature="x", success=True, verified=True,
                                      executed=True, tool="ask_other_ai")
    assert out["status"] == "completed" and len(out["completed_steps"]) == 3


def test_looking_at_the_page_is_not_a_failed_step():
    from app.agent import task_graph

    graph = {"subtasks": [{"step_id": "s1", "action": "ask_question", "status": "pending", "tool_signatures": []}],
             "current_step": "s1", "completed_steps": [], "artifacts": [], "status": "in_progress"}
    out = task_graph.note_tool_result(graph, signature="y", success=True, verified=True,
                                      executed=True, tool="browser_snapshot")
    assert out["status"] == "in_progress" and out["subtasks"][0]["status"] == "pending"


def test_a_verification_page_stops_and_is_never_the_answer():
    page = "驗證你的身分\n我們已將代碼傳送至以6236結尾的號碼\n沒有取得代碼？\n0:18 後重新傳送"
    assert ask_ai.checks_a_person(page)
    assert not ask_ai.checks_a_person("台灣最高的山是玉山，海拔 3,952 公尺。")
    out = ask_ai._person_check({"ai": "ChatGPT"}, "ChatGPT")
    assert out["error_type"] == "verification_required" and "不會替你輸入驗證碼" in out["error_message"]


def test_questions_to_one_ai_are_spaced_and_capped():
    ask_ai._ASKED.clear()
    t = {"now": 10000.0}
    assert ask_ai._too_soon("ChatGPT", clock=lambda: t["now"]) == ""
    assert "剛剛才問過" in ask_ai._too_soon("ChatGPT", clock=lambda: t["now"] + 10)
    assert ask_ai._too_soon("Gemini", clock=lambda: t["now"] + 10) == ""      # another AI is its own count
    for i in range(1, ask_ai.HOURLY_LIMIT):
        assert ask_ai._too_soon("ChatGPT", clock=lambda: t["now"] + 100 * i) == ""
    assert "這一個小時已經問" in ask_ai._too_soon("ChatGPT", clock=lambda: t["now"] + 100 * ask_ai.HOURLY_LIMIT)
    ask_ai._ASKED.clear()


def test_a_first_use_agreement_is_the_owners_to_accept():
    said = "DuckDuckGo 保護隱私並進行匿名處理. 無 AI 訓練我們不會追蹤您。點擊「繼續」，即表示你同意我們的隱私權政策"
    assert ask_ai.asks_to_agree(said)
    assert not ask_ai.asks_to_agree("台灣最高的山是玉山，海拔 3,952 公尺。")
