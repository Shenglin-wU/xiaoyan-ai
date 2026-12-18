"""M8-B: the evaluation runner's limits, checked offline BEFORE the one real run.

No request leaves the computer: the provider is a local stand-in that answers in Gemini's
own usage format (promptTokenCount / candidatesTokenCount)."""

from __future__ import annotations

import importlib.util
import json
import sys
import urllib.request
from pathlib import Path

import pytest

from app.agent.providers import retry
from app.agent.providers.base import ProviderResponse
from app.providers import http_client_factory
from app.runtime import ai_budget
from app.social import ai_editor, ai_writer, planner

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
spec = importlib.util.spec_from_file_location("m8b_eval", ROOT / "scripts" / "m8b_real_ai_eval.py")
m8b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m8b)


def test_gemini_usage_is_read_as_reported_not_estimated():
    e = ai_budget.record(provider="gemini", model="gemini-3.5-flash", purpose="t",
                         usage={"promptTokenCount": 1300, "candidatesTokenCount": 700, "totalTokenCount": 2000})
    assert e["estimated"] is False and e["input_tokens"] == 1300 and e["output_tokens"] == 700
    assert e["usd"] == pytest.approx(1300 * 0.30 / 1e6 + 700 * 2.50 / 1e6)
    assert ai_budget.settings()["usage_unverified"] is False
    t = ai_budget.record(provider="gemini", model="gemini-3.5-flash", purpose="t",
                         usage={"promptTokenCount": 100, "candidatesTokenCount": 50, "thoughtsTokenCount": 30})
    assert t["output_tokens"] == 80                                       # thinking is billed as output


def test_the_guard_allows_one_send_per_step_and_six_in_all():
    m8b.Guard.sent, m8b.Guard.log = 0, []
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{m8b.MODEL}:streamGenerateContent"
    for n in range(6):
        m8b.Guard.new_step(f"S{n}")
        m8b.Guard.before_send("POST", url)
        with pytest.raises(m8b.Stop, match="第二次"):
            m8b.Guard.before_send("POST", url)                            # a retry inside the step
    m8b.Guard.new_step("S7")
    with pytest.raises(m8b.Stop, match="第 7 個"):
        m8b.Guard.before_send("POST", url)
    m8b.Guard.sent = 0
    m8b.Guard.new_step("X")
    with pytest.raises(m8b.Stop, match="別的模型"):
        m8b.Guard.before_send("POST", url.replace(m8b.MODEL, "gemini-3.8-flash"))
    m8b.Guard.before_send("GET", url)                                      # metadata reads are not model requests


class _Fake:
    """Stands in for the real Gemini provider: counts its send through the guard, answers
    with the simulated editor / a plain post, reports usage the way Gemini does."""

    MAX_OUTPUT_TOKENS = 8192

    def __init__(self, fail=False, no_usage=False):
        self.model, self.name, self.fail, self.no_usage = m8b.MODEL, "gemini", fail, no_usage
        self.stay_on_model = True

    def build_initial_messages(self, system, user, history=None):
        self._sys = system
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        m8b.Guard.before_send("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:streamGenerateContent")
        if self.fail:
            raise RuntimeError("503")
        user = messages[-1]["content"]
        if "<<資料開始>>" in user:
            text = ai_editor.stand_in(self._sys, user)
        else:
            text = json.dumps({"title": "", "text": "電價調整方案公布，12月1日起實施。家裡用電少的可以先看看帳單。",
                               "claims": [], "sources_used": ["S1"]}, ensure_ascii=False)
        usage = {} if self.no_usage else {"promptTokenCount": 1200, "candidatesTokenCount": 500}
        m8b.CALLS.append({"step": m8b.Guard.step, "output": text, "usage": usage})
        return ProviderResponse(text=text, usage=usage)


def _prepare_offline(monkeypatch, **fake):
    # Every global the runner changes is recorded here first, so the test puts it back.
    monkeypatch.setattr(retry, "decide", retry.decide)
    monkeypatch.setattr(http_client_factory, "make_httpx_client", http_client_factory.make_httpx_client)
    monkeypatch.setattr(urllib.request, "urlopen", urllib.request.urlopen)
    monkeypatch.setattr(planner, "plan", planner.plan)
    monkeypatch.setattr(m8b, "preflight", lambda: {"model": m8b.MODEL, "metadata_requests": 0})
    monkeypatch.setattr(m8b, "_factory", lambda p, m: _Fake(**fake))
    m8b.Guard.sent, m8b.Guard.log, m8b.CALLS[:] = 0, [], []
    m8b._install_guards()


def test_the_whole_run_offline_sends_six_and_switches_real_ai_off(monkeypatch):
    _prepare_offline(monkeypatch)
    out = m8b.run()
    assert out["stopped"] == "" and out["requests_sent"] == 6
    assert [s["step"] for s in out["steps"]] == ["E1", "E2", "E3", "W1", "W2", "W3"]
    assert out["budget_after"]["real_ai_enabled"] is False
    assert out["budget_after"]["daily_usd"] == 0 and out["budget_after"]["monthly_usd"] == 0
    assert all(not e["estimated"] for e in out["real_ledger"]) and len(out["real_ledger"]) == 6
    assert out["spent"]["today"] < m8b.CAP_USD
    assert out["baselines"]["甲"]["simulated"]["answer_usable"]
    w3 = out["steps"][-1]["checks"]
    assert "banned_words_found" in w3 and w3["accepted"] in (True, False)
    for s in out["steps"][3:]:                       # each draft went through the product's own checks
        assert s["draft"]["text"] and s["draft"]["status"] in ("ready", "needs_approval", "held")
        assert s["draft"]["writer_label"].startswith("真的 AI")
    for s in out["steps"][:3]:
        assert s["ok"] and s["checks"]["answer_usable"]
    print(json.dumps({s["step"]: (s.get("checks"), s.get("draft", {}).get("status")) for s in out["steps"]},
                     ensure_ascii=False, indent=1))


def test_a_failed_or_unreported_request_stops_the_run_and_switches_real_ai_off(monkeypatch):
    _prepare_offline(monkeypatch, no_usage=True)
    out = m8b.run()
    assert "沒有回報實際用量" in out["stopped"] and out["requests_sent"] == 1
    assert out["budget_after"]["real_ai_enabled"] is False and out["budget_after"]["daily_usd"] == 0
    ai_budget.forget_all()
    _prepare_offline(monkeypatch, fail=True)
    out = m8b.run()
    assert out["stopped"] and out["requests_sent"] == 1 and out["budget_after"]["real_ai_enabled"] is False


def test_a_second_run_in_the_same_folder_is_refused(monkeypatch):
    ai_budget.record(provider="gemini", model=m8b.MODEL, purpose="t", usage={"promptTokenCount": 1, "candidatesTokenCount": 1})
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    with pytest.raises(m8b.Stop, match="已經有"):
        m8b.preflight()
