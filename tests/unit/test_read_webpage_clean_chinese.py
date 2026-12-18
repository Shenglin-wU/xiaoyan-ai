from app.agent import router
from app.agent.skills import read_webpage as rw
from app.tools.results import ToolResult


def test_clean_chinese_url_summary_phrases_are_eligible():
    cases = [
        "摘要 https://example.com/article",
        "幫我看一下這個網址 https://example.com/article",
        "這個網址在講什麼 https://example.com/article",
        "幫我整理這頁內容 https://example.com/article",
        "這篇新聞重點 https://example.com/news",
    ]

    for msg in cases:
        assert rw._eligible(msg, {}) is True
        assert router._task_skill_eligible("read_webpage", msg, None, None)


def test_clean_chinese_operate_phrases_do_not_use_read_webpage():
    cases = [
        "幫我登入 https://example.com/login",
        "幫我下載 https://example.com/file.pdf",
        "幫我填寫這個網頁 https://example.com/form",
        "幫我送出這個表單 https://example.com/form",
        "幫我回覆這篇文章 https://example.com/post",
    ]

    for msg in cases:
        assert rw._eligible(msg, {}) is False


def test_clean_chinese_youtube_url_stays_out_of_read_webpage():
    assert rw._eligible("摘要這個影片 https://youtube.com/watch?v=abc", {}) is False


def test_clean_chinese_current_page_phrases_are_eligible():
    cases = [
        "這頁在講什麼",
        "幫我看目前網頁",
        "摘要目前網頁",
        "整理這個頁面",
    ]

    for msg in cases:
        assert rw._eligible(msg, {}) is True
        assert router._task_skill_eligible("read_webpage", msg, None, None)


def test_current_page_summary_uses_browser_get_url_then_web_read(monkeypatch):
    from app.browser import web_read

    calls = []
    monkeypatch.setattr(rw.registry, "dispatch",
                        lambda name, args: calls.append((name, args)) or
                        ToolResult(success=True,
                                   data={"url": "https://example.com/current",
                                         "title": "目前頁面"},
                                   verified=True))
    monkeypatch.setattr(web_read, "read",
                        lambda u, **k: {"ok": True, "url": u, "final_url": u,
                                        "title": "目前頁面標題",
                                        "text": "這是目前頁面的內容。" * 30,
                                        "truncated": False})
    monkeypatch.setattr(rw, "_summarize", lambda title, text: "這頁主要在說目前頁面的重點。")

    env = rw.run("這頁在講什麼", "c-current")

    assert calls == [("browser_get_url", {})]
    assert env["meta"]["reason"] == "read_webpage"
    assert env["meta"]["current_page"] is True
    assert env["metrics"]["tool_calls"] == 2
    assert "目前瀏覽器這個公開網址" in env["friendly_message"]
    assert "目前頁面的重點" in env["friendly_message"]


def test_current_page_summary_fails_honestly_without_browser_url(monkeypatch):
    monkeypatch.setattr(rw.registry, "dispatch",
                        lambda name, args: ToolResult(success=False,
                                                      error_type="no_browser",
                                                      error_message="no page"))

    env = rw.run("幫我看目前網頁", "c-current")

    assert env["meta"]["reason"] == "read_current_webpage_failed"
    assert env["meta"]["tool_loop"] is False
    assert "讀不到瀏覽器正在開的網址" in env["friendly_message"]


def test_current_youtube_page_is_not_read_as_article(monkeypatch):
    monkeypatch.setattr(rw.registry, "dispatch",
                        lambda name, args: ToolResult(success=True,
                                                      data={"url": "https://youtube.com/watch?v=abc"}))

    env = rw.run("這頁在講什麼", "c-current")

    assert env["meta"]["reason"] == "read_current_webpage_unsupported"
    assert env["meta"]["error_type"] == "youtube_page"
    assert "不把它當一般文章摘要" in env["friendly_message"]
