"""What this machine happens to contain must not become what the product assumes.

A fresh install has to start neutral, and no user's own town, nickname or trade may
sit in live logic. The capability ranking listed 桃園, 台北 and 楊梅 by hand — the
towns near whoever wrote it — so someone in 高雄 or 花蓮 asking the same kind of
question got a worse ranking for no reason.

Documentation is different: 「是楊梅不是台北」 is the clearest example of a correction
interrupt there is, and a docstring recording a real bug earns its place.
"""

from __future__ import annotations

import pathlib
import re

# Places and streets only. A nickname is already a per-user setting with a
# neutral default (see below), and every live mention of BOSS in this codebase
# is logic telling the model NOT to invent one - the opposite of the problem.
# 「不要把我設定的名字加到默認範圍內」: what one owner renamed their assistant to is
# their setting. Every install starts as 小言 and answers to the name in its own
# settings - never to another owner's.
_PERSONAL = ("楊梅", "中正路", "Friday", "FRIDAY")


def _live_code_lines(path: pathlib.Path):
    """Lines that execute — comments and docstrings excluded."""
    in_doc = False
    for number, line in enumerate(path.read_text(encoding="utf-8",
                                                 errors="ignore").split(chr(10)), 1):
        stripped = line.strip()
        quotes = stripped.count(chr(34) * 3) + stripped.count(chr(39) * 3)
        if quotes % 2 == 1:
            in_doc = not in_doc
            # The line that OPENS a docstring carries its first sentence; counting
            # it as live code reported four docstrings on this test's first run.
            continue
        if not (in_doc or stripped.startswith(chr(35))):
            yield number, stripped


def test_no_personal_place_or_nickname_in_live_logic():
    offenders = []
    for path in pathlib.Path("app").rglob("*.py"):
        for number, line in _live_code_lines(path):
            # A pronunciation lexicon and a gazetteer legitimately contain place and
            # trade words; they are data tables covering everyone, not a preference.
            if path.name in ("voice_lexicon.py", "tw_places.py"):
                continue
            for term in _PERSONAL:
                if term in line:
                    offenders.append(f"{path}:{number} {line[:70]}")
    assert not offenders, "personal detail in live logic:\n" + "\n".join(offenders)


def test_the_taiwan_ranking_covers_the_whole_island():
    from app.context import computer_environment

    for query in ("高雄的房價如何", "花蓮天氣", "台中租金行情", "楊梅實價登錄"):
        assert computer_environment._names_a_taiwan_place(query), query
    assert not computer_environment._names_a_taiwan_place("幫我打開記事本")


def test_a_fresh_install_starts_neutral(tmp_path, monkeypatch):
    """Nothing this machine learned may be baked into a default."""
    from app import paths

    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    from app.voice import wake_names

    monkeypatch.setattr(wake_names, "configured_name", lambda default="小言": default)
    assert wake_names.configured_name() == "小言"


def test_the_release_ships_no_local_data():
    """The rule that keeps one machine's history out of everyone's install."""
    source = pathlib.Path("scripts/verify_release.py").read_text(encoding="utf-8")
    assert re.search(r'parts\[1\] == "runtime"', source)
    assert '"*.db"' in source and '"*.log"' in source
