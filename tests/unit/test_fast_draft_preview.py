from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

from app.agent import commit_flow as cf
from app.agent import progress, publish_intent, router
from app.agent.providers.base import ProviderResponse
from app.db import database
from app.tools import results


class _FastProvider:
    name = "openai"
    model = "fast-test"

    def __init__(self):
        self.calls = 0

    def build_initial_messages(self, system: str, user: str, history=None):
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        self.calls += 1
        assert tools == []
        return ProviderResponse(text=(
            "---\n"
            "\u9019\u662f\u70ba\u4f60\u6e96\u5099\u7684 FB \u8349\u7a3f\uff1a\n"
            "\u7aef\u5348\u7bc0\u5feb\u6a02\uff01\n"
            "\u795d\u5927\u5bb6\u5e73\u5b89\u9806\u5fc3\uff0c\u7cbd\u9999\u6eff\u6eff\u3002\n"
            "#\u7aef\u5348\u7bc0 #\u7cbd\u5b50\n"
            "\u82e5\u60f3\u8abf\u6574\u98a8\u683c\uff0c\u8ddf\u6211\u8aaa\u3002"
        ))


def _preview_understanding():
    return {
        "content_task_level": publish_intent.PREVIEW,
        "requested_actions": ["compose", "show_preview"],
        "publish_after_approval": True,
        "target_platform": "facebook",
        "target_resolution": {"pending_after_approval_action": "fill_then_confirm_commit"},
    }


def test_fast_draft_preview_never_enters_browser_or_tool_loop(monkeypatch):
    conv = "fast-draft-" + uuid.uuid4().hex
    provider = _FastProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_prepare_turn",
                        lambda message, conversation_id, history, **kw:
                        (_preview_understanding(), {}, ""))
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser opened")))
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    res = router.handle_chat("\u5e6b\u6211\u767c FB \u7aef\u5348\u6587\uff0c\u5148\u64ec\u7a3f\u7d66\u6211\u770b\uff0cOK \u518d\u767c", conv)

    assert res["status"] == progress.DONE
    assert res["meta"]["reason"] == "fast_draft_preview"
    assert res["meta"]["tool_loop"] is False
    assert provider.calls == 1
    body = res["content_block"]["body"]
    assert "\u7aef\u5348\u7bc0\u5feb\u6a02" in body
    assert "---" not in body
    assert "\u82e5\u60f3\u8abf\u6574" not in body
    ts = database.get_task_state(conv)
    assert ts["pending_state"] == cf.DRAFT_PREVIEW
    assert ts["pending_after_approval_action"] == "fill_then_confirm_commit"
    assert ts["draft_body"] == body


def test_stream_uses_same_fast_draft_preview(monkeypatch):
    conv = "fast-draft-stream-" + uuid.uuid4().hex
    provider = _FastProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_prepare_turn",
                        lambda message, conversation_id, history, **kw:
                        (_preview_understanding(), {}, ""))
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser opened")))
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    frames = list(router.handle_chat_stream("\u5e6b\u6211\u767c FB \u7aef\u5348\u6587\uff0c\u5148\u64ec\u7a3f\u7d66\u6211\u770b\uff0cOK \u518d\u767c", conv))
    result_frame = [f for f in frames if '"event": "result"' in f][-1]
    payload = json.loads(result_frame[len("data: "):])
    res = payload["result"]

    assert res["meta"]["reason"] == "fast_draft_preview"
    assert res["content_block"]["body"] == database.get_task_state(conv)["draft_body"]
    assert provider.calls == 1


def test_real_user_fathers_day_request_is_fast_preview_not_browser(monkeypatch):
    conv = "fast-draft-real-user-" + uuid.uuid4().hex
    provider = _FastProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser opened")))
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    msg = "\u5e6b\u6211\u5728FB\u767c\u6587 \u95dc\u65bc\u7236\u89aa\u7bc0 \u5148\u6253\u8349\u7a3f\u7d66\u6211\u770b \u6211\u8aaaOK\u5728\u5e6b\u6211\u767c\u6587"
    res = router.handle_chat(msg, conv)

    assert res["meta"]["reason"] == "fast_draft_preview"
    assert "\u7236\u89aa\u7bc0" in database.get_task_state(conv)["draft_topic"]
    assert database.get_task_state(conv)["pending_state"] == cf.DRAFT_PREVIEW
    assert provider.calls == 1


