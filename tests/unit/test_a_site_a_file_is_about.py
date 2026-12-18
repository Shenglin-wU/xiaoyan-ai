"""Installed log, 2026-11-10: 「你可以幫我把實價登錄做成PPT嗎」 and 「你剛剛查的實價登錄
幫我做成」 each ran the official real-price query for 90 seconds and made no file.

The site was what the file is ABOUT (the numbers were already in the conversation), and
the second sentence had lost its 「PPT」 to a cut in the speech."""

from __future__ import annotations

import pytest

from app.agent import claim_gate, target_resolver, vague_request


@pytest.mark.parametrize("text", [
    "你可以幫我把實價登錄做成PPT嗎",
    "你剛剛查的實價登錄幫我做成簡報",
    "把民生街的實價登錄資料做成 Excel",
    "剛才查到的實價登錄做成一份 PDF",
])
def test_a_site_a_file_is_about_is_not_somewhere_to_go(text):
    found = target_resolver.resolve(text)
    assert not found.get("target_url"), found
    assert found.get("task_type") != "real_price_query"


@pytest.mark.parametrize("text", [
    "幫我查民生街的實價登錄",
    "幫我去民生街附近的實價登錄，我只要電梯大樓",
    "打開實價登錄查楊梅區民生街",
])
def test_a_lookup_still_goes_to_the_site(text):
    found = target_resolver.resolve(text)
    assert found.get("task_type") == "real_price_query" and found.get("target_url")


def test_a_lookup_that_must_become_a_file_is_not_the_fixed_query_alone():
    assert claim_gate.skill_may_claim("real_price_query", "幫我查民生街的實價登錄") is True
    assert claim_gate.skill_may_claim("real_price_query", "幫我查民生街的實價登錄，做成 PPT") is False


@pytest.mark.parametrize("text,cut", [
    ("你剛剛查的實價登錄幫我做成", True),
    ("幫我去民生街附近的實價登錄，我只", True),
    ("把這份報告翻成", True),
    ("幫我把這份報告翻成英文", False),
    ("你剛剛查的實價登錄幫我做成PPT", False),
    ("這樣就完成", False),
    ("我也", False),
])
def test_speech_cut_mid_clause_is_asked_about(text, cut):
    assert bool(vague_request.unfinished(text)) is cut
