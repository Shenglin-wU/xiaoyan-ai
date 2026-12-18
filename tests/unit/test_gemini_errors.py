"""What a refusal from Google says is read once, from its own fields; the words are the
fallback. (Owner, 2026-11-10: 「API 錯誤重試、能力偵測靠字串比對…這些可處理嗎?」)"""

from __future__ import annotations

import json
import urllib.error

from app.agent.providers import gemini, gemini_errors as ge


def _body(code, status, message, *, quota_id="", metric="", value="", retry="", reason=""):
    details = []
    if quota_id:
        details.append({"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaMetric": metric, "quotaId": quota_id, "quotaValue": value,
             "quotaDimensions": {"location": "global", "model": "gemini-3.8-flash"}}]})
    if retry:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry})
    if reason:
        details.append({"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason})
    return json.dumps({"error": {"code": code, "message": message, "status": status, "details": details}})


DAY = _body(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota. Please retry in 19h53m11.2s.",
            quota_id="GenerateRequestsPerDayPerProjectPerModel-FreeTier",
            metric="generativelanguage.googleapis.com/generate_content_free_tier_requests",
            value="20", retry="71591s")
MINUTE = _body(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.",
               quota_id="GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
               metric="generativelanguage.googleapis.com/generate_content_free_tier_requests",
               value="5", retry="37s")
PRO_ON_A_FREE_KEY = _body(429, "RESOURCE_EXHAUSTED", "Quota exceeded.",
                          quota_id="GenerateRequestsPerMinutePerProjectPerModel-FreeTier", value="0")
PAID_MINUTE = _body(429, "RESOURCE_EXHAUSTED", "Quota exceeded.",
                    quota_id="GenerateContentPaidTierInputTokensPerModelPerMinute", value="16000", retry="12.5s")


def test_the_quota_is_read_from_googles_own_fields():
    day = ge.read(429, DAY)
    assert day.structured and day.kind == ge.SPENT_TODAY and day.per_day and day.free_tier
    assert day.retry_after_s == 71591.0 and day.quota_ids == ("GenerateRequestsPerDayPerProjectPerModel-FreeTier",)
    minute = ge.read(429, MINUTE)
    assert minute.kind == ge.MINUTE_USED and minute.per_minute and not minute.per_day
    assert minute.free_tier and minute.retry_after_s == 37.0
    assert ge.read(429, PRO_ON_A_FREE_KEY).kind == ge.NOT_CALLABLE          # a limit of 0: never, not 「wait」
    daily_zero = _body(429, "RESOURCE_EXHAUSTED", "Quota exceeded.",
                       quota_id="GenerateRequestsPerDayPerProjectPerModel-FreeTier", value="0")
    assert ge.read(429, daily_zero).kind == ge.NOT_CALLABLE                 # ...even on a daily quota
    paid = ge.read(429, PAID_MINUTE)
    assert paid.kind == ge.MINUTE_USED and not paid.free_tier and paid.retry_after_s == 12.5


def test_other_refusals():
    assert ge.read(404, _body(404, "NOT_FOUND", "models/gemini-9 is not found")).kind == ge.NOT_CALLABLE
    assert ge.read(503, _body(503, "UNAVAILABLE", "This model is currently experiencing high demand.")).kind == ge.BUSY
    assert ge.read(529, "overloaded").kind == ge.BUSY
    thinking = ge.read(400, _body(400, "INVALID_ARGUMENT", "Request contains an invalid argument."))
    assert thinking.kind == ge.NO_THINKING_BUDGET
    bad = ge.read(400, _body(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.",
                             reason="API_KEY_INVALID"))
    assert bad.kind == ge.BAD_KEY and not bad.thinking_refused        # not sent again without its thinking setting
    cap = ge.read(429, _body(429, "RESOURCE_EXHAUSTED", "Your project has exceeded its monthly spending cap."))
    assert cap.kind == ge.SPEND_CAP
    assert ge.read(400, _body(400, "INVALID_ARGUMENT", "Function call is missing a name")).kind == ge.OTHER


def test_the_words_still_work_when_the_body_is_not_json():
    """A proxy's page, a body cut short, an error event inside a stream."""
    assert ge.read(429, "Quota exceeded ... GenerateRequestsPerDayPerProjectPerModel-FreeTier ...").kind == ge.SPENT_TODAY
    cut = DAY[:120]                                                  # cut before the details
    assert not ge.read(429, cut).structured and ge.read(429, cut).retry_after_s == 19 * 3600 + 53 * 60 + 11.2
    assert ge.read(429, "429 limit: 0, model: gemini-3.1-pro").kind == ge.NOT_CALLABLE
    assert ge.read(429, "Please retry in 37.3s").retry_after_s == 37.3
    assert ge.read(429, 'x "retryDelay": "41s" y').retry_after_s == 41.0
    assert ge.read(0, "").retry_after_s is None and ge.read(200, "").kind == ge.OTHER


def test_an_http_error_carries_it_and_the_old_questions_get_the_same_answers():
    err = urllib.error.HTTPError("gemini:streamGenerateContent", 429, DAY, None, None)
    assert ge.of(err).kind == ge.SPENT_TODAY
    assert gemini._daily_allowance_spent(DAY) and not gemini._daily_allowance_spent(MINUTE)
    assert gemini._retry_after_seconds(MINUTE) == 37.0
    assert gemini._retry_after_seconds("Please retry in 37.3s") == 37.3
    assert gemini.spend_cap_reached("monthly spending cap reached") and not gemini.spend_cap_reached(DAY)
    # The stream endpoint wraps its error in a list.
    assert ge.read(429, "[" + DAY + "]").kind == ge.SPENT_TODAY