def test_real_estate_latest_news_wording_uses_fast_research_preview(monkeypatch):
    conv = "fast-draft-realestate-news-" + uuid.uuid4().hex
    provider = _FastProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "reason": "ok",
                                            "items": [{"title": "\u623f\u5e02\u65b0\u805e\uff1a\u5eab\u5b58\u5347\u6eab",
                                                       "source": "\u6e2c\u8a66\u5a92\u9ad4",
                                                       "published_at": "2026-06-20",
                                                       "url": "https://example.test/news"}]})
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser opened")))
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    msg = ("\u6211\u60f3\u767c\u95dc\u65bc\u623f\u5730\u7522\u7684\u6587\u7ae0 "
           "\u4f60\u53bb\u641c\u5c0b\u6700\u65b0\u7684\u623f\u5730\u7522\u8cc7\u8a0a "
           "\u5e6b\u6211\u6253\u4e00\u4efd\u7a3f \u767c\u5728FB\u4e0a "
           "\u6211\u5148\u770b\u7a3fOK\u518d\u767c")
    res = router.handle_chat(msg, conv)

    assert res["meta"]["reason"] == "fast_draft_preview"
    assert res["meta"]["research_used"] is True
    assert res["meta"]["tool_loop"] is False
    ts = database.get_task_state(conv)
    assert ts["draft_topic"] == "\u623f\u5730\u7522"
    assert ts["target_platform"] == "facebook"
    assert "\u623f\u5e02\u65b0\u805e" in res["content_block"]["body"]


def test_research_refusal_text_is_replaced_by_source_based_draft(monkeypatch):
    conv = "fast-draft-research-refusal-" + uuid.uuid4().hex

    class _RefusalProvider(_FastProvider):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            self.calls += 1
            return ProviderResponse(text="\u6211\u7121\u6cd5\u5373\u6642\u641c\u5c0b\u6700\u65b0\u623f\u5730\u7522\u8cc7\u8a0a\uff0c\u8acb\u63d0\u4f9b\u65b0\u805e\u7d20\u6750\u3002")

    provider = _RefusalProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "reason": "ok",
                                            "items": [{"title": "\u623f\u5e02\u65b0\u805e\uff1a\u4ea4\u6613\u91cf\u8b8a\u5316",
                                                       "source": "\u6e2c\u8a66\u5a92\u9ad4"}]})

    msg = ("\u6211\u60f3\u767c\u95dc\u65bc\u623f\u5730\u7522\u7684\u6587\u7ae0 "
           "\u4f60\u53bb\u641c\u5c0b\u6700\u65b0\u7684\u623f\u5730\u7522\u8cc7\u8a0a "
           "\u5e6b\u6211\u6253\u4e00\u4efd\u7a3f \u767c\u5728FB\u4e0a "
           "\u6211\u5148\u770b\u7a3fOK\u518d\u767c")
    res = router.handle_chat(msg, conv)
    body = res["content_block"]["body"]

    assert "\u7121\u6cd5\u5373\u6642\u641c\u5c0b" not in body
    assert "\u8acb\u63d0\u4f9b\u65b0\u805e" not in body
    assert "\u623f\u5e02\u65b0\u805e" in body


def test_real_estate_news_ai_test_with_image_is_decomposed(monkeypatch):
    conv = "fast-draft-realestate-image-" + uuid.uuid4().hex

    class _PlainProvider(_FastProvider):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            self.calls += 1
            return ProviderResponse(text=(
                "最近房地產市場消息不少，從交易量、政策訊號到買方觀望，"
                "都值得正在看房的人停下來盤點自己的預算與需求。\n\n"
                "#房地產 #台灣房市"
            ))

    provider = _PlainProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "reason": "ok",
                                            "query": "台灣 房地產 最新 新聞",
                                            "items": [{"title": "房市新聞：交易量觀望升溫",
                                                       "source": "測試媒體",
                                                       "published_at": "2026-06-20",
                                                       "url": "https://example.test/news"}]})
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser opened")))
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    msg = ("我想發測試文章字fb 內容先用房地產新聞 需要最新的 "
           "先弄一份稿給我參考 我說ok再發 發的文章要寫 ai測試中 "
           "如果可以幫我配一張圖 你幫我畫好")
    res = router.handle_chat(msg, conv)
    ts = database.get_task_state(conv)

    assert res["meta"]["reason"] == "fast_draft_preview"
    assert res["meta"]["tool_loop"] is False
    assert res["meta"]["research_used"] is True
    assert "AI測試中" in res["content_block"]["body"]
    assert ts["draft_topic"] == "房地產"
    assert ts["draft_image_artifact_id"]
    assert res["artifacts"][0]["type"] == "image"


