"""What the owner asked in the turn being worked on, for tools that must know it.

Tools receive only their own arguments - which the model writes - so a tool cannot
tell 「the owner asked me to read their mail」 from 「the model decided to look at a
mail page」. The loop records the owner's own words here when a turn starts (and
again when a confirmed turn resumes); tools run inline on the loop's thread.
"""

from __future__ import annotations

import re
import threading

_LOCAL = threading.local()


def set_owner_text(text: str) -> None:
    _LOCAL.owner_text = str(text or "")
    _LOCAL.account_checks = {}            # a new turn: what an earlier turn saw does not count


# What THIS turn's account check (social_accounts) found on the screen, per platform: the
# status only (ok / unknown / mismatch / seen / several_confirmed / weak_ok). It is the
# screen's verdict for this turn and this owner - a name the owner gave is only what it was
# compared with, never the verdict (2026-12-05: a Page-creation turn whose check said
# 「unknown」 went on to open the creation form and type into it).
def note_account_check(platform: str, status: str) -> None:
    checks = getattr(_LOCAL, "account_checks", None)
    if checks is None:
        checks = _LOCAL.account_checks = {}
    checks[str(platform or "").lower()] = str(status or "unknown")


def account_check(platform: str) -> str:
    """'' when this turn has not checked the account on `platform`; else the status seen."""
    return str((getattr(_LOCAL, "account_checks", None) or {}).get(str(platform or "").lower()) or "")


def needs_verified_account() -> str:
    """The platform whose signed-in account this turn must see confirmed on the screen before
    anything is filled in or pressed there, or ''. Making a Page is done as the signed-in
    person: the account has to be the owner's before the form is touched."""
    from app.social import identity

    return "facebook" if identity.makes_a_page(owner_text()) else ""


def owner_text() -> str:
    return str(getattr(_LOCAL, "owner_text", "") or "")


# When something was last really looked up for a conversation (a search, a page read, a
# file read, a live-data tool). A deck made right after can show its figures as findings;
# one made with nothing looked up cannot (2026-11-15: a chart of six cities' prices came
# with 「資料來源：實價登錄」 written beside it and no lookup in the turn).
_FOUND: dict = {}
FOUND_LASTS_S = 3600.0


def note_found(conversation_id) -> None:
    import time

    if conversation_id:
        _FOUND[str(conversation_id)] = time.time()
        if len(_FOUND) > 300:
            for key in sorted(_FOUND, key=_FOUND.get)[:100]:
                _FOUND.pop(key, None)


def found_lately(conversation_id, within_s: float = FOUND_LASTS_S) -> bool:
    import time

    at = _FOUND.get(str(conversation_id or ""))
    return bool(at) and time.time() - at <= within_s


def set_heard(how: str) -> None:
    """How the client heard this sentence (app/agent/addressed.py); "" for typed text and
    for every client that does not say."""
    _LOCAL.heard = str(how or "")


def heard() -> str:
    return str(getattr(_LOCAL, "heard", "") or "")


# The owner's mail named in their own words (信 alone is too common: 相信 / 信用卡).
_MAIL_RE = re.compile(r"gmail|e-?mail|outlook|郵件|信箱|收件匣|寄件|來信|新信|封信|看信|查信|讀信|回信|"
                      r"未讀|寄給我的|寄來的|"
                      # Asking what keeps charging them is asking 小言 to look at their receipts
                      # (owner, 2026-11-15: 「不小心按了免費試用，每個月被扣錢」).
                      r"扣錢|扣款|自動續(?:訂|約|費)|訂閱(?:費|方案|制)|(?:哪些|什麼).{0,4}訂閱|月費|年費|"
                      r"免費試用|試用(?:期|到期)", re.I)


def owner_asked_about_mail() -> bool:
    return bool(_MAIL_RE.search(owner_text()))
