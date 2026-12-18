"""A Page name is read whole however long it is, and a platform word inside it is part of the
name (found 2026-12-13: 「示範-E1_ig_avatar_owner_confirmed」, 31 characters, was not read as
a name and its 「ig」 became an Instagram destination; a 34-character name was asked again)."""

from __future__ import annotations

import pytest

from app.assignments import intent


@pytest.mark.parametrize("name", [
    "示範-E2_confirmed_then_other_account",
    "範例房屋某某店｜在地好宅・買屋賣屋・租屋諮詢專頁",
    "好宅日常",
])
def test_a_long_page_name_is_read_whole(name):
    got = intent.destinations(f"幫我經營 FB 粉專「{name}」，每天早上九點發一篇看屋小技巧")
    assert got == [{"platform": "facebook", "kind": "page", "account": name}]


@pytest.mark.parametrize("name", ["示範-E1_ig_avatar", "我的 IG 小幫手", "脆皮雞排日記", "threads 收藏家"])
def test_a_platform_word_inside_the_name_is_not_a_destination(name):
    got = intent.destinations(f"幫我經營 FB 粉專「{name}」，每天發一篇")
    assert [d["platform"] for d in got] == ["facebook"] and got[0]["account"] == name


def test_two_named_destinations_are_still_both_read():
    got = intent.destinations("幫我經營 FB 粉專「好宅日常」和 IG「haozhai.daily」，每天發一篇")
    assert [(d["platform"], d["account"]) for d in got] == [("facebook", "好宅日常"),
                                                             ("instagram", "haozhai.daily")]
