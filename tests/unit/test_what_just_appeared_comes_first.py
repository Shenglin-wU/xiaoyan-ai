"""What the last action opened is what the model needs to see first.

In page order YouTube Studio's upload window came after 20 header buttons and the
cap cut it off, so 「選取檔案」 never reached the model.
"""

from __future__ import annotations

from app.browser import browser_accessibility_reader as acc
from app.browser import page_accessibility_service as pas


def test_new_controls_go_first_under_the_cap():
    header = [{"ref": f"h{i}", "role": "button", "name": f"按鈕{i}"} for i in range(25)]
    dialog = [{"ref": "d1", "role": "button", "name": "選取檔案"}]
    groups, _ = pas.group_elements(header + dialog, first={("button", "選取檔案")})
    assert groups["primary_actions"][0]["name"] == "選取檔案"
    plain, _ = pas.group_elements(header + dialog)
    assert all(e["name"] != "選取檔案" for e in plain["primary_actions"])   # the old cut


def test_the_reader_names_what_appeared(monkeypatch):
    page = [{"ref": f"h{i}", "role": "button", "name": f"按鈕{i}"} for i in range(10)]
    reads = iter([page, page + [{"ref": "d1", "role": "button", "name": "選取檔案"},
                                {"ref": "d2", "role": "text", "name": "》。"}]])
    monkeypatch.setattr(acc.uia, "page_elements_for_window",
                        lambda handle: {"available": True, "elements": next(reads)})
    acc._LAST_SEEN.pop("w1", None)
    assert acc.read_page("w1")["just_appeared"] == []          # first look: nothing "new"
    second = acc.read_page("w1")
    assert second["just_appeared"] == ["選取檔案"]               # punctuation is not named
    assert second["groups"]["primary_actions"][0]["name"] == "選取檔案"
