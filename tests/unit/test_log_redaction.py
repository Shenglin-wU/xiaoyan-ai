"""Logs must never leak an API key. httpx logs the full request URL, and Gemini
carries its key in the URL query string (?key=...), so the log handler scrubs
secret query params to *** before anything is written."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from app.logging_setup import _RedactFilter, redact_secrets


def test_redact_secrets_masks_query_keys():
    url = ("HTTP Request: GET https://generativelanguage.googleapis.com/v1beta/"
           "models/gemini-2.5-pro:generateContent?key=AQ.Ab8RN6JwSECRET123 \"HTTP/1.1 200 OK\"")
    out = redact_secrets(url)
    assert "AQ.Ab8RN6JwSECRET123" not in out
    assert "key=***" in out


def test_redact_handles_token_and_apikey_and_ampersand():
    s = "GET /x?api_key=abc123&foo=1 then ?token=zzz#frag and ?access_token=qqq"
    out = redact_secrets(s)
    assert "abc123" not in out and "zzz" not in out and "qqq" not in out
    assert "foo=1" in out          # non-secret params preserved
    assert out.count("***") == 3


def test_filter_rewrites_record_message():
    rec = logging.LogRecord("httpx", logging.INFO, __file__, 1,
                            "GET https://api/x?key=%s done", ("TOPSECRET",), None)
    assert _RedactFilter().filter(rec) is True
    assert "TOPSECRET" not in rec.getMessage()
    assert "key=***" in rec.getMessage()


def test_filter_leaves_clean_messages_untouched():
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "nothing secret here", (), None)
    assert _RedactFilter().filter(rec) is True
    assert rec.getMessage() == "nothing secret here"


def test_json_stdout_mode_sends_logs_to_stderr():
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "XIAOYAN_JSON_STDOUT": "1", "PYTHONPATH": str(root)}
    code = (
        "from app.logging_setup import get_logger; "
        "get_logger('test.json_stdout').info('json stdout log probe')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0
    assert "json stdout log probe" not in proc.stdout
    assert "json stdout log probe" in proc.stderr
