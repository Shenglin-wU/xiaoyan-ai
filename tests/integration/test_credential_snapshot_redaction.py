"""S2-3 hard gate (real Chromium) — credential white-wall in the page snapshot.

The page snapshot is what the agent "sees" and what feeds the LLM. A login form's
password / one-time-code field value must NEVER be read into a descriptor, a group,
a log, or the model payload. This drives the REAL snapshot JS against a local
fixture whose password/OTP fields carry secret values and proves:

  - the secret string appears NOWHERE in the whole snapshot result (the agent
    literally never read the password — not even into the local element list);
  - the password / OTP elements are still present (role/name) but value == ''
    and value_redacted is True (so the model knows the field exists, just blind
    to its value);
  - an ordinary text field's value IS preserved (redaction is precise, not a
    blanket value strip that would break form-fill read-back).

Generic + site-agnostic (type=password / autocomplete credential tokens). Skips if
Chromium is missing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agent import executor
from app.browser import service

pytestmark = pytest.mark.skipif(not service.installed(), reason="Playwright not installed")

FIXTURE = (Path(__file__).resolve().parents[1] / "fixtures" / "test_page.html").as_uri()

_PASSWORD_SECRET = "SECRET_PASSWORD_MUST_NOT_LEAK"
_OTP_SECRET = "OTP_SECRET_MUST_NOT_LEAK"
_ACCOUNT_VISIBLE = "account-visible-ok"


@pytest.fixture(scope="module", autouse=True)
def _browser():
    warm = service.execute("warm", timeout=30)
    if not warm.get("success"):
        pytest.skip(f"Chromium not available: {warm.get('error_type')}")
    yield
    service.shutdown()


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


def _by_name(elements, name):
    return next((e for e in elements if (e.get("name") or "") == name), None)


def test_password_and_otp_values_never_enter_the_snapshot():
    nav = _run("browser_navigate", {"url": FIXTURE})
    assert nav.success, f"navigate failed: {nav.error_type} {nav.error_message}"

    snap = _run("browser_snapshot", {})
    assert snap.success

    # 1) The secrets appear NOWHERE in the entire snapshot result — not in the
    #    model-facing groups, not even in the LOCAL element list. The agent never
    #    read the password value at all.
    blob = json.dumps(snap.data, ensure_ascii=False)
    assert _PASSWORD_SECRET not in blob, "password value leaked into snapshot"
    assert _OTP_SECRET not in blob, "one-time-code value leaked into snapshot"

    elements = snap.data["elements"]

    # 2) The password field is still present, but its value is withheld + flagged.
    pw = _by_name(elements, "密碼")
    assert pw is not None, "password field missing from snapshot"
    assert pw.get("value") in ("", None), pw
    assert pw.get("value_redacted") is True, pw

    # 3) The one-time-code field (autocomplete token) is redacted the same way.
    otp = _by_name(elements, "驗證碼")
    assert otp is not None, "otp field missing from snapshot"
    assert otp.get("value") in ("", None), otp
    assert otp.get("value_redacted") is True, otp

    # 4) Precision: an ordinary account text field keeps its value (so form-fill
    #    read-back verification still works); it is NOT redacted.
    acct = _by_name(elements, "帳號")
    assert acct is not None, "account field missing from snapshot"
    assert acct.get("value") == _ACCOUNT_VISIBLE, acct
    assert not acct.get("value_redacted"), acct
