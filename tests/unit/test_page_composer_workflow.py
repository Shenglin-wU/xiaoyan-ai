"""The first Facebook Page workflow: write into a named Page's composer and stop before
publishing (owner, 2026-12-03). Offline: the page is described by accessibility elements,
the screen by small pictures; no browser, no AI, no account."""

from __future__ import annotations

import io

import pytest

from app.agent import executor, loop, progress, safety
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.social import capture_scope, composer_workflow as cw
from app.tools import results

PAGE = "好宅日常"
ASK = "幫我在粉專「好宅日常」寫一篇週末看屋的貼文，放進發文框就好，先不要發布。"
POST = "週末來楊梅看屋吧！三房兩廳、採光好，歡迎私訊預約。"


def _el(role, name, bounds, value=""):
    return {"role": role, "name": name, "bounds": list(bounds), "value": value, "source": "uia"}


def _composer_open(identity=f"{PAGE}，在想些什麼？", value=""):
    return [_el("dialog", "建立貼文", (400, 100, 1000, 700)),
            _el("link", PAGE, (440, 160, 560, 180)),
            _el("edit", identity, (430, 220, 970, 420), value),
            _el("button", "相片／影片", (440, 560, 560, 590)),
            _el("button", "發佈", (430, 630, 970, 670)),
            _el("link", "某某人", (100, 900, 200, 920))]          # a feed author, outside


# --- who and what ----------------------------------------------------------------------

def test_the_owners_sentence_is_the_page_workflow():
    p = cw.profile_for(ASK)
    assert p == {"workflow": cw.WORKFLOW, "platform": "facebook", "kind": "page", "page_name": PAGE}
    assert cw.profile_for("幫我在指定的 Facebook 粉專寫一篇貼文，放進發文框就好，先不要發布。")["page_name"] == ""


@pytest.mark.parametrize("text", [
    "幫我在粉專「好宅日常」發一篇週末看屋的貼文",                   # a publish, not this workflow
    "幫我寫一篇貼文，先不要發",                                       # a draft in the chat
    "幫我在臉書社團「楊梅買房」寫一篇放進發文框，先不要發",           # a group posts as the person
    "幫我在 IG 寫一篇放進發文框，先不要發",                            # not Facebook
])
def test_other_requests_are_not_this_workflow(text):
    assert cw.profile_for(text) is None


def test_the_router_puts_the_profile_on_the_turn():
    from app.agent import router, understanding

    u = understanding.understand(ASK, context={})
    assert router._task_profile(u)["composer_workflow"]["page_name"] == PAGE
    assert "粉專「好宅日常」" in cw.note(cw.profile_for(ASK))


# --- nothing is pressed that would publish ---------------------------------------------

@pytest.fixture
def scope(monkeypatch):
    monkeypatch.setattr(cw, "_last_read", lambda: _composer_open())
    with cw.active(cw.profile_for(ASK)) as p:
        yield p


@pytest.mark.parametrize("tool,args", [
    ("browser_commit_action", {"target_ref": "r9", "authorization_id": "x"}),
    ("browser_click", {"target_name": "發佈"}),
    ("browser_click", {"target_name": "下一步"}),
    ("browser_click", {"target_name": "排程貼文"}),
    ("browser_click", {"target_name": "捨棄"}),
    ("browser_click", {"target_name": "切換為好宅日常"}),
    ("browser_click_visual_target", {"target_id": "v3", "label": "Post"}),
    ("browser_press_key", {"key": "ctrl+Enter"}),
    ("browser_upload_file", {"path": "C:/x.jpg"}),
    ("social_schedule_posts", {"posts": []}),
])
def test_publishing_and_its_neighbours_are_refused_outright(scope, tool, args):
    v = safety.evaluate(tool, args, publish_authorized=True)
    assert v["allow"] is False and v["requires_confirmation"] is False


def test_a_publish_button_inside_a_batch_is_refused(scope):
    v = safety.evaluate("browser_steps", {"steps": [
        {"do": "type", "target_name": f"{PAGE}，在想些什麼？", "text": POST},
        {"do": "click", "target_name": "發佈"}]})
    assert v["allow"] is False


@pytest.mark.parametrize("tool,args", [
    ("browser_click", {"target_name": f"{PAGE}，在想些什麼？"}),
    ("browser_click", {"target_name": "相片／影片"}),
    ("browser_press_key", {"key": "Enter"}),
    ("browser_snapshot", {}),
])
def test_opening_and_reading_the_composer_is_left_to_the_ordinary_rules(scope, tool, args):
    assert cw.verdict(tool, args) is None


