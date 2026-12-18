"""「第三個是什麼」 was answered 「我停在「file_browse」這一步，還沒真的完成」.

Two defects in one reply, from a real conversation.

The follow-up did not resolve: file_browse.resolve_selection matched 第\d+個 only,
so 「第3個」 worked and 「第三個」 — which is how people say it — did not. understanding
already had a parser that handles both; the copy in file_browse was a second hand
doing the same job, worse.

And the raw tool name reached the user. task_graph.step_label promises "never the
internal action name" one line above a fallback that returns exactly that. Actions
are English identifiers, so an unmapped one is jargon by definition, and this
project's UI rules put technical names behind 「查看執行過程」.
"""

from __future__ import annotations

import pytest

from app.agent import task_graph, understanding
from app.agent.skills import file_browse

CANDIDATES = [
    {"name": "範例段102.pdf", "path": "/a"},
    {"name": "管理費表單.pdf", "path": "/b"},
    {"name": "合約.pdf", "path": "/c"},
]


@pytest.mark.parametrize("message, name", [
    ("第三個是什麼", "合約.pdf"),
    ("第3個", "合約.pdf"),
    ("第二個", "管理費表單.pdf"),
    ("3", "合約.pdf"),
    ("合約.pdf", "合約.pdf"),
])
def test_the_nth_one_resolves_however_it_is_written(message, name):
    assert file_browse.resolve_selection(message, CANDIDATES)["name"] == name


def test_out_of_range_picks_nothing():
    assert file_browse.resolve_selection("第十個", CANDIDATES) is None
    assert file_browse.resolve_selection("第三個", []) is None


def test_there_is_one_ordinal_parser():
    """The copy in file_browse matched digits only; this is the one that works."""
    assert understanding.parse_ordinal("第三個是什麼") == 3
    assert understanding.parse_ordinal("第3個") == 3
    assert understanding.parse_ordinal("沒有序數") is None


@pytest.mark.parametrize("action", ["file_browse", "research", "publish"])
def test_a_known_step_is_named_in_words(action):
    label = task_graph.step_label({"action": action})
    assert label
    assert action not in label


def test_an_unknown_step_is_never_shown_as_its_identifier():
    """The fallback used to be the identifier itself, which is what leaked."""
    assert task_graph.step_label({"action": "some_new_internal_action"}) == "這件事"
    assert task_graph.step_label({}) == "這件事"
    assert task_graph.step_label(None) == "這件事"
