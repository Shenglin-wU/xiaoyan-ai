"""A pasted API key is cleaned, and a refusal says what to do.

A new Gemini key was answered 「連線失敗（HTTP 400）」; Google's own reason behind the
400 was API_KEY_INVALID, and nothing told the user to wait a minute or re-copy.
"""

from __future__ import annotations

from app.security import key_format as k

GOOD = "AIza" + "B" * 35


def test_the_key_is_taken_out_of_the_paste():
    for raw in (GOOD, f"  {GOOD}\n", f"我的金鑰：{GOOD}", f"「{GOOD}」", "ＡＩｚａ" + "B" * 35,
                "AIza" + "B" * 20 + "\u200b" + "B" * 15):
        assert k.clean("gemini", raw) == (GOOD, ""), raw


def test_a_wrong_shape_is_kept_but_named():
    key, hint = k.clean("gemini", GOOD[:-1])
    assert key == GOOD[:-1] and "38 個字元" in hint
    key, hint = k.clean("gemini", "sk-proj-" + "a" * 40)
    assert "OpenAI 的金鑰" in hint and "切到「OpenAI」" in hint    # named, not just "not Gemini"
    assert k.clean("openai", "sk-proj-" + "a" * 40)[1] == ""


def test_googles_refusals_in_plain_words():
    invalid = 'HTTP Error 400: {"error": {"message": "API key not valid. Please pass a valid API key.", ' \
              '"status": "INVALID_ARGUMENT", "reason": "API_KEY_INVALID"}}'
    said = k.explain("gemini", 400, invalid)
    assert "1～2 分鐘" in said and "AIza" in said and "免費" in said
    assert "沒有開啟 Gemini API" in k.explain("gemini", 403, "SERVICE_DISABLED")
    assert "地區" in k.explain("gemini", 400, "User location is not supported for the API use.")
    assert k.explain("gemini", 500, "internal") == ""


def test_the_test_endpoint_uses_the_explanation():
    import urllib.error

    from app.api import settings

    settings._KEY_HINTS["gemini"] = "金鑰長度不對：…"
    e = urllib.error.HTTPError("x", 400, '{"reason": "API_KEY_INVALID"}', None, None)
    out = settings._classify_test_error(e, "gemini")
    assert out["message"].startswith("金鑰長度不對") and "無效" in out["message"]
    settings._KEY_HINTS.pop("gemini", None)


def test_the_new_auth_keys_are_gemini_keys():
    """Since 2026-05-28 AI Studio creates only 「AQ.」 auth keys; they are not 「not a
    Gemini key」, and they are masked like any other key."""
    aq = "AQ.Ab8RN6J" + "x" * 50
    assert k.clean("gemini", aq) == (aq, "")
    assert k.clean("gemini", f"金鑰：{aq} ") == (aq, "")
    assert "新式金鑰" in k.explain("gemini", 401, "ACCESS_TOKEN_TYPE_UNSUPPORTED")
    from app.browser import page_privacy
    from app.runtime import problem_reporting

    assert aq not in problem_reporting.scrub_text(f"key {aq}")
    assert any(p.search(f"x {aq}") for p in page_privacy._SECRET_PATTERNS)


def test_a_crowded_google_does_not_lock_a_free_key_out(monkeypatch):
    """503 / 429 on the test reply are Google being crowded; a key whose model list
    answers is let in (degraded), a refused key is not."""
    import urllib.error

    busy = urllib.error.HTTPError("x", 503, "currently experiencing high demand", None, None)
    out = _gemini_test_setup(monkeypatch, [(200, "")], generate=busy)
    assert out["ok"] is True and out["degraded"] is True and "金鑰可以用" in out["message"]
    refused = (400, '{"error": {"details": [{"reason": "API_KEY_INVALID"}]}}')
    assert _gemini_test_setup(monkeypatch, [refused] * 5)["ok"] is False


def test_what_sits_next_to_the_key_is_named_with_how_to_copy_the_key():
    """New users pasted what sits beside the key on AI Studio's page (2026-10-09) and
    were told to wait a minute - which could never help."""
    from app.security import key_format as kf

    cases = {"gen-lang-client-0612345678": "專案名稱", "123456789012": "專案編號",
             "…Ab3d": "遮住", "Gemini API Key": "名稱", "https://aistudio.google.com/apikey": "網址",
             "sk-proj-abcdefghijklmnopqrstuvwxyz123456": "OpenAI", "ya29.a0AfB_byCdef": "登入用的憑證"}
    for raw, said in cases.items():
        key, hint = kf.clean("gemini", raw)
        assert said in hint and "正確做法" in hint and "AQ." in hint, raw
    for good in ("AQ.Ab8RN6LxYzAbCdEfGhIjKlMnOpQrStUv", "AIza" + "SyA1234567890abcdefghijklmnopqrstuv"):
        assert kf.clean("gemini", good) == (good, "")


