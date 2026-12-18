"""Jobs to the web chats in the owner's Chrome (owner, 2026-11-09: 「直接轉換成網頁」):
code is written by the Claude web page, pictures are drawn by the ChatGPT web page,
everything else stays on the owner's brain. A web chat that cannot do the job now
(signed out, asks to verify the owner) rests and the owner's brain does it, said once.
No browser is touched here: the ask, the page and the clipboard are stand-ins."""

from __future__ import annotations

import pytest

from app.agent import task_brains
from app.browser import ask_ai

pytestmark = pytest.mark.task_brains_live

_CODE = "```python\nfor i in range(3):\n    print(i)\n```"


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(task_brains, "_map", lambda: dict(task_brains.DEFAULTS))
    monkeypatch.setattr(task_brains, "_browser_ready", lambda: True)
    monkeypatch.setattr(task_brains, "_has_key", lambda p: False)
    task_brains._RESTING.clear()
    task_brains._LAST_CODE.clear()
    ask_ai._ASKED.clear()
    yield
    task_brains._RESTING.clear()
    task_brains._LAST_CODE.clear()


def test_the_defaults_are_the_web_chats(web):
    assert task_brains.web_ai_for("code") == "claude"
    assert task_brains.web_ai_for("image") == "chatgpt"
    assert task_brains.web_ai_for_turn("幫我寫一個 Python 程式，把檔案依日期改名") == "claude"
    assert task_brains.web_ai_for_turn("幫我查一下今天的新聞") == ""
    assert task_brains.provider_for_turn("幫我寫一個 Python 程式") == ""      # no API swap
    assert task_brains.image_provider() == ""


def test_no_browser_means_no_web_routing(web, monkeypatch):
    monkeypatch.setattr(task_brains, "_browser_ready", lambda: False)
    assert task_brains.web_ai_for("code") == "" and task_brains.web_ai_for("image") == ""


def test_the_api_choice_is_still_there(web, monkeypatch):
    monkeypatch.setattr(task_brains, "_map", lambda: {"code": "claude", "image": "openai"})
    monkeypatch.setattr(task_brains, "_has_key", lambda p: True)
    assert task_brains.web_ai_for("code") == ""
    assert task_brains.provider_for_turn("幫我寫一個 Python 程式") == "claude"


class _Brain:
    def __init__(self, name="gemini"):
        self.name, self.model = name, name + "-m"

    def build_initial_messages(self, *a, **k):
        return []


