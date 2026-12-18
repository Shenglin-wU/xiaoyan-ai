"""learned_review through the executor, on the real stores: what was learned in each place
is listed in one answer with how to take it back, and forgetting one thing removes it
from the store that owns it (read back)."""

from __future__ import annotations

from app.agent import executor, lessons, safety, work_notes
from app.db import database
from app.tools import manifest
from app.voice import learned_words, voice_lexicon


def _fresh() -> None:
    database.init_db()
    for m in database.list_user_memories():
        database.delete_user_memory(int(m["id"]), record=False)
    work_notes._save([])
    database.set_setting("persona_preference", {})


def test_what_was_learned_is_listed_and_taken_back(monkeypatch):
    _fresh()
    empty = executor.run_tool("learned_review", {})
    assert empty.success and "還沒有學到" in empty.summary

    # Learned in the places that own each kind.
    assert lessons.store("使用者說三點沒講上下午時，指的是下午三點")
    assert lessons.store("寫信給長輩時不要用網路用語")
    database.upsert_user_memory("preference", "rule:以後檔名加日期", "以後檔名前面加日期", source="stated")
    database.upsert_user_memory("fact", "kid", "女兒 2026 年讀國一", source="inferred", confidence=0.5)
    learned_words.learn("開架", "開價")
    log = [{"tool": "browser_navigate", "ok": True, "what": "打開 forms.new", "host": "docs.google.com"},
           {"tool": "browser_type", "ok": True, "what": "填「表單標題」", "host": "docs.google.com"},
           {"tool": "browser_click", "ok": True, "what": "按「新增問題」", "host": "docs.google.com"}]
    assert work_notes.remember("幫我建立中秋烤肉報名的 Google 表單", log, rounds=19)
    stuck = [{"tool": "browser_click", "ok": False, "what": "按「發佈」", "error": "target_not_found",
              "host": "www.threads.com"}]
    assert work_notes.remember_setback("幫我在脆發一篇房地產新聞", stuck, ended="部分完成", rounds=9)
    database.set_setting("persona_preference", {"directness": "direct"})

    listed = executor.run_tool("learned_review", {"action": "list"})
    assert listed.success and listed.verified
    text = listed.summary
    for expected in ("下午三點", "網路用語", "以後檔名前面加日期", "「開價」（之前聽成「開架」）",
                     "中秋烤肉報名", "19 輪", "脆發一篇房地產新聞", "target_not_found",
                     "直接講重點", "女兒 2026 年讀國一", "可能不準"):
        assert expected in text, expected
    assert text.count("要拿掉：") >= 6                 # every kind says how to undo it
    assert listed.data["answer_ready"] and listed.data["learned"]["lessons"] == 2

    # Looking and forgetting are 小言's own stores: neither asks.
    assert not safety.evaluate("learned_review", {"action": "list"})["requires_confirmation"]
    assert not safety.evaluate("learned_review", {"action": "forget", "kind": "work_note",
                                                  "match": "刪除"})["requires_confirmation"]

    gone = executor.run_tool("learned_review", {"action": "forget", "kind": "lesson", "match": "網路用語"})
    assert gone.success and gone.verified, gone.summary
    assert [m["value"] for m in lessons.listing()] == ["使用者說三點沒講上下午時，指的是下午三點"]

    word = executor.run_tool("learned_review", {"action": "forget", "kind": "heard_word", "match": "開價"})
    assert word.success and learned_words.listing() == []
    assert "開價" not in voice_lexicon.stt_entity_prompt_snippet()

    note = executor.run_tool("learned_review", {"action": "forget", "kind": "work_note", "match": "烤肉"})
    assert note.success and [n["request"] for n in work_notes.listing()] == ["幫我在脆發一篇房地產新聞"]

    tone = executor.run_tool("learned_review", {"action": "forget", "kind": "tone"})
    assert tone.success and database.get_setting("persona_preference", None) == {}

    missing = executor.run_tool("learned_review", {"action": "forget", "kind": "lesson", "match": "沒有這條"})
    assert not missing.success and missing.error_type == "not_found"

    after = executor.run_tool("learned_review", {})
    assert "網路用語" not in after.summary and "開架" not in after.summary and "烤肉" not in after.summary
    assert "下午三點" in after.summary and "以後檔名前面加日期" in after.summary

    manifest.record([{"tool_name": "learned_review",
                      "test_name": "test_what_was_learned_is_listed_and_taken_back", "passed": True}])
    _fresh()
