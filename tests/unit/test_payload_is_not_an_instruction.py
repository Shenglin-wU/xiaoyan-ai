"""Content a tool writes or examines is data, not something it will carry out.

The destructive-phrasing scan read every parameter, so a Word file summarising a PDF
that mentions 付款條件 was escalated to high risk and stopped to ask permission, and a
note saying 「請清空舊資料」 did the same. Summarising a document does not execute the
sentences inside it.

The same principle, one layer down from the scam check: there the material under
EXAMINATION was being read as an instruction; here it is the material being WRITTEN.
"""

from __future__ import annotations

from app.agent import safety


def _confirms(tool: str, args: dict, declared: str = "low") -> bool:
    return bool(safety.evaluate(tool, args, declared_risk=declared,
                                allowed_roots=None)["requires_confirmation"])


def test_a_document_about_payment_is_still_just_a_document():
    assert not _confirms("create_document",
                         {"title": "摘要", "blocks": [{"text": "客戶付款條件為月結三十天。"}]})
    assert not _confirms("create_document",
                         {"title": "摘要", "blocks": [{"text": "請清空舊資料後再匯入。"}]})
    assert not _confirms("file_write", {"path": "note.txt", "content": "請清空舊資料"})


def test_a_destructive_target_still_confirms():
    """The scan exists for what DIRECTS the action, and that has not changed."""
    assert _confirms("file_delete", {"path": "C:/tmp/x.txt"})
    assert _confirms("file_write", {"path": "C:/tmp/清空全部.txt", "content": "x"})


def test_code_is_not_payload():
    """run_python really does execute what it is handed, so its parameter is not
    exempt — and the tool is declared high, which confirms on every call."""
    assert "code" not in safety._PAYLOAD_KEYS
    assert _confirms("run_python", {"code": "print(1)"}, declared="high")
    verdict = safety.evaluate("run_python",
                              {"code": 'open("C:/Windows/System32/x","w")'},
                              declared_risk="high", allowed_roots=None)
    assert verdict["allow"] is False


def test_the_outbound_note_states_the_route_rather_than_refusing():
    """This test used to assert 「沒有任何寄送工具」 and 「不要詢問收件人」, which pinned a
    claim that turned out to be false: browser_commit_action is exposed and gated, so
    sending by driving the user's logged-in webmail is a real, authorised route. What
    was actually wrong was offering 「Outlook 還是 Gmail?」 as though 小言 had accounts
    of its own."""
    from app.agent import loop

    note = loop._outbound_capability_note()
    assert "API" in note, "it should say what is missing: an account of its own"
    assert "已經登入" in note and "授權" in note, "the real route and its condition"
    assert "不能寄" not in note, "it can send by driving the browser, with authorisation"