def test_a_refused_paste_that_is_not_a_key_is_not_told_to_wait(monkeypatch):
    from app.api import settings

    settings._KEY_HINTS["gemini"] = kf_hint = __import__("app.security.key_format", fromlist=["x"]).clean(
        "gemini", "gen-lang-client-0612345678")[1]

    class Refused(Exception):
        code = 400
        reason = "API_KEY_INVALID"

    msg = settings._classify_test_error(Refused("API key not valid"), "gemini")["message"]
    assert msg == kf_hint and "等 1～2 分鐘" not in msg


def test_hidden_characters_inside_a_key_are_taken_out():
    from app.security import key_format as kf

    real = "AQ.Ab8RN6LfakeFAKEfake0123456789abcdefGHIJKLmnopQRSTuvw"
    for dirty in (real[:10] + "­" + real[10:], "‪" + real + "‬", "﻿" + real,
                  real[:20] + "​" + real[20:]):
        assert kf.clean("gemini", dirty) == (real, "")


def test_a_key_is_found_on_the_clipboard_and_only_a_key():
    from app.security import key_format as kf

    real = "AQ.Ab8RN6LfakeFAKEfake0123456789abcdefGHIJKLmnopQRSTuvw"
    assert kf.find_key("API 金鑰：" + real + "\n", "gemini") == ("gemini", real)
    assert kf.find_key("sk-proj-" + "a" * 40, "gemini")[0] == "openai"
    assert kf.find_key("我上次複製的一段文字", "gemini") == ("", "")
    assert kf.find_key("projects/12/locations/global/keys/abc", "gemini") == ("", "")


def _gemini_test_setup(monkeypatch, answers, generate=None):
    from app.api import settings
    from app.security import keystore

    store = {"gemini": "AQ.Ab8RN6LfakeFAKEfake0123456789abcdefGHIJKLmnopQRSTuvw"}
    monkeypatch.setattr(keystore, "get_api_key", lambda p: store.get(p))
    monkeypatch.setattr(settings, "FRESH_KEY_WAIT", (0, 0, 0, 0))
    seen = iter(answers)
    monkeypatch.setattr(settings, "_gemini_models_answer", lambda key: next(seen))
    settings._KEY_HINTS["gemini"] = ""

    class Provider:
        model = "x"
        TIMEOUT = 30

        def build_initial_messages(self, *a):
            return []

        def generate(self, *a):
            if generate:
                raise generate
            return type("R", (), {"text": "ok"})()

    return settings._test_gemini_key(Provider())


def test_a_key_google_has_just_made_is_asked_again(monkeypatch):
    """A fresh key can be refused for a few seconds; a working key copied straight
    from AI Studio must not be told it is wrong (owner: 「保證使用者複製金鑰就能用」)."""
    invalid = (400, '{"error": {"details": [{"reason": "API_KEY_INVALID"}]}}')
    r = _gemini_test_setup(monkeypatch, [invalid, invalid, (200, "")])
    assert r["ok"] and r["message"] == "連線成功"


def test_a_slow_or_busy_reply_does_not_fail_an_accepted_free_key(monkeypatch):
    r = _gemini_test_setup(monkeypatch, [(200, "")], generate=TimeoutError("slow"))
    assert r["ok"] and r.get("degraded") and "金鑰可以用" in r["message"]
    busy = _gemini_test_setup(monkeypatch, [(503, "high demand")])
    assert busy["ok"] and busy.get("degraded")


def test_a_key_google_keeps_refusing_is_said_plainly(monkeypatch):
    invalid = (400, '{"error": {"details": [{"reason": "API_KEY_INVALID"}]}}')
    r = _gemini_test_setup(monkeypatch, [invalid] * 5)
    assert not r["ok"] and "金鑰無效" in r["message"]
    offline = _gemini_test_setup(monkeypatch, [(0, "URLError")])
    assert not offline["ok"] and "連不到 Google" in offline["message"]