def test_social_post_with_image_without_review_still_prepares_draft_and_image(monkeypatch):
    conv = "fast-draft-social-image-no-review-" + uuid.uuid4().hex
    provider = _FastProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser opened")))
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    msg = "幫我發 FB 文章，內容關於房地產新聞，並幫我配圖"
    res = router.handle_chat(msg, conv)
    ts = database.get_task_state(conv)

    assert res["meta"]["reason"] == "fast_draft_preview"
    assert ts["target_platform"] == "facebook"
    assert ts["draft_image_artifact_id"]
    assert res["artifacts"][0]["type"] == "image"


def test_direct_image_request_generates_artifact_without_llm(monkeypatch):
    conv = "direct-image-" + uuid.uuid4().hex
    monkeypatch.setattr(router, "select_provider",
                        lambda: (_ for _ in ()).throw(AssertionError("provider selected")))

    res = router.handle_chat("幫我畫一張台灣房地產新聞配圖", conv)

    assert res["meta"]["reason"] == "local_image_generation"
    assert res["meta"]["tool_loop"] is False
    assert res["artifacts"][0]["type"] == "image"
    assert res["artifacts"][0]["mime_type"] == "image/png"


def test_image_followup_binds_generated_artifact_to_existing_draft(monkeypatch):
    conv = "image-followup-bind-" + uuid.uuid4().hex
    database.save_task_state(conv, {
        "draft_body": "房地產新聞心得分享，AI測試中。這是一篇準備發布到 Facebook 的測試貼文。",
        "draft_topic": "房地產",
        "target_platform": "facebook",
        "pending_state": cf.DRAFT_PREVIEW,
        "research_sources": [{"title": "房市新聞：交易量變化", "source": "測試媒體"}],
    })
    monkeypatch.setattr(router, "select_provider",
                        lambda: (_ for _ in ()).throw(AssertionError("provider selected")))

    res = router.handle_chat("配圖呢", conv)
    ts = database.get_task_state(conv)

    assert res["meta"]["reason"] == "local_image_generation"
    assert res["artifacts"][0]["type"] == "image"
    assert res["artifacts"][0]["mime_type"] == "image/png"
    assert ts["draft_image_artifact_id"] == res["artifacts"][0]["artifact_id"]
    assert "綁定" in res["friendly_message"]


def test_research_runs_when_requested_actions_has_research_even_without_flag(monkeypatch):
    """Honesty fix: a draft task whose requested_actions contains 'research' must
    actually fetch sources, even if the separate requires_news_research flag is unset.
    Previously the plan claimed research but the path skipped it and fabricated."""
    conv = "fast-draft-honest-research-" + uuid.uuid4().hex
    called = {}

    class _HouseProvider(_FastProvider):
        def generate(self, messages, tools, on_delta=None, on_activity=None):
            self.calls += 1
            return ProviderResponse(text="房市新聞重點：交易量回升，買方仍觀望。#房市")

    provider = _HouseProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    # understanding asks for research but does NOT set requires_news_research (the bug shape)
    monkeypatch.setattr(router, "_prepare_turn",
                        lambda message, conversation_id, history, **kw: ({
                            "content_task_level": publish_intent.DRAFT_CONTENT,
                            "requested_actions": ["research", "compose", "show_preview"],
                            "draft_topic": "房地產",
                            "target_platform": "",
                        }, {}, ""))
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: called.__setitem__("topic", topic) or {
                            "ok": True, "reason": "ok", "query": "房地產 最新 新聞",
                            "items": [{"title": "房市新聞：交易量回升", "source": "測試媒體",
                                       "published_at": "2026-06-25",
                                       "url": "https://news.test/a"}]})
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("browser opened")))
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    res = router.handle_chat("幫我寫一篇房地產貼文", conv)

    assert called.get("topic") == "房地產"          # research actually ran
    assert res["meta"]["research_used"] is True
    assert res["meta"]["reason"] == "fast_draft_preview"