def _router(monkeypatch, ask_result, loop_reply="這是 Gemini 寫的程式。"):
    from app.agent import router

    monkeypatch.setattr(router, "select_provider", lambda: (_Brain(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    asked, ran = [], []

    def _ask(ai, question, **kw):
        asked.append((ai, question, kw))
        return ask_result(ai, question) if callable(ask_result) else ask_result

    monkeypatch.setattr(ask_ai, "ask", _ask)

    def _loop(provider, message, **k):
        ran.append((provider.name, k.get("context_note") or ""))
        return {"status": "已完成", "friendly_message": loop_reply, "steps": [], "meta": {}, "context_update": {}}

    monkeypatch.setattr(router.loop, "run_tool_loop", _loop)
    return router, asked, ran


def test_a_code_request_is_written_by_the_claude_web_page(web, monkeypatch):
    router, asked, ran = _router(monkeypatch, {"success": True, "complete": True, "copied": True,
                                               "answer": "好的：\n\n" + _CODE})
    res = router.handle_chat("幫我寫一個 Python 程式印出 0 到 2", "tbw-1")
    assert asked and asked[0][0] == "claude" and not ran                  # no model round
    assert "Claude 網頁版" in res["friendly_message"]
    assert "    print(i)" in res["friendly_message"]                      # indentation kept
    # The question tells Claude to keep the code in the answer, not a side panel.
    assert "Artifact" in asked[0][1] and asked[0][2].get("copy") is ask_ai.copy_by_page_button
    assert res["meta"]["reason"] == "task_brain_web"
    # Heard: what it is and that the program is on screen - never the program itself.
    said = str(res.get("speakable_text") or "") + str((res.get("voice") or {}).get("speakable_text") or "")
    assert "print" not in said and "range" not in said and "畫面" in said, said


def test_a_signed_out_claude_hands_the_turn_to_the_owner_s_brain_said_once(web, monkeypatch):
    router, asked, ran = _router(monkeypatch, {"success": False, "sent": False,
                                               "error_type": "login_required", "error_message": "要先登入"})
    res = router.handle_chat("幫我寫一個 Python 程式印出 0 到 2", "tbw-2")
    assert ran and ran[0][0] == "gemini"
    msg = res["friendly_message"]
    assert msg.startswith("（Claude 網頁版還沒登入") and "改由 Gemini 來寫" in msg and "這是 Gemini 寫的程式。" in msg
    assert task_brains.web_ai_for("code") == ""                            # rests a while


def test_a_verification_page_rests_the_web_chat_for_hours(web):
    import time

    task_brains.rest_web("chatgpt", "verification_required")
    assert task_brains._RESTING["chatgpt_web"] - time.time() > 5 * 3600
    assert task_brains.web_ai_for("image") == ""


def test_too_soon_is_not_a_rest(web):
    assert "問太多次" in task_brains.rest_web("claude", "ai_pace_limit")
    assert task_brains.web_ai_for("code") == "claude"


def test_code_to_run_or_save_gives_the_loop_claude_s_code(web, monkeypatch):
    router, asked, ran = _router(monkeypatch, {"success": True, "complete": True, "answer": _CODE},
                                 loop_reply="存好了。")
    router.handle_chat("寫一個 Python 程式印出 0 到 2，存到桌面", "tbw-3")
    assert asked and ran
    assert "Claude 網頁版" in ran[0][1] and "    print(i)" in ran[0][1]     # the code, as written


def test_a_follow_up_goes_back_with_the_code_it_wrote(web, monkeypatch):
    router, asked, ran = _router(monkeypatch, {"success": True, "complete": True, "answer": _CODE})
    router.handle_chat("幫我寫一個 Python 程式印出 0 到 2", "tbw-4")
    ask_ai._ASKED.clear()
    router.handle_chat("改成印出 0 到 9", "tbw-4")
    assert len(asked) == 2 and not ran
    assert "先前" in asked[1][1] and "print(i)" in asked[1][1] and "改成印出 0 到 9" in asked[1][1]
    # Another conversation's code is not this one's.
    assert task_brains.web_ai_for_turn("改成印出 0 到 9", "someone-else") == ""


def test_a_short_wait_is_waited_out_a_long_one_is_not(web, monkeypatch):
    slept = []
    monkeypatch.setattr(ask_ai, "seconds_until_free", lambda name: 30.0)
    got = task_brains.ask_web_for_code("claude", "寫程式", "c", sleep=slept.append,
                                       ask=lambda *a, **k: {"success": True, "answer": "x = 1"})
    assert got["answer"] == "x = 1" and slept
    slept.clear()
    monkeypatch.setattr(ask_ai, "seconds_until_free", lambda name: 1800.0)
    got = task_brains.ask_web_for_code("claude", "寫程式", "c", sleep=slept.append,
                                       ask=lambda *a, **k: {"success": False, "error_type": "ai_pace_limit"})
    assert not slept and got["error_type"] == "ai_pace_limit"


def test_seconds_until_free_follows_the_pacing():
    ask_ai._ASKED.clear()
    assert ask_ai.seconds_until_free("Claude", clock=lambda: 1000.0) == 0.0
    ask_ai._ASKED["claude"] = [1000.0]
    assert 0 < ask_ai.seconds_until_free("Claude", clock=lambda: 1030.0) <= ask_ai.MIN_GAP_S
    ask_ai._ASKED["claude"] = [1000.0 + i for i in range(ask_ai.HOURLY_LIMIT)]
    assert ask_ai.seconds_until_free("Claude", clock=lambda: 1200.0) > 1000
    ask_ai._ASKED.clear()


# --- the page's own copy button ------------------------------------------------------

def test_the_copy_is_the_answer_read_off_the_page():
    read = "好的，這樣寫：\npython\n複製程式碼\nfor i in range(3):\nprint(i)\n每次印出一個數字。"
    copied = "好的，這樣寫：\n\n```python\nfor i in range(3):\n    print(i)\n```\n\n每次印出一個數字。"
    assert ask_ai.same_answer(copied, read)
    assert not ask_ai.same_answer("今天天氣很好，適合出門走走。", read)
    assert not ask_ai.same_answer("", read)


def test_the_newest_answer_s_copy_button_is_pressed_and_the_clipboard_put_back(monkeypatch):
    from app.browser import runtime_router, web_create
    from app.system import clipboard

    buttons = [{"name": "複製", "role": "button", "bounds": [0, 0, 1, 1]},          # an older answer
               {"name": "複製程式碼", "role": "button", "bounds": [0, 2, 1, 3]},     # one code block
               {"name": "良好回應", "role": "button", "bounds": [0, 4, 1, 5]},
               {"name": "複製", "role": "button", "bounds": [0, 6, 1, 7]}]           # this answer
    monkeypatch.setattr(web_create, "_live", lambda ct, role, **k: buttons)
    monkeypatch.setattr(runtime_router, "execute", lambda *a, **k: {"success": True})
    board = {"text": "主人原本複製的東西"}
    restored = []
    monkeypatch.setattr(clipboard, "snapshot", lambda: [("saved", board["text"])])
    monkeypatch.setattr(clipboard, "restore", lambda saved: restored.append(saved) or True)
    monkeypatch.setattr(clipboard, "clear", lambda: board.update(text=""))
    monkeypatch.setattr(clipboard, "read_text", lambda: type("R", (), {"text": board["text"]})())
    pressed = []

    def _press(execute, item, revision):
        pressed.append(item["bounds"])
        board["text"] = "好的：\r\n```python\r\nfor i in range(3):\r\n    print(i)\r\n```"
        return True

    monkeypatch.setattr(web_create, "_press", _press)
    monkeypatch.setattr("time.sleep", lambda s: None)
    got = ask_ai.copy_by_page_button("好的：\nfor i in range(3):\nprint(i)", wait_s=0)
    assert pressed == [[0, 6, 1, 7]]
    assert got.startswith("好的：\n```python") and "    print(i)" in got and "\r" not in got
    assert restored == [[("saved", "主人原本複製的東西")]]


def test_no_copy_button_keeps_the_read_answer(monkeypatch):
    from app.browser import web_create

    monkeypatch.setattr(web_create, "_live", lambda ct, role, **k: [{"name": "重新產生", "role": "button",
                                                                     "bounds": [0, 0, 1, 1]}])
    assert ask_ai.copy_by_page_button("x = 1", wait_s=0) == ""


def test_a_copy_of_the_owner_s_bubble_is_not_taken_and_the_answer_s_button_is_waited_for(monkeypatch):
    """ChatGPT keeps 「複製訊息」 on the owner's bubble; the answer's 「複製」 comes when it is done."""
    from app.browser import runtime_router, web_create
    from app.system import clipboard

    finished = []
    bubble = [{"name": "複製訊息", "role": "button", "bounds": [0, 0, 1, 1]}]
    done = bubble + [{"name": "複製", "role": "button", "bounds": [0, 4, 1, 5]}]
    monkeypatch.setattr(web_create, "_live", lambda ct, role, **k: done if finished else bubble)
    monkeypatch.setattr(runtime_router, "execute", lambda *a, **k: {"success": True})
    board = {"text": ""}
    monkeypatch.setattr(clipboard, "snapshot", lambda: [])
    monkeypatch.setattr(clipboard, "restore", lambda saved: True)
    monkeypatch.setattr(clipboard, "clear", lambda: board.update(text=""))
    monkeypatch.setattr(clipboard, "read_text", lambda: type("R", (), {"text": board["text"]})())

    def _press(execute, item, revision):
        if item["name"] == "複製訊息":
            board["text"] = "寫一個印出 0 到 2 的程式"
            finished.append(True)                       # meanwhile the answer finishes
        else:
            board["text"] = "好的：\n```python\nfor i in range(3):\n    print(i)\n```"
        return True

    monkeypatch.setattr(web_create, "_press", _press)
    monkeypatch.setattr("time.sleep", lambda s: None)
    got = ask_ai.copy_by_page_button("好的：\nfor i in range(3):\nprint(i)", wait_s=5)
    assert got.startswith("好的：") and "    print(i)" in got


class _QuietChat:
    """A chat page whose answer stops growing at once."""

    def __init__(self):
        self.value, self.sent, self.reads = "", False, 0

    def __call__(self, action, payload=None, timeout=30):
        if action == "open_url_new_tab":
            return {"success": True}
        if action == "type":
            self.value = payload["text"]
            return {"success": True}
        if action == "focused_field":
            return {"success": True, "editable": True, "value": self.value}
        if action == "press_key":
            self.sent, self.value = True, ""
            return {"success": True}
        if action == "read_page":
            if self.sent:
                self.reads += 1
                return {"text": "測試AI\n你好嗎\n我很好，謝謝你的關心。\n問問測試AI"}
            return {"text": "測試AI\n問問測試AI"}
        return {"success": False}


def test_a_page_that_still_offers_to_stop_is_still_writing():
    ask_ai._ASKED.clear()
    plain, writing_page = _QuietChat(), _QuietChat()
    t, sleep, clock = _clock()
    ask_ai.ask("chatgpt", "你好嗎", execute=plain, sleep=sleep, clock=clock, cancelled=lambda: False)
    ask_ai._ASKED.clear()
    writing = iter([True, True, True] + [False] * 50)
    t, sleep, clock = _clock()
    r = ask_ai.ask("chatgpt", "你好嗎", execute=writing_page, sleep=sleep, clock=clock, cancelled=lambda: False,
                   still_writing=lambda: next(writing))
    assert r["success"] and r["complete"] and writing_page.reads > plain.reads
    assert ask_ai._STOP_RE.match("Stop response") and ask_ai._STOP_RE.match("停止串流")
    assert not ask_ai._STOP_RE.match("Copy") and not ask_ai._STOP_RE.match("Stop sharing your screen now")
    ask_ai._ASKED.clear()


# --- a picture from the ChatGPT web page ---------------------------------------------

class _ChatPage:
    """A chat page that draws: the answer is a line, then the picture is busy, then done."""

    def __init__(self):
        self.value, self.sent, self.reads = "", False, 0

    def __call__(self, action, payload=None, timeout=30):
        if action == "open_url_new_tab":
            return {"success": True}
        if action == "type":
            self.value = payload["text"]
            return {"success": True}
        if action == "focused_field":
            return {"success": True, "editable": True, "value": self.value}
        if action == "press_key":
            self.sent, self.value = True, ""
            return {"success": True}
        if action == "get_current_url":
            return {"title": "ChatGPT"}
        if action == "read_page":
            if not self.sent:
                return {"text": "ChatGPT\n詢問任何問題"}
            self.reads += 1
            busy = "\n正在建立圖片" if self.reads < 8 else "\n圖片已建立"
            return {"text": "ChatGPT\n請直接畫一張圖\n好的，我來畫。" + busy + "\n詢問任何問題"}
        return {"success": False}


def _clock():
    t = [0.0]
    return t, (lambda s: t.__setitem__(0, t[0] + s)), (lambda: t[0])


def test_chatgpt_web_draws_and_the_picture_comes_home(monkeypatch):
    from app.browser import web_create

    ask_ai._ASKED.clear()
    t, sleep, clock = _clock()
    pressed = []
    monkeypatch.setattr(web_create, "_press", lambda execute, item, rev: pressed.append(item["name"]) or True)
    looked = []

    def button(may_hover=True):
        looked.append(t[0])
        return {"name": "下載", "role": "button", "bounds": [1, 1, 2, 2], "how": "download"}

    r = web_create.create("image", "請直接畫一張圖：一隻貓", ai="chatgpt", execute=_ChatPage(),
                          sleep=sleep, clock=clock, picture_button=button,
                          wait_for_file=lambda timeout: {"ok": True, "downloaded_to": "C:/x/ChatGPT Image.png",
                                                         "name": "ChatGPT Image.png"})
    assert r["success"] and r["ai"] == "ChatGPT" and r["file"].endswith(".png")
    assert pressed == ["下載"] and looked                 # looked only once the page stopped drawing
    ask_ai._ASKED.clear()


def test_a_picture_with_only_a_copy_button_is_taken_by_copying(monkeypatch):
    """ChatGPT shows 「複製圖像」 beside a drawn picture and no download button."""
    from app.browser import web_create

    ask_ai._ASKED.clear()
    t, sleep, clock = _clock()
    copied = []
    r = web_create.create("image", "請直接畫一張圖：一隻貓", ai="chatgpt", execute=_ChatPage(),
                          sleep=sleep, clock=clock,
                          picture_button=lambda may_hover=True: {"name": "複製圖像", "role": "button",
                                                                 "bounds": [1, 1, 2, 2], "how": "copy"},
                          copy_picture=lambda b: copied.append(b["name"]) or b"\x89PNGdata",
                          wait_for_file=lambda timeout: pytest.fail("waited for a file"))
    assert r["success"] and r["png"] == b"\x89PNGdata" and copied == ["複製圖像"]
    ask_ai._ASKED.clear()


def test_the_newest_picture_s_buttons_are_found_inside_the_page_only(monkeypatch):
    from app.browser import web_create

    page = [{"name": "複製圖像", "role": "button", "bounds": [0, 0, 1, 1]},      # an older picture
            {"name": "編輯生成的圖像 1", "role": "button", "bounds": [0, 2, 1, 3]},
            {"name": "複製圖像", "role": "button", "bounds": [0, 4, 1, 5]}]      # the newest
    monkeypatch.setattr(web_create, "_live", lambda ct, role: page if ct == 50000 else [])
    monkeypatch.setattr("time.sleep", lambda s: None)
    got = web_create._picture_ready()
    assert got["how"] == "copy" and got["bounds"] == [0, 4, 1, 5]
    # Chrome's own 「下載」 (its downloads list) is not in the page and never a picture's.
    assert not web_create._DOWNLOAD["image"].search("下載此文件")


def test_a_verification_page_while_drawing_stops_at_once(monkeypatch):
    from app.browser import web_create

    ask_ai._ASKED.clear()
    page = _ChatPage()
    real = page.__call__

    def execute(action, payload=None, timeout=30):
        out = real(action, payload, timeout)
        if action == "read_page" and page.reads >= 3:
            return {"text": "驗證你的身分 我們已將代碼傳送至以6236結尾的號碼"}
        return out

    t, sleep, clock = _clock()
    r = web_create.create("image", "請畫一隻貓", ai="chatgpt", execute=execute, sleep=sleep, clock=clock,
                          picture_button=lambda **k: pytest.fail("looked for a button"),
                          wait_for_file=lambda timeout: pytest.fail("waited for a file"))
    assert not r["success"] and r["error_type"] == "verification_required"
    ask_ai._ASKED.clear()


def _png() -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 100, 50)).save(out, format="WEBP")
    return out.getvalue()


def test_a_picture_asked_for_is_drawn_on_the_web_then_recycled(web, monkeypatch, tmp_path):
    from app.agent.providers import image_gen
    from app.files import service

    got_file = tmp_path / "ChatGPT Image.webp"
    got_file.write_bytes(_png())
    recycled = []
    monkeypatch.setattr(service, "move_to_recycle_bin", lambda p: recycled.append(p))
    monkeypatch.setattr(image_gen, "_generate_gemini", lambda p, **k: pytest.fail("gemini asked"))
    from app.browser import web_create

    asks = []
    monkeypatch.setattr(web_create, "create", lambda kind, ask, **k: asks.append((kind, ask, k))
                        or {"success": True, "ai": "ChatGPT", "file": str(got_file)})
    got = image_gen.generate("a cat on the moon", aspect="16:9", web_ok=True)
    assert got["ok"] and got["drawn_by"] == "ChatGPT 網頁版" and got["png"][:4] == b"\x89PNG"
    assert asks[0][0] == "image" and asks[0][2]["ai"] == "chatgpt" and "橫式 16:9" in asks[0][1]
    assert recycled == [str(got_file)]


def test_pictures_for_a_film_and_photo_edits_never_go_to_the_web(web, monkeypatch):
    from app.agent.providers import image_gen
    from app.browser import web_create

    monkeypatch.setattr(web_create, "create", lambda *a, **k: pytest.fail("asked the web"))
    monkeypatch.setattr(image_gen, "_generate_gemini", lambda p, **k: {"ok": True, "png": b"g"})
    assert image_gen.generate("scene 1")["png"] == b"g"                          # a film's picture
    assert image_gen.generate("edit", references=[{"bytes": b"x", "mime": "image/png"}],
                              web_ok=True)["png"] == b"g"                        # the owner's photo


def test_chatgpt_web_that_cannot_draw_hands_it_to_gemini_said(web, monkeypatch):
    from app.agent.providers import image_gen
    from app.browser import web_create

    monkeypatch.setattr(web_create, "create", lambda *a, **k: {"success": False, "ai": "ChatGPT",
                                                               "error_type": "login_required"})
    monkeypatch.setattr(image_gen, "_generate_gemini", lambda p, **k: {"ok": True, "png": b"g"})
    got = image_gen.generate("a cat", web_ok=True)
    assert got["ok"] and got["drawn_by"] == "Gemini" and "ChatGPT 網頁版還沒登入" in got["gpt_note"]
    assert task_brains.web_ai_for("image") == ""


def test_code_is_not_read_aloud():
    from app.agent import voice_response_planner as vrp

    said = vrp.to_speakable("這是 Claude 網頁版寫的：\n\n" + _CODE + "\n\n每次印出一個數字。")
    assert "print" not in said and "range" not in said and "畫面" in said


# Claude's page as it read on the owner's machine (English labels, the bubble in two lines
# once the instructions were added, and the page read dropping repeated words of the code).
_CLAUDE_PAGE = ("Navigation\nPinned\n幫我寫一個 Python 程式，列出超過 100MB 的檔案\n"
                "（請把完整的程式碼直接寫在回答裡的程式碼區塊中，不要放在 Artifact、Canvas 或側邊面板；說明請用繁體中文，簡短就好。）\n"
                "Show message actions for You said: 幫我寫一個 Python 程式，列出超過\n"
                "import os\nsys\ndef find_large_files(root, min_size_mb=100):\nmin_bytes = min_size_mb * 1024\n"
                "results = []\nfor dirpath, _, filenames in walk(root):\nsize = os\npath\ngetsize\n"
                "用法：python find_large.py D:\資料夾，程式會略過沒有權限的檔案。\n2 minutes ago\nWrite a message…\nOpus 5.5")
_CLAUDE_COPY = ("```python\nimport os\nimport sys\n\ndef find_large_files(root, min_size_mb=100):\n"
                "    min_bytes = min_size_mb * 1024 * 1024\n    results = []\n"
                "    for dirpath, _, filenames in os.walk(root):\n        for name in filenames:\n"
                "            size = os.path.getsize(os.path.join(dirpath, name))\n```\n\n"
                "用法：`python find_large.py D:\資料夾`，程式會略過沒有權限的檔案。")


def test_claude_s_labels_and_the_question_are_not_the_answer_and_the_copy_is_taken():
    question = task_brains.code_question("幫我寫一個 Python 程式，列出超過 100MB 的檔案")
    answer = ask_ai.extract_answer(_CLAUDE_PAGE, question, {"Navigation", "Pinned", "Opus 5.5"}, "Claude")
    assert "幫我寫" not in answer and "You said" not in answer and "請把完整" not in answer
    assert "ago" not in answer and "Write a message" not in answer
    assert answer.startswith("import os") and "用法" in answer
    assert ask_ai.same_answer(_CLAUDE_COPY, answer)
    # The owner's own bubble copied by mistake is not the answer.
    assert not ask_ai.same_answer("幫我寫一個 Python 程式，列出超過 100MB 的檔案", answer)


def test_claude_s_copy_button_is_the_message_s_not_the_code_block_s(monkeypatch):
    assert ask_ai._COPY_NAME_RE.fullmatch("Copy") and not ask_ai._COPY_NAME_RE.fullmatch("Copy to clipboard")


def test_a_stop_is_heard_while_a_picture_is_being_drawn(monkeypatch):
    """The wait for a picture or a song (up to five minutes) never looked for a stop: the
    turn went on to press, download and report (review, 2026-11-11)."""
    from app.browser import web_create

    ask_ai._ASKED.clear()
    t, sleep, clock = _clock()
    page = _ChatPage()
    pressed = []
    monkeypatch.setattr(web_create, "_press", lambda execute, item, rev: pressed.append(item["name"]) or True)
    r = web_create.create("image", "請直接畫一張圖：一隻貓", ai="chatgpt", execute=page, sleep=sleep, clock=clock,
                          picture_button=lambda may_hover=True: {"name": "下載", "role": "button",
                                                                   "bounds": [1, 1, 2, 2], "how": "download"},
                          cancelled=lambda: page.reads >= 3)
    assert not r["success"] and r["error_type"] == "task_cancelled"
    assert not pressed and page.reads < 8                  # stopped before it was drawn, nothing pressed
    ask_ai._ASKED.clear()


def test_a_stopped_picture_is_not_drawn_by_someone_else(monkeypatch):
    from app.agent import task_brains
    from app.agent.providers import image_gen

    rested = []
    monkeypatch.setattr(task_brains, "web_ai_for", lambda job: "chatgpt_web")
    monkeypatch.setattr(task_brains, "rest_web", lambda key, error: rested.append(error) or "")
    monkeypatch.setattr(image_gen, "_generate_on_the_web",
                        lambda web, prompt, aspect: {"ok": False, "error": "task_cancelled"})
    out = image_gen.generate("一隻貓", web_ok=True)
    assert out == {"ok": False, "error": "task_cancelled"} and not rested


def test_words_a_verification_page_uses_do_not_stop_a_chat_that_merely_mentions_them():
    """A chat's title in the sidebar (「CAPTCHA 是什麼」) or an answer about an API (「rate
    limit」) read as 「the site wants to verify the owner」 and rested it for six hours."""
    chat = ("ChatGPT\n新交談\n搜尋交談\nCAPTCHA 是什麼\nAPI rate limit 的處理方式\n" + "較早的交談標題\n" * 120
            + "詢問任何問題")
    assert not ask_ai.checks_a_person(chat)
    assert ask_ai.checks_a_person("Just a moment...\nVerifying you are human. This may take a few seconds.")
    assert ask_ai.checks_a_person("Too many requests. Please try again later.")
    assert ask_ai.checks_a_person(chat + "\n驗證你的身分\n我們已將代碼傳送至以6236結尾的號碼")


def test_a_copy_of_the_owners_own_question_is_not_the_answer():
    """A follow-up carries the program written before, so the question looks like the new
    answer; until the answer's own button appears the last copy button is the question's."""
    old = "def total(n):\n    return sum(range(1, n + 1))\nprint(total(100))"
    question = f"先前的要求：寫一個加總程式\n\n你先前寫的回答：\n{old}\n\n現在的要求：改成印出 0 到 9"
    new = "def total(n):\n    return sum(range(1, n + 1))\nfor i in range(10):\n    print(i)"
    assert ask_ai.same_answer(question, new)                       # which is why it was taken
    assert ask_ai.is_the_question(question, question)
    assert not ask_ai.is_the_question(new, question)
    assert ask_ai._copied(lambda answer: question, new, question) == ""
    assert ask_ai._copied(lambda answer, question="": new, new, question) == new


def test_the_browsers_address_bar_is_not_the_chats_box():
    """With the keyboard still in the address bar the question was typed there, 「held」,
    and Enter 「sent」 it - to a web search."""
    typed = []

    def execute(action, payload=None, timeout=30):
        if action == "open_url_new_tab":
            return {"success": True, "title": "ChatGPT"}
        if action == "focused_field":
            return {"available": True, "editable": True, "name": "網址與搜尋列", "value": ""}
        if action == "read_page":
            return {"text": "ChatGPT\n詢問任何問題"}
        if action == "get_current_url":
            return {"title": "ChatGPT"}
        if action == "type":
            typed.append(payload)
            return {"success": True}
        if action == "snapshot":
            return {"groups": {"forms": []}, "revision": 1}
        return {"success": False}

    ask_ai._ASKED.clear()
    t, sleep, clock = _clock()
    r = ask_ai.ask("chatgpt", "台北到高雄多遠", execute=execute, sleep=sleep, clock=clock)
    assert not typed and not r.get("sent")                          # nothing typed into the address bar
    assert r["error_type"] in ("no_question_box", "login_required")
    ask_ai._ASKED.clear()