def test_nothing_changes_outside_the_workflow():
    assert cw.current() is None
    assert cw.verdict("browser_commit_action", {}) is None


# --- nothing is typed until the screen shows the requested Page ------------------------

def _type_verdict(monkeypatch, elements, page=PAGE, target=f"{PAGE}，在想些什麼？"):
    monkeypatch.setattr(cw, "_last_read", lambda: elements)
    prof = {**cw.profile_for(ASK), "page_name": page}
    with cw.active(prof):
        return cw.verdict("browser_type", {"target_name": target, "text": POST})


def test_typing_into_the_requested_pages_composer_is_allowed(monkeypatch):
    assert _type_verdict(monkeypatch, _composer_open()) is None


def test_a_name_that_only_lies_under_the_composer_does_not_say_who_posts(monkeypatch):
    """By position alone the page behind an open composer counts too (the first real fill,
    2026-12-09); the author line counts only when the accessibility tree says it is inside
    (test_page_workflow_uses_real_page_rules)."""
    els = _composer_open(identity="建立公開貼文…")                      # no name in the box itself
    assert cw.identity_now(PAGE, els)["status"] == "unknown"
    assert _type_verdict(monkeypatch, els, target="建立公開貼文…")["reason"] == "identity_unconfirmed"


def test_another_identity_is_never_typed_into_nor_switched(monkeypatch):
    v = _type_verdict(monkeypatch, _composer_open(identity="王小明，在想些什麼？"))
    assert v["allow"] is False and v["reason"] == "wrong_identity" and "王小明" in v["explanation"]


def test_an_unknown_identity_waits(monkeypatch):
    v = _type_verdict(monkeypatch, [_el("edit", "在想些什麼？", (10, 10, 300, 60))])
    assert v["allow"] is False and v["reason"] == "identity_unconfirmed"


def test_an_unnamed_page_is_asked_about(monkeypatch):
    v = _type_verdict(monkeypatch, _composer_open(), page="")
    assert v["reason"] == "page_not_named"


def test_finding_the_page_by_search_needs_no_identity(monkeypatch):
    assert _type_verdict(monkeypatch, [], target="搜尋 Facebook") is None


# --- the end check and the reply -------------------------------------------------------

def _check(elements, typed=(POST,), ocr_text=""):
    with cw.active(cw.profile_for(ASK)):
        return cw.finish_check(list(typed), read=lambda: elements, ocr=lambda area: ocr_text)


def test_a_post_read_back_in_the_pages_composer_is_done():
    c = _check(_composer_open(value=POST))
    assert c["verified"] and c["content_by"] == "accessibility" and c["identity"] == "ok"
    reply = cw.report(c, [POST])
    assert "還沒有發布" in reply and "自己按「發佈」" in reply and POST in reply
    assert "已發布" not in reply and "已經發布" not in reply


def test_the_screen_reads_back_what_accessibility_cannot():
    c = _check(_composer_open(value=""), ocr_text=f"{PAGE}\n{POST}\n發佈")
    assert c["verified"] and c["content_by"] == "screen_ocr"


@pytest.mark.parametrize("elements,typed,reason", [
    (_composer_open(value=""), (POST,), "content_unverified"),
    ([], (POST,), "composer_not_open"),
    (_composer_open(identity="王小明，在想些什麼？", value=POST), (POST,), "wrong_identity"),
    (_composer_open(), (), "nothing_typed"),
])
def test_what_is_not_on_the_screen_is_said(elements, typed, reason):
    c = _check(elements, typed)
    assert not c["verified"] and reason in c["reasons"]
    reply = cw.report(c, list(typed))
    assert reply.startswith("這次還沒完成") and "沒有發布任何東西" in reply


def _fake_run(typed_into):
    def run(name, args, **kw):
        typed_into.append(name)
        if name == "browser_type":
            return results.ok("已輸入", data={}, executed=True, verified=True)
        return results.ok("看過頁面", data={}, executed=True, verified=True)
    return run