def test_query_report_reaches_tool_loop_not_draft(monkeypatch):
    """The misrouted case: "查X→告訴我詳細內容" (a report/query) must NOT hit the
    social-post-draft fast path — it reaches the tool loop instead (and is never a draft)."""
    conv = "query-report-loop-" + uuid.uuid4().hex
    provider = _FastProvider()
    monkeypatch.setattr(router, "select_provider", lambda: (provider, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    # the draft fast path must never run for a pure report/query
    monkeypatch.setattr(router, "_resolve_fast_draft_preview",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("draft path entered")))
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: {"stop": False, "note_addition": ""})
    reached = {}
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: reached.__setitem__("loop", True) or {
                            "status": progress.DONE, "friendly_message": "重點如下…",
                            "steps": [], "meta": {"reason": "tool_loop"}})

    # not a 「新聞」 listing (那走 news_list) → a generic report/query → the loop.
    res = router.handle_chat("幫我查房市行情,然後告訴我詳細內容", conv)

    assert reached.get("loop") is True              # routed to the tool loop
    assert res.get("content_block", {}).get("type") != "social_post"  # not a post draft


def test_show_current_draft_replays_stored_body(monkeypatch):
    conv = "show-draft-" + uuid.uuid4().hex
    database.save_task_state(conv, {
        "draft_body": "\u7236\u89aa\u7bc0\u5feb\u6a02\uff01\u8b1d\u8b1d\u7238\u7238\u4e00\u76f4\u4ee5\u4f86\u7684\u966a\u4f34\u3002",
        "draft_topic": "\u7236\u89aa\u7bc0",
        "target_platform": "facebook",
        "pending_state": cf.DRAFT_PREVIEW,
    })
    monkeypatch.setattr("app.agent.loop.run_tool_loop",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")))

    res = router.handle_chat("\u7d66\u6211\u770b\u8349\u7a3f", conv)

    assert res["meta"]["reason"] == "show_current_draft"
    assert "\u7236\u89aa\u7bc0" in res["content_block"]["title"]
    assert res["content_block"]["body"].startswith("\u7236\u89aa\u7bc0")


def test_stream_show_current_draft_replays_stored_body(monkeypatch):
    conv = "stream-show-draft-" + uuid.uuid4().hex
    database.save_task_state(conv, {
        "draft_body": "父親節快樂！謝謝爸爸一直以來的陪伴。",
        "draft_topic": "父親節",
        "target_platform": "facebook",
        "pending_state": cf.DRAFT_PREVIEW,
    })
    monkeypatch.setattr(
        "app.agent.loop.run_tool_loop",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("tool loop entered")),
    )

    frames = list(router.handle_chat_stream("給我看草稿", conv))
    result_frames = [frame for frame in frames if '"event": "result"' in frame]

    assert result_frames
    assert any("show_current_draft" in frame for frame in result_frames)
    assert any("父親節快樂" in frame for frame in result_frames)


def test_publish_word_from_pending_draft_fills_then_publishes(monkeypatch):
    conv = "publish-pending-draft-" + uuid.uuid4().hex
    database.save_task_state(conv, {
        "draft_body": "\u7236\u89aa\u7bc0\u5feb\u6a02\uff01\u8b1d\u8b1d\u7238\u7238\u4e00\u76f4\u4ee5\u4f86\u7684\u966a\u4f34\u8207\u4ed8\u51fa\uff0c\u795d\u5927\u5bb6\u7236\u89aa\u7bc0\u5feb\u6a02\u3002",
        "draft_topic": "\u7236\u89aa\u7bc0",
        "target_platform": "facebook",
        "pending_state": cf.DRAFT_PREVIEW,
        "pending_after_approval_action": "fill_then_confirm_commit",
    })
    called = {}
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: called.__setitem__("open", True) or
                        {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda content, **k: called.__setitem__("content", content) or
                        {"intent": "form_fill", "platform": "facebook", "result": "success",
                         "commit_action_label": "publish",
                         "verification_evidence": ["readback_text_matched"]})
    monkeypatch.setattr("app.browser.external_commit_executor.commit",
                        lambda **k: called.__setitem__("commit", k) or
                        {"result": "success", "clicked": True, "action_label": "publish",
                         "evidence": ["composer_dialog_closed"]})

    res = router.handle_chat("\u767c\u5e03", conv)

    assert called["open"] is True
    assert "\u7236\u89aa\u7bc0" in called["content"]
    assert called["commit"]["live_commit_authorized"] is True
    assert res["meta"]["reason"] == "commit_executed_verified"


