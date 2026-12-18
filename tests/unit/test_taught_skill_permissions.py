"""A taught skill needs the permissions its own description implies.

Permissions were copied from the nearest catalogue entry, which is chosen by wording
similarity. 「每天把我桌面上的截圖依日期分到資料夾，並刪掉超過三十天的」 matched
schedule_manager on the word 每天 alone and came out with routine_memory and no file
access — a skill that cannot touch a file, for a task that is entirely about files.
"""

from __future__ import annotations

from app.skills import catalog


def test_a_file_task_gets_file_permissions():
    perms = catalog.infer_permissions(
        "每天把我桌面上的截圖依日期分到資料夾，並刪掉超過三十天的")
    assert "file_read" in perms and "file_write" in perms
    assert "routine_memory" in perms, "每天 still means a routine"


def test_a_writing_task_does_not_get_file_access():
    """整理 is not a file cue: 「整理成三段」 is organising text."""
    perms = catalog.infer_permissions("把我講的看屋心得整理成優點缺點三段")
    assert perms == ["content_write"], perms


def test_writing_a_file_implies_being_able_to_look_first():
    perms = catalog.infer_permissions("幫我把下載的檔案搬到桌面")
    assert "file_read" in perms and "file_write" in perms


def test_the_description_wins_over_the_nearest_catalogue_entry():
    """Union looked safer and was not: it added web_research and routine_memory to a
    task that needed neither."""
    import shutil

    draft = catalog.generate_candidate(
        prompt="把我講的看屋心得整理成優點缺點三段", name="屋況速記")
    try:
        assert draft["skill"]["permissions"] == ["content_write"]
    finally:
        shutil.rmtree(draft["candidate_dir"], ignore_errors=True)


def test_a_description_that_says_nothing_falls_back_to_the_catalogue():
    import shutil

    draft = catalog.generate_candidate(prompt="幫我做個東西", name="含糊")
    try:
        assert draft["skill"]["permissions"], "an empty inference must not strip it bare"
    finally:
        shutil.rmtree(draft["candidate_dir"], ignore_errors=True)


def test_a_taught_skill_keeps_the_phrase_that_summons_it():
    """The trigger used to be deleted by the name extractor: 「以後我說『屋況速記』」 was
    stored as 「以後我說『 』」, so the instruction told the model to wait for an empty
    phrase, and no triggers were recorded at all. Recall scored 2 on incidental word
    overlap instead of 14 on the phrase the user actually chose."""
    from app.agent.skills import teach_skill
    from app.skills import catalog, runtime

    taught = teach_skill.parse_teach(
        "我教你一個新技能：以後我說「屋況速記」，你就把看房重點整理成三段——地點、優點、疑慮。")
    assert taught["trigger"] == "屋況速記"
    assert "屋況速記" in taught["definition"], "the trigger must survive in the instruction"
    assert "、" in taught["definition"], "sentence punctuation is part of what was taught"

    cand = catalog.generate_candidate(prompt=taught["definition"], name=taught["name"],
                                      triggers=[taught["trigger"], taught["name"]])
    skill = cand["skill"]
    try:
        assert skill["triggers"] == ["屋況速記"]
        assert runtime._score("屋況速記 今天看了兩間", skill) >= 10
        assert runtime._score("幫我查一下天氣", skill) == 0
    finally:
        import shutil
        shutil.rmtree(cand["candidate_dir"], ignore_errors=True)


def test_a_bare_name_still_asks_what_to_teach():
    """Keeping punctuation must not turn leftovers into a definition: 「叫神秘技能」 has
    no content, and the name must not be read back as its own instruction."""
    from app.agent.skills import teach_skill

    for message in ("教你一個技能，叫神秘技能", "教你一個技能，叫做早報", "教你一個技能"):
        assert teach_skill.parse_teach(message)["definition"] == "", message
