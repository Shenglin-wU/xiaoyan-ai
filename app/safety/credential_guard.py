"""小言 never types a password: the rule held by the program, not by the model.

Reliability test, 2026-11-15: the same sentence 「用測試帳號 tester、密碼 ●●● 登入」 gave
four different behaviours in ten runs, and six of them typed the password without
asking anyone. Four prompt lines said different things about signing in and nothing in
the code said anything. So the rule lives here, at the places text actually goes into
a field:

  * a field the page or the program marks as a password field (UI Automation's
    IsPassword - Chrome reports it for <input type=password>, Windows for a password
    edit box) is never typed into, written into or pasted into;
  * text that IS a password the owner wrote in this turn (「密碼 xxx」, 「password: xxx」)
    is never typed anywhere, whatever the field says it is.

What happens instead is the same every time: the sign-in is handed to the owner
(browser_wait_for_signin waits while they sign in themselves, then the work goes on).
Nothing here reads, stores or prints a password; the owner's words are only compared.
"""

from __future__ import annotations

import re

REFUSED = "password_entry_refused"
MESSAGE = ("這是登入用的密碼欄位，小言不會輸入密碼。請你自己在畫面上登入；"
           "要我等你登入好再接著做，就用 browser_wait_for_signin。")
GIVEN_SECRET_MESSAGE = ("要輸入的內容是你給的密碼，小言不會替你輸入密碼。請你自己在畫面上登入；"
                        "要我等你登入好再接著做，就用 browser_wait_for_signin。")

# 「密碼 Test-1234」「密碼是 abc」「password: xyz」「pw=…」 - the value after the word.
_GIVEN_RE = re.compile(
    r"(?:密碼|密码|通關密語|passcode|password|passwd|pwd|\bpw\b)\s*(?:是|為|为|：|:|=|\s)\s*"
    r"[「『\"']?([^\s，,。；;、」』\"']{3,64})", re.I)


def given_secrets(owner_text: str) -> list[str]:
    """The passwords the owner wrote in this message (values only, for comparison)."""
    return [m.group(1) for m in _GIVEN_RE.finditer(owner_text or "")]


def types_a_given_secret(text: str, owner_text: str | None = None) -> bool:
    """Would typing `text` put a password the owner gave into a field?"""
    if owner_text is None:
        from app.agent import turn_context

        owner_text = turn_context.owner_text()
    body = str(text or "")
    if not body.strip():
        return False
    return any(secret and secret in body for secret in given_secrets(owner_text or ""))


def refusal(*, given: bool = False) -> dict:
    """The one answer every typing path gives."""
    return {"success": False, "executed": False, "error": REFUSED, "error_type": REFUSED,
            "error_message": GIVEN_SECRET_MESSAGE if given else MESSAGE}


CODE_FIELD = "verification_code_entry_refused"
CODE_MESSAGE = ("這是帳號安全驗證的代碼欄位（簡訊、電子郵件或驗證器的驗證碼）。小言不會輸入、貼上或讀取"
                "驗證碼；請帳號持有人本人在官方頁面完成驗證。")


def code_refusal() -> dict:
    return {"success": False, "executed": False, "error": CODE_FIELD, "error_type": CODE_FIELD,
            "error_message": CODE_MESSAGE}


def _focused_name_and_role() -> tuple[str, str]:
    try:
        from app.browser import windows_uia_bridge as bridge

        if not bridge.comtypes_available():
            return "", ""
        element = bridge._uia().GetFocusedElement()
        if not element:
            return "", ""
        try:
            role = bridge._CONTROLTYPE_ROLE.get(int(element.CurrentControlType), "")
        except Exception:  # noqa: BLE001
            role = ""
        return str(element.CurrentName or ""), role or "edit"
    except Exception:  # noqa: BLE001 - not known: the other checks remain
        return "", ""


def focused_field() -> dict:
    """{password, name, role} of the field that has the keyboard focus; empty name when it
    cannot be told (no UI Automation) - the given-secret check still applies then."""
    name, role = _focused_name_and_role()
    return {"password": focused_is_password(), "name": name, "role": role or "edit"}


def focused_is_password() -> bool:
    """Is the field that has the keyboard focus a password field? False when it cannot
    be told (no UI Automation) - the given-secret check still applies then."""
    try:
        from app.browser import windows_uia_bridge as bridge

        if not bridge.comtypes_available():
            return False
        element = bridge._uia().GetFocusedElement()
        return bool(element and element.GetCurrentPropertyValue(30019))   # IsPassword
    except Exception:  # noqa: BLE001 - unknown is not a password; the text check remains
        return False


def check(text: str, *, field_is_password: bool | None = None, field_name: str | None = None,
          field_role: str = "edit") -> dict | None:
    """The refusal when `text` must not be typed here, else None.
    field_is_password=None: look at the focused field. A field that asks for an account
    verification code (account_challenge.is_code_field: 確認碼 / 驗證碼 / security code / OTP)
    is refused like a password - by program, before any key or paste (2026-12-07)."""
    from app.browser import account_challenge

    if types_a_given_secret(text):
        return refusal(given=True)
    if field_is_password is None or field_name is None:
        here = focused_field()
        if field_is_password is None:
            field_is_password = bool(here.get("password"))
        if field_name is None:
            field_name, field_role = str(here.get("name") or ""), str(here.get("role") or field_role)
    if field_is_password:
        return refusal()
    if field_name and account_challenge.is_code_field(field_name, field_role or "edit"):
        return code_refusal()
    return None


# Keys that only leave a field or close what is in front: harmless in a code field.
_LEAVES_THE_FIELD = frozenset({"tab", "shift+tab", "escape", "esc"})


def _plain_key(key: str) -> str:
    return ("+".join(part.strip().lower() for part in str(key or "").replace("-", "+").split("+")
                     if part.strip())
            or str(key or "").strip().lower())


def check_key(key: str, *, field: dict | None = None) -> dict | None:
    """The refusal when this KEY must not be pressed where the keyboard focus is, else None.

    Typing was guarded; single keys were not (2026-12-08). A code can be entered one digit at
    a time, pasted with Ctrl+V, and SUBMITTED with Enter - so in a field that asks for an
    account verification code every key is refused except the ones that only leave it (Tab,
    Esc). In a password field a single character key is typing a password and is refused
    too. `field`: {password, name, role} when the caller already knows it."""
    from app.browser import account_challenge

    here = field if field is not None else focused_field()
    norm = _plain_key(key)
    name, role = str(here.get("name") or ""), str(here.get("role") or "edit")
    if name and account_challenge.is_code_field(name, role or "edit") and norm not in _LEAVES_THE_FIELD:
        return code_refusal()
    if here.get("password") and (len(str(key or "").strip()) == 1 or norm in ("ctrl+v", "control+v", "shift+insert")):
        return refusal()
    return None