def test_publish_with_required_image_does_not_commit_text_only(monkeypatch):
    conv = "publish-image-not-attached-" + uuid.uuid4().hex
    database.save_task_state(conv, {
        "draft_body": "房地產新聞心得分享，AI測試中。這是一篇準備發布到 Facebook 的測試貼文。",
        "draft_topic": "房地產",
        "target_platform": "facebook",
        "pending_state": cf.DRAFT_PREVIEW,
        "pending_after_approval_action": "fill_then_confirm_commit",
        "draft_image_artifact_id": "art_test_image",
    })
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda content, **k: {"intent": "form_fill", "platform": "facebook",
                                              "result": "success",
                                              "verification_evidence": ["readback_text_matched"]})
    monkeypatch.setattr("app.browser.external_commit_executor.commit",
                        lambda **k: (_ for _ in ()).throw(
                            AssertionError("must not publish text-only when image is required")))

    res = router.handle_chat("發布", conv)

    assert res["meta"]["reason"] == "media_attachment_not_verified"
    assert res["status"] == progress.PARTIAL
    assert database.get_task_state(conv)["pending_state"] == cf.EDITOR_FILLED


def test_publish_with_required_image_uploads_image_before_commit(monkeypatch):
    conv = "publish-image-attached-" + uuid.uuid4().hex
    database.save_task_state(conv, {
        "draft_body": "房地產新聞心得分享，AI測試中。這是一篇準備發布到 Facebook 的測試貼文。",
        "draft_topic": "房地產",
        "target_platform": "facebook",
        "pending_state": cf.DRAFT_PREVIEW,
        "pending_after_approval_action": "fill_then_confirm_commit",
        "draft_image_artifact_id": "art_test_image",
    })
    called = {}
    monkeypatch.setattr("app.browser.web_task_entry.run",
                        lambda **k: {"result": "observed", "obstructions_handled": []})
    monkeypatch.setattr("app.browser.web_composer_agent.fill",
                        lambda content, **k: {"intent": "form_fill", "platform": "facebook",
                                              "result": "success",
                                              "verification_evidence": ["readback_text_matched"]})
    monkeypatch.setattr("app.artifacts.service.get",
                        lambda aid: SimpleNamespace(local_path="C:/xiaoyan/artifacts/post.png"))

    def fake_upload(name, arguments, **kwargs):
        called["upload"] = {"name": name, "arguments": arguments, "kwargs": kwargs}
        return results.ok("uploaded", executed=True, verified=True,
                          verification_evidence=["thumbnail_visible"])

    monkeypatch.setattr("app.agent.executor.run_tool", fake_upload)
    monkeypatch.setattr("app.browser.external_commit_executor.commit",
                        lambda **k: called.__setitem__("commit", k) or
                        {"result": "success", "clicked": True, "action_label": "publish",
                         "evidence": ["composer_dialog_closed"]})

    res = router.handle_chat("發布", conv)
    ts = database.get_task_state(conv)

    assert called["upload"]["name"] == "browser_upload_image"
    assert called["upload"]["arguments"]["local_path"].endswith("/post.png")
    assert called["upload"]["kwargs"]["task_type"] == "social_post"
    assert called["commit"]["live_commit_authorized"] is True
    assert ts["media_attached_verified"] is True
    assert ts["media_artifact_id"] == "art_test_image"
    assert res["meta"]["reason"] == "commit_executed_verified"
