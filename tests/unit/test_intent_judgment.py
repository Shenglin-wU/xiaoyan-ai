"""Semantic intent judgment: the MODEL decides read-only vs external-side-effect,
so a read-only learning task isn't misread as publishing — verified across three
SEMANTICALLY-EQUAL but differently-worded inputs (guards against keyword fixes)."""

from __future__ import annotations

from app.agent import intent_judgment as ij
from app.agent import publish_intent as pi
from app.agent import understanding

# Three different wordings of the SAME read-only intent (read/analyse my own posts
# to learn my writing style). None should be treated as publishing.
READ_ONLY_INPUTS = [
    "去FB讀我的發文，記錄我的發文風格",
    "幫我看看我平常在臉書都怎麼寫東西",
    "分析一下我過去的貼文，抓出我的寫作習慣",
]

# A stub standing in for what a competent model returns for a read-only task. It
# does NOT inspect keywords — it returns the judgment a model would for these.
_READ_ONLY_REPLY = ('{"goal":"分析使用者的貼文以歸納寫作風格",'
                    '"has_external_side_effect":false,'
                    '"expected_outcome":"一份使用者的寫作風格分析"}')
_PUBLISH_REPLY = ('{"goal":"把一篇新貼文發布到社群",'
                  '"has_external_side_effect":true,'
                  '"expected_outcome":"一篇已發布的貼文"}')

_PUBLISH_LEVELS = {pi.FILL_EDITOR, pi.PREVIEW, pi.PUBLISH}
_PUBLISH_ACTIONS = {"fill_editor", "publish", "verify_publication"}


# ── judge() ─────────────────────────────────────────────────────────────────
def test_judge_reads_model_judgment_both_ways():
    ro = ij.judge("任意", llm_call=lambda p: _READ_ONLY_REPLY)
    assert ro["source"] == "model" and ro["has_external_side_effect"] is False
    assert ro["expected_outcome"] and ro["goal"]

    pub = ij.judge("任意", llm_call=lambda p: _PUBLISH_REPLY)
    assert pub["has_external_side_effect"] is True  # round-trips, not hardcoded


def test_judge_honest_when_no_model():
    out = ij.judge("任意", llm_call=lambda p: None)  # no usable reply
    assert out["source"] == "unavailable" and out["has_external_side_effect"] is None


def test_parse_judgment_robustness():
    assert ij.parse_judgment("not json") is None
    assert ij.parse_judgment('{"goal":"x"}') is None  # missing the key field
    # string booleans are coerced
    assert ij.parse_judgment('{"has_external_side_effect":"true"}')["has_external_side_effect"] is True
    assert ij.parse_judgment('{"has_external_side_effect":"false"}')["has_external_side_effect"] is False


def test_judge_sends_the_actual_message():
    seen = {}
    ij.judge("分析我的貼文風格", llm_call=lambda p: seen.update(prompt=p) or _READ_ONLY_REPLY)
    assert "分析我的貼文風格" in seen["prompt"]  # the whole message is given to the model


# ── the model judges all three wordings as read-only (not a keyword test) ─────
def test_three_paraphrases_judged_read_only():
    # Same code path for every wording (judge passes the raw message to the model);
    # the stub stands in for a competent model reading these as read-only.
    for msg in READ_ONLY_INPUTS:
        j = ij.judge(msg, llm_call=lambda p: _READ_ONLY_REPLY)
        assert j["has_external_side_effect"] is False, msg
        assert "分析" in j["expected_outcome"] or "風格" in j["expected_outcome"], msg


# ── understand() never treats the three as publishing ────────────────────────
def test_three_paraphrases_never_publish():
    for msg in READ_ONLY_INPUTS:
        u = understanding.understand(msg, {"intent_llm_call": lambda p: _READ_ONLY_REPLY})
        assert u["content_task_level"] not in _PUBLISH_LEVELS, (msg, u["content_task_level"])
        assert not (_PUBLISH_ACTIONS & set(u["requested_actions"])), (msg, u["requested_actions"])
        assert not (u["publish_authorization"] or {}).get("explicit"), msg


def test_misclassified_read_task_is_downgraded():
    # 「讀我的發文，記錄發文風格」 is keyword-classified as publish_content; the model
    # says read-only -> it must be downgraded (the actual reported bug).
    msg = READ_ONLY_INPUTS[0]
    assert pi.classify(msg)["level"] == pi.PUBLISH        # deterministic false-positive
    u = understanding.understand(msg, {"intent_llm_call": lambda p: _READ_ONLY_REPLY})
    assert u["intent_judgment"]["has_external_side_effect"] is False
    assert u["content_task_level"] == pi.RESEARCH_ONLY    # downgraded, read-only
    assert "publish" not in u["requested_actions"] and "fill_editor" not in u["requested_actions"]


def test_genuine_publish_is_not_downgraded():
    # The SAME publish-classified input is NOT downgraded when the model says it does
    # need an external side effect — the model's verdict drives behavior both ways,
    # it is not a blanket read-only switch.
    msg = READ_ONLY_INPUTS[0]  # classifies as publish_content
    u = understanding.understand(msg, {"intent_llm_call": lambda p: _PUBLISH_REPLY})
    assert u["intent_judgment"]["has_external_side_effect"] is True
    assert u["content_task_level"] == pi.PUBLISH        # preserved, not downgraded


def test_no_model_keeps_deterministic_behavior():
    # With no injected model and no key, judgment is unavailable -> the deterministic
    # classifier's result is untouched (no fabricated downgrade).
    u = understanding.understand(READ_ONLY_INPUTS[0], {})
    assert u["intent_judgment"] is None or u["intent_judgment"]["source"] == "unavailable"
