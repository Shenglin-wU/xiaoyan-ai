"""Gap 2 / C2 path 3 — vision reads post text from a screenshot (pure parse +
injected vision call). Honest when no vision provider."""

from __future__ import annotations

from app.browser import vision_text_reader as vtr


def _texts(items):
    return [it["text"] for it in items]


def test_parse_posts_response_extracts_strings():
    # back-compatible: plain strings -> non-truncated structured posts
    out = vtr.parse_posts_response('一些前綴 {"posts":["第一篇 😀 #tag","第二篇"]} 後綴')
    assert _texts(out) == ["第一篇 😀 #tag", "第二篇"]
    assert all(it["truncated"] is False and it["expand"] is None for it in out)


def test_parse_posts_response_structured_truncated_and_expand():
    out = vtr.parse_posts_response(
        '{"posts":[{"text":"今天看房","truncated":true,"expand":[810,640]},'
        '{"text":"完整短文","truncated":false,"expand":null}]}')
    assert out[0] == {"text": "今天看房", "truncated": True, "expand": [810, 640],
                      "authored_by_user": True}
    assert out[1]["truncated"] is False


def test_parse_marks_reshares_not_authored_by_user():
    out = vtr.parse_posts_response(
        '{"posts":[{"text":"我自己的原創貼文","authored_by_user":true},'
        '{"text":"轉貼別人的爭議文","authored_by_user":false}]}')
    assert out[0]["authored_by_user"] is True
    assert out[1]["authored_by_user"] is False


def test_parse_posts_response_handles_garbage():
    assert vtr.parse_posts_response("no json here") == []
    assert vtr.parse_posts_response('{"posts": "not a list"}') == []
    assert _texts(vtr.parse_posts_response('{"posts": ["", "  ", "ok"]}')) == ["ok"]


def test_parse_drops_ui_noise_and_strips_trailing_affordance():
    # a pure UI item is dropped; a trailing 'see more' is stripped from the body
    out = vtr.parse_posts_response(
        '{"posts":["查看更多","讚","今天天氣很好 查看更多","真正的貼文內容"]}')
    texts = _texts(out)
    assert "查看更多" not in texts and "讚" not in texts          # UI-only items dropped
    assert "今天天氣很好" in texts                                  # trailing affordance stripped
    assert "今天天氣很好 查看更多" not in texts


def test_read_posts_with_injected_vision(tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    res = vtr.read_posts(str(img), vision_call=lambda b, m, p: '{"posts":["貼文一","貼文二"]}')
    assert res["available"] is True and _texts(res["posts"]) == ["貼文一", "貼文二"]


def test_read_posts_missing_image_is_honest():
    res = vtr.read_posts("C:/no/such/shot.png",
                         vision_call=lambda b, m, p: '{"posts":["x"]}')
    assert res["available"] is False and res["reason"].startswith("no_screenshot")


def test_read_posts_unavailable_without_vision(monkeypatch, tmp_path):
    img = tmp_path / "s.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setattr(vtr.vision_observer, "available",
                        lambda: {"available": False, "reason": "no_api_key"})
    res = vtr.read_posts(str(img))  # no injected call -> real availability gate
    assert res["available"] is False and res["reason"] == "no_api_key"
    assert res["posts"] == []  # never fabricates
