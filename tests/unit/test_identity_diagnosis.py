"""What the account check records about WHO the page says acts - counts and kinds only (2026-12-05).

The live /me read (code 87af7c06) found a complete census, no composer entry, no main heading and
two controls naming a posting identity - and nothing said what those two were. The check now also
records, without a single name or address:

* what kind of address /me ended on (numeric id, username, a sign-in page...);
* each identity control's role and use (comment / post / current / acting), whether the phrase is
  its whole name, whether it offers a switch, how many distinct names they give and how many equal
  the one confirmed account;
* composer entries that name nobody, and controls that offer to switch who acts.

None of it decides anything: the account is still confirmed only as before.

Pages are built as Chrome reports them through UIA and read through the real census. Made-up
names only; nothing on this computer is opened or read, no model is called.
"""

from __future__ import annotations

import json

import pytest

from app.social import recognize
from app.tools import social
from tests.unit.test_profile_composer_whole_page import APPROVED, OTHER, _button, _check, _clean  # noqa: F401
from tests.unit.test_profile_main_heading import _El

_DIAG = ("me_address", "me_address_names_one_account", "identity_control_roles", "identity_control_uses",
         "identity_controls_whole_name", "identity_controls_offer_switch", "identity_control_names",
         "identity_controls_match_approved", "bare_composer_entries", "switch_controls")


def _comment_box(name, rid):
    return _El(50004, f"以{name}的身分留言", top=1500, rid=rid, offscreen=True)


# 1. the two controls of the live read, as comment boxes: recorded, and decide nothing
def test_comment_boxes_are_recorded_as_comment_identities_and_confirm_nothing(monkeypatch):
    out, check = _check(monkeypatch, _comment_box(APPROVED, 30), _comment_box(APPROVED, 31))
    assert check["posting_identities"] == 2 and check["composer_entries"] == 0
    assert check["identity_control_roles"] == {"edit": 2}
    assert check["identity_control_uses"] == {"comment": 2}
    assert check["identity_controls_whole_name"] == 2 and check["identity_control_names"] == 1
    assert check["identity_controls_match_approved"] == 2 and check["identity_controls_offer_switch"] == 0
    assert out["status"] != "ok"                                     # an identity control is never proof
    assert check.get("basis") != "profile_composer"


# 2. a Page identity and a switch are told apart from a comment box
def test_an_acting_page_identity_and_a_switch_are_classified(monkeypatch):
    out, check = _check(monkeypatch, _button(f"以{OTHER}身分", rid=40),
                        _button(f"切換為{OTHER}", rid=41), _comment_box(APPROVED, 42),
                        _El(50020, f"今天以{OTHER}身分發佈了一則公告給大家看看", top=900, rid=43))
    assert check["identity_control_uses"] == {"acting": 1, "comment": 1, "post": 1}
    assert check["identity_control_roles"] == {"button": 1, "edit": 1, "text": 1}
    assert check["identity_controls_whole_name"] == 2                # the sentence in a post is not whole
    assert check["identity_control_names"] == 2 and check["identity_controls_match_approved"] == 1
    assert check["switch_controls"] == 1
    assert out["status"] != "ok"


# 3. where /me ended: a kind, never the address
@pytest.mark.parametrize("address, kind, names_one", [
    ("https://www.facebook.com/profile.php?id=100012345", "numeric_id", True),
    ("https://www.facebook.com/someone.name.9", "username", True),
    ("https://www.facebook.com/people/Some-One/100012345/", "people_numeric_id", True),
    ("https://www.facebook.com/me", "stayed_me", False),
    ("https://www.facebook.com/login/?next=%2Fme", "sign_in_or_check", False),
    ("https://www.facebook.com/checkpoint/1500000000000001/", "sign_in_or_check", False),
    ("https://www.facebook.com/", "root", False),
    ("https://www.facebook.com/groups/abcdefg", "other_section", False),
    ("https://www.facebook.com/profile.php", "profile_php_without_id", False),
    ("https://example.com/me", "not_facebook", False),
])
def test_where_me_ended_is_recorded_as_a_kind(monkeypatch, address, kind, names_one):
    _, check = _check(monkeypatch, address=address)
    assert check["me_address"] == kind and check["me_address_names_one_account"] is names_one


def test_without_the_tasks_own_window_the_address_is_not_read(monkeypatch):
    _, check = _check(monkeypatch, work_tab=False)
    assert check["me_address"] == "no_work_window"


# 4. no name, no address in what is recorded
def test_the_diagnosis_holds_no_name_and_no_address(monkeypatch):
    _, check = _check(monkeypatch, _comment_box(APPROVED, 50), _button(f"以{OTHER}身分", rid=51),
                      address="https://www.facebook.com/profile.php?id=100012345")
    blob = json.dumps({k: check[k] for k in _DIAG}, ensure_ascii=False)
    assert APPROVED not in blob and OTHER not in blob and "100012345" not in blob and "facebook.com" not in blob
    assert all(k in social._CHECK_KEYS for k in _DIAG)


# 5. a composer that names nobody is counted, and still names nobody
def test_a_composer_entry_naming_nobody_is_counted_not_taken(monkeypatch):
    out, check = _check(monkeypatch, _button("在想些什麼？", rid=60))
    assert check["bare_composer_entries"] == 1 and check["composer_entries"] == 0
    assert out["status"] != "ok"


# 6. a username address plus matching comment boxes still confirm nothing on their own
def test_address_and_identity_controls_together_are_not_proof(monkeypatch):
    out, check = _check(monkeypatch, _comment_box(APPROVED, 70),
                        address="https://www.facebook.com/someone.name.9")
    assert check["me_address_names_one_account"] is True and check["identity_controls_match_approved"] == 1
    # Not proof: they are OFFERED for the owner to confirm once (2026-12-05), never taken as ok.
    assert out["status"] == "seen" and check["reason"] == "confirmed_without_profile"


# 7. two confirmed accounts: no count against 「the」 approved one
def test_with_two_confirmed_accounts_no_match_is_counted(monkeypatch):
    from app.safety import action_authorization as aa

    monkeypatch.setattr(aa, "confirmed", lambda p: [{"name": APPROVED, "kind": "person"},
                                                    {"name": OTHER, "kind": "person"}])
    _, check = _check(monkeypatch, _comment_box(APPROVED, 80))
    assert check["identity_controls_match_approved"] == "no_single_confirmed"


# 8. a diagnosis that fails never changes or breaks the check
def test_a_failing_diagnosis_leaves_the_check_as_it_was(monkeypatch):
    monkeypatch.setattr(social, "_me_address_class", lambda: 1 / 0)
    out, check = _check(monkeypatch, _button(f"{APPROVED}，在想些什麼？", rid=90))
    assert check["identity_diagnosis"] == "unavailable"
    assert out["status"] == "ok" and check["basis"] == "profile_composer"


# 9. the old name list is exactly the names of the classified controls
def test_posting_identity_names_is_unchanged():
    els = [{"role": "edit", "name": f"以{APPROVED}的身分留言"}, {"role": "button", "name": f"以{OTHER}身分"},
           {"role": "text", "name": "目前身分：小店"}, {"role": "link", "name": "首頁"}]
    assert recognize.posting_identity_names(els) == [APPROVED, OTHER, "小店"]
    assert [c["use"] for c in recognize.posting_identity_controls(els)] == ["comment", "acting", "current"]