def test_the_loop_ends_on_what_the_screen_shows(monkeypatch):
    ran: list = []
    monkeypatch.setattr(executor, "run_tool", _fake_run(ran))
    monkeypatch.setattr(cw, "_fresh_read", lambda: _composer_open(value=POST))
    monkeypatch.setattr(cw, "_ocr_area", lambda area: "")
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_name": f"{PAGE}，在想些什麼？",
                                                               "text": POST}, "c1")]),
        ProviderResponse(text="已經幫你發布了！"),                     # what the model says is not the reply
    ])
    profile = {"requested_actions": ["compose", "fill_editor"], "composer_workflow": cw.profile_for(ASK)}
    res = loop.run_tool_loop(provider, ASK, conversation_id="pcw-1", task_profile=profile)
    assert res["status"] == progress.DONE and ran == ["browser_type"]
    reply = res.get("friendly_message") or res.get("message") or ""
    assert "還沒有發布" in reply and "已經幫你發布" not in reply
    assert cw.current() is None                                      # the scope ended with the turn


def test_the_loop_looks_again_once_then_says_what_is_missing(monkeypatch):
    monkeypatch.setattr(executor, "run_tool", _fake_run([]))
    monkeypatch.setattr(cw, "_fresh_read", lambda: [])
    monkeypatch.setattr(cw, "_ocr_area", lambda area: "")
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("browser_type", {"target_name": "x", "text": POST}, "c1")]),
        ProviderResponse(text="好了。"),
        ProviderResponse(text="好了。"),
    ])
    profile = {"requested_actions": ["compose", "fill_editor"], "composer_workflow": cw.profile_for(ASK)}
    res = loop.run_tool_loop(provider, ASK, conversation_id="pcw-2", task_profile=profile)
    assert res["status"] == progress.PARTIAL
    assert "畫面上沒有看到打開的發文框" in (res.get("friendly_message") or res.get("message") or "")


# --- what a picture may show -----------------------------------------------------------

def _png(size=(1200, 1000), color=(200, 30, 30)):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _marks():
    return [{"bounds": e["bounds"], "name": e["name"], "role": e["role"]}
            for e in _composer_open() if e["role"] != "dialog"]


def test_only_the_identity_and_composer_are_shown(scope):
    from PIL import Image

    out = capture_scope.limit(_png(), _marks(), real_call=False)
    assert out["ok"] and out["boxes"]
    img = Image.open(io.BytesIO(out["data"])).convert("RGB")
    assert img.getpixel((600, 300)) != (0, 0, 0)            # the composer box
    assert img.getpixel((150, 910)) == (0, 0, 0)            # a feed author
    assert img.getpixel((50, 50)) == (0, 0, 0)              # the rest of the page
    assert all(m["name"] != "某某人" for m in out["marks"])


def test_a_feed_share_button_does_not_open_a_window_onto_the_feed(scope):
    marks = _marks() + [{"bounds": [300, 1800, 380, 1830], "name": "分享", "role": "button"}]
    out = capture_scope.limit(_png((1200, 2000)), marks, real_call=False)
    assert all(b[1] < 1700 for b in out["boxes"])


def test_nothing_is_sent_when_the_composer_cannot_be_found(scope):
    out = capture_scope.limit(_png(), [{"bounds": [10, 10, 90, 40], "name": "首頁", "role": "link"}],
                              real_call=False)
    assert out == {"ok": False, "reason": capture_scope.REFUSED, "message": capture_scope.REFUSED_MESSAGE}


def test_outside_social_pages_nothing_changes():
    assert capture_scope.limit(_png(), _marks(), real_call=False) is None


def test_a_real_look_on_a_social_page_is_limited_too(monkeypatch):
    monkeypatch.setattr(capture_scope, "_on_a_social_page", lambda: True)
    assert capture_scope.applies(real_call=True)
    assert not capture_scope.applies(real_call=False)


def test_the_vision_model_receives_only_the_masked_picture(scope, tmp_path):
    import base64

    from PIL import Image

    from app.browser import vision_observer

    shot = tmp_path / "shot.png"
    shot.write_bytes(_png())
    seen = []

    def call(b64, mime, prompt):
        seen.append(Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB"))
        return '{"page_type":"composer","clickable_targets":[]}'

    vision_observer.observe(str(shot), goal="x", vision_call=call, marks=_marks())
    assert seen and all(img.getpixel((150, 910)) == (0, 0, 0) for img in seen)

    seen.clear()
    refused = vision_observer.observe(str(shot), goal="x", vision_call=call,
                                      marks=[{"bounds": [10, 10, 90, 40], "name": "首頁", "role": "link"}])
    assert refused["reason"] == capture_scope.REFUSED and not seen
