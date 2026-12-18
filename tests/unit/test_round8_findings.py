"""Round 8 (live): 「還是算了，全部復原」 was taken as 「stop」 and nothing was put back;
a folder sorted by type moved twelve files one call at a time without a question.
"""

from __future__ import annotations

from app.agent import interrupt_intent, safety


def test_giving_up_and_asking_to_undo_is_an_undo_not_a_stop():
    assert interrupt_intent.classify("算了").get("kind") == interrupt_intent.CANCEL
    for text in ("還是算了，全部復原", "算了，幫我改回來", "算了算了，放回原本的位置"):
        assert interrupt_intent.classify(text).get("kind") != interrupt_intent.CANCEL, text


def test_the_question_for_a_batch_says_how_many_and_where():
    from app.agent import confirmation_summary

    moves = [{"src": f"C:\\d\\{n}", "dst": f"C:\\d\\{n.split('.')[1].upper()}\\{n}"}
             for n in ("a.jpg", "b.jpg", "c.pdf", "d.txt")]
    text = confirmation_summary.prompt([{"name": "file_move_many", "arguments": {"moves": moves},
                                         "description": "一次搬移多個檔案（例如依類型分資料夾）。"}])
    assert "4 個檔案 → JPG、PDF、TXT" in text, text


def test_a_batch_of_moves_counts_as_bulk():
    moves = [{"src": f"C:/w/{i}.txt", "dst": f"C:/w/t/{i}.txt"} for i in range(12)]
    verdict = safety.evaluate("file_move_many", {"moves": moves})
    assert verdict["requires_confirmation"]
    assert not safety.evaluate("file_move_many", {"moves": moves[:3]})["requires_confirmation"]
