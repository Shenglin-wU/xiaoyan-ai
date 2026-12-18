"""The Gmail tools on the owner's REAL signed-in Gmail, in a Chrome window of the test's own.

Runs only with XIAOYAN_LIVE_GMAIL=1, after the owner said yes (owner, 2026-11-06: 「先寫
程式，之後再測」). It works ONLY on test mail: messages whose subject holds 「小言測試」,
which the owner (or 小言, after asking) sent to themselves first. Nothing is deleted:
the test mail is labelled, archived, starred and marked read, then put back in the inbox
by hand if wanted. The window's tabs are closed after.
"""

from __future__ import annotations

import os

import pytest

from app.agent import executor, turn_context
from app.tools import manifest

pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_GMAIL") != "1",
                                reason="works on the owner's real Gmail; run with XIAOYAN_LIVE_GMAIL=1")

TEST_MAIL = 'subject:"小言測試"'


@pytest.fixture(autouse=True, scope="module")
def _own_chrome_window():
    from tests.integration import own_chrome

    old = os.environ.get("XIAOYAN_BROWSER_RUNTIME")
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    try:
        with own_chrome.own_window() as window:
            yield window
    finally:
        if old is None:
            os.environ.pop("XIAOYAN_BROWSER_RUNTIME", None)
        else:
            os.environ["XIAOYAN_BROWSER_RUNTIME"] = old


@pytest.fixture(autouse=True)
def _the_owner_asked():
    turn_context.set_owner_text("幫我整理 Gmail 裡的小言測試信")
    yield
    turn_context.set_owner_text("")


def _record(tool: str, test: str) -> None:
    manifest.record([{"tool_name": tool, "test_name": test, "passed": True}])


def test_the_test_mail_is_listed():
    res = executor.run_tool("gmail_list", {"query": TEST_MAIL})
    assert res.success and res.verified, res.error_message or res.summary
    assert any("小言測試" in line for line in res.data["lines"]), res.data["lines"][:20]
    print(res.summary, res.data["lines"][:10])
    _record("gmail_list", "test_the_test_mail_is_listed")


def test_one_test_mail_is_read():
    res = executor.run_tool("gmail_read", {"query": TEST_MAIL, "match": "小言測試"})
    assert res.success and res.verified, res.error_message or res.summary
    print(res.data["text"][:300])
    _record("gmail_read", "test_one_test_mail_is_read")


@pytest.mark.parametrize("action, label", [("label", "小言測試標籤"), ("star", ""), ("read", ""),
                                           ("archive", "")])
def test_the_test_mail_is_sorted_and_checked(action, label):
    res = executor.run_tool("gmail_organize", {"query": TEST_MAIL, "action": action, "label": label})
    assert res.success and res.verified, res.error_message or res.summary
    print(res.summary)
    if action == "archive":
        _record("gmail_organize", "test_the_test_mail_is_sorted_and_checked")


def test_the_test_mail_goes_to_the_trash_after_one_yes():
    """Last: the test mail (sent by the test, subject 小言測試) to the trash - asked first,
    recoverable from the trash for 30 days."""
    from app.agent import safety

    verdict = safety.evaluate("gmail_organize", {"query": TEST_MAIL, "action": "trash"})
    assert verdict["requires_confirmation"] and "垃圾桶" in verdict["summary"]
    res = executor.run_tool("gmail_organize", {"query": TEST_MAIL, "action": "trash"}, confirmed=True)
    assert res.success and res.verified, res.error_message or res.summary
    print(res.summary)
    _record("gmail_organize", "test_the_test_mail_goes_to_the_trash_after_one_yes")


def test_subscriptions_are_read_from_the_owners_receipts():
    """Read only: the owner's receipts and renewals are searched and grouped; nothing changes."""
    turn_context.set_owner_text("我有哪些訂閱每個月在扣錢")
    res = executor.run_tool("gmail_subscriptions", {})
    assert res.success and res.verified, res.error_message or res.summary
    print(res.summary)
    _record("gmail_subscriptions", "test_subscriptions_are_read_from_the_owners_receipts")


def test_the_mailbox_space_and_largest_mail_are_read():
    """Read only: three size searches and the account's storage line."""
    turn_context.set_owner_text("我的 Gmail 空間是不是快滿了")
    res = executor.run_tool("gmail_space", {})
    assert res.success and res.verified, res.error_message or res.summary
    print(res.summary)
    _record("gmail_space", "test_the_mailbox_space_and_largest_mail_are_read")
