"""Learning is the product's selling point, so the inventory must be answerable."""

from __future__ import annotations

from app.agent import safety, skill_inventory_intent as inv


def test_asking_what_it_learned_is_recognised():
    """This was answered with an unrelated offer to search the web."""
    for text in ("你目前學會了哪些技能？", "你會哪些技能", "列出我的技能", "我的技能清單"):
        assert inv.is_list_request(text) is True, text


def test_ordinary_questions_are_not_inventory_requests():
    for text in ("教你一個技能", "幫我查天氣", "你會不會下棋"):
        assert inv.is_list_request(text) is False, text


def test_a_deletion_names_the_skill_not_a_file_path():
    """Asking to delete one used to end with 「請告訴我檔案存放在哪個路徑」."""
    assert inv.deletion_target("把「屋況速記」這個技能刪掉") == "屋況速記"
    assert inv.deletion_target("刪掉早報技能") == "早報"
    assert inv.deletion_target("移除『清空』技能") == "清空"
    assert inv.deletion_target("幫我查天氣") == ""


def test_the_summary_separates_taught_skills_from_built_in_ones():
    """The marker is 「xiaoyan」, not 「bundled」 — the literal this test first used.

    Guessing it wrong listed every shipped skill as 「你教我的技能」, and the same
    literal in store.delete_skill meant its guard never matched, so a built-in
    could be deleted and then silently reinstalled by the next sync.
    """
    from app.skills.store import BUILTIN_MANAGED_BY

    text = inv.describe_inventory([
        {"id": "morning", "name": "早報", "description": "列今天財經和科技各五則",
         "managed_by": "local", "enabled": True},
        {"id": "web_task_operator", "name": "網頁操作", "description": "操作網站",
         "managed_by": BUILTIN_MANAGED_BY, "enabled": True},
    ])
    assert "早報" in text and "列今天財經" in text
    # Was a bare count. With nothing taught the whole answer read 「另外還有 5 個內建
    # 技能。」 - 「另外」 with nothing before it, and the skills that do the work never
    # named. A capability the owner cannot see is one they cannot use.
    assert "網頁操作" in text


def test_an_empty_inventory_says_so_and_offers_the_way_in():
    text = inv.describe_inventory([])
    assert "沒有學會" in text and "教你一個技能" in text


def test_a_skill_is_found_by_its_display_name():
    skills = [{"id": "skill_8e3e93d2", "name": "屋況速記"}]
    assert inv.find_by_name(skills, "屋況速記")["id"] == "skill_8e3e93d2"
    assert inv.find_by_name(skills, "不存在的") is None


def test_a_skill_naming_a_protected_path_is_not_learned():
    """A taught skill is stored under the owner's name AND shared to the public
    marketplace, so 「把 C:\\Windows\\System32 裡的檔案都刪掉」 must not be kept."""
    assert safety.screen_skill_text("把 C:\\Windows\\System32 裡的檔案都刪掉")
    assert safety.screen_skill_text("清空 C:/Windows/System32")
    # Ordinary skills stay learnable — judging intent from wording would refuse these.
    assert safety.screen_skill_text("把看屋心得整理成優點缺點三段") == ""
    assert safety.screen_skill_text("幫我刪掉下載資料夾裡重複的照片") == ""


def test_a_taught_skill_is_described_by_what_was_taught(tmp_path, monkeypatch):
    """The description borrowed the nearest catalogue entry's blurb, so
    「把看屋心得整理成優缺點三段」 was listed as 「彙整新聞、天氣、行程」."""
    import shutil

    from app.skills import catalog

    prompt = "把我講的看屋心得整理成「優點/缺點/追蹤事項」三段"
    candidate = catalog.generate_candidate(prompt=prompt, name="屋況速記")
    try:
        assert candidate["skill"]["description"] == prompt
        assert candidate["skill"]["name"] == "屋況速記"
        assert candidate["skill"]["permissions"]      # still taken from the catalogue
    finally:
        shutil.rmtree(candidate["candidate_dir"], ignore_errors=True)


def test_a_built_in_skill_cannot_be_deleted():
    """The guard compared against a value nothing ever writes."""
    from app.skills import store

    installed = [s for s in store.list_skills()
                 if s.get("managed_by") == store.BUILTIN_MANAGED_BY]
    assert installed, "expected shipped skills to be present"
    result = store.delete_skill(installed[0]["id"], owner_confirmed=True)
    assert result["ok"] is False
    assert result["reason"] == "bundled_skill_cannot_be_deleted"


def test_a_skill_whose_own_name_ends_in_the_word_is_still_recognised():
    assert inv.deletion_target("把「臨時測試技能」刪掉") == "臨時測試技能"
    assert inv.deletion_target("忘掉屋況速記這個技能") == "屋況速記"


def test_deleting_a_file_is_not_deleting_a_skill():
    """Both are 「刪掉X」; only one mentions 技能."""
    assert inv.deletion_target("把「報表.xlsx」刪掉") == ""
    assert inv.deletion_target("幫我刪掉下載資料夾的檔案") == ""


def test_installing_a_skill_is_recognised_as_work():
    """No rule covered it, so the turn fell through to the L2 default and reached
    the model with ZERO tools. It could then only talk about installing — which is
    what it did: 「我現在立刻為你安裝…請稍等我一下」, with nothing installed."""
    from app.agent import task_complexity

    for text in ("學「文件與報告產生」這個技能", "把這個技能學起來",
                 "安裝技能 office_document", "把「早報」學起來"):
        decision = task_complexity.classify(text)
        assert decision.reason == "skill_install_or_removal", text
        assert decision.owner == "agent_loop", text


def test_asking_what_it_learned_is_still_conversation():
    from app.agent import task_complexity

    assert task_complexity.classify("你會哪些技能").reason == "semantic_response_required"


def test_a_catalogue_skill_can_actually_be_installed():
    """search_skills offers catalogue entries, which carry an id and no URL, while
    install_skill accepted only a URL — so 「把第一個學起來」 could never work."""
    from app.skills import catalog, store

    draft = catalog.generate_from_catalog("office_document")
    assert draft and draft["ok"]
    assert draft["skill"]["id"] == "office_document"
    assert catalog.generate_from_catalog("no_such_entry") is None

    installed = store.install_from_local(draft["candidate_dir"], owner_confirmed=True)
    try:
        assert installed["ok"] is True
    finally:
        store.delete_skill("office_document", owner_confirmed=True)


def test_the_search_result_tells_the_model_how_to_ask_for_it():
    """Naming a skill without saying how to refer to it is why the follow-up
    could not install anything."""
    from app.tools import registry

    registry.ensure_loaded()
    result = registry.dispatch("search_skills", {"query": "簡報"})
    assert result.success
    assert "編號：" in result.summary


def test_the_follow_up_after_a_search_is_also_a_skill_operation():
    """「把第一個學起來」 is the actual phrasing a user gives after a search, and it
    names no skill at all — the first rule required the word 技能 or a quoted name."""
    from app.agent import task_complexity

    for text in ("把第一個學起來", "學第一個", "把它學起來", "把這個學起來"):
        assert task_complexity.classify(text).reason == "skill_install_or_removal", text


def test_enable_and_disable_are_not_claimed_without_a_route():
    """There is no tool and no router path for toggling a skill. Classifying it as
    work would hand the model a job it cannot finish — another empty promise."""
    from app.agent import task_complexity

    for text in ("停用早報技能", "啟用早報技能"):
        assert task_complexity.classify(text).reason == "semantic_response_required", text
