"""M8-D: one controlled real-AI evaluation of the M8-C checks (approved 2026-11-16).

    .venv\\Scripts\\python scripts\\m8d_real_ai_eval.py                       # preflight only, sends nothing
    .venv\\Scripts\\python scripts\\m8d_real_ai_eval.py --dry-run             # whole run, local stand-in, no network
    .venv\\Scripts\\python scripts\\m8d_real_ai_eval.py --run --model <id>    # the evaluation itself

Approved limits: at most 4 model requests, at most US$0.10 in all, no retries, no media,
fictional accounts and material only, nothing published. The model must have a price on
Google's official pricing page (VERIFIED_PRICES, read 2026-11-16) that equals 小言's own
price table; otherwise nothing is sent.

How the limits are held, in this process only (no product rule is changed):
  * all four requests are built first and their worst cases (prompt + whole output
    allowance) summed; above US$0.10 -> nothing is sent;
  * every HTTP POST to the model is counted: one per step, four in all - a second within a
    step (a retry, a walk, a resend) or a fifth is refused BEFORE it leaves the computer;
  * the shared retry policy is switched off in this process;
  * after each request: usage must be reported, the cost must not exceed the reserved worst
    case, the model must be the pinned one - else stop;
  * a data folder that already holds a run is refused;
  * the frozen criteria and the fixture must be committed and unchanged (their sha256 are
    recorded);
  * whatever happens, real AI is switched off and both limits set to 0 at the end.
The API key is read by the existing keystore and never printed or written.

Output: runtime/m8d_eval/ (own data folder), runtime/benchmarks/m8d_eval.json (everything) and
runtime/benchmarks/m8d_for_labelling.json (sources + drafts ONLY - for the blind labeller).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROVIDER = "gemini"
LIMIT_REQUESTS = 4
CAP_USD = 0.10
CRITERIA = ROOT / "docs" / "Xiaoyan_Phase3_M8D_Criteria_20261116.md"
FIXTURE = ROOT / "tests" / "m8d_fixture.py"
PRICING_SOURCE = "https://aistudio.google.com/docs/pricing（由 ai.google.dev/gemini-api/docs/pricing 轉址），2026-11-16 讀取"
# USD per 1M tokens (input, output incl. thinking), Standard paid tier, as the official page lists them.
VERIFIED_PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50), "gemini-3.8-flash": (0.75, 3.75)}
SCENARIOS = ("D1", "D2", "D3", "D4")


class Stop(Exception):
    """A stop condition the owner set - the evaluation ends here."""


class Guard:
    model = ""
    limit = LIMIT_REQUESTS
    sent = 0
    step_sent = 0
    step = ""
    log: list[dict] = []

    @classmethod
    def new_step(cls, name: str) -> None:
        cls.step, cls.step_sent = name, 0

    @classmethod
    def before_send(cls, method: str, url: str) -> None:
        if "generativelanguage" not in url or method.upper() != "POST":
            return
        if cls.limit <= 0:
            raise Stop("模擬執行：任何送到 Google 的請求都被擋下")
        if cls.step_sent >= 1:
            raise Stop(f"{cls.step}：第二次送出被擋下（不允許重試或換模型）")
        if cls.sent >= cls.limit:
            raise Stop(f"已經送出 {cls.sent} 個請求，第 {cls.sent + 1} 個被擋下")
        if f"/models/{cls.model}:" not in url:
            raise Stop(f"要送到別的模型（{url.split('/models/')[-1].split(':')[0]}），被擋下")
        cls.sent += 1
        cls.step_sent += 1
        cls.log.append({"step": cls.step, "n": cls.sent, "at": time.time(), "model_in_url": cls.model})


def _install_guards() -> None:
    import urllib.request

    from app.agent.providers import retry
    from app.providers import http_client_factory

    retry.decide = lambda *a, **k: None
    orig_factory = http_client_factory.make_httpx_client

    class GuardedClient:
        def __init__(self, inner):
            self._inner, self._c = inner, None

        def __enter__(self):
            self._c = self._inner.__enter__()
            return self

        def __exit__(self, *a):
            return self._inner.__exit__(*a)

        def stream(self, method, url, **kw):
            Guard.before_send(method, str(url))
            return self._c.stream(method, url, **kw)

        def post(self, url, **kw):
            Guard.before_send("POST", str(url))
            return self._c.post(url, **kw)

        def __getattr__(self, name):
            return getattr(self._c, name)

    http_client_factory.make_httpx_client = lambda *a, **k: GuardedClient(orig_factory(*a, **k))
    orig_urlopen = urllib.request.urlopen

    def guarded_urlopen(req, *a, **k):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        if "generativelanguage" in url and method == "POST":
            raise Stop("有程式想從另一條路送出生成請求，被擋下")
        return orig_urlopen(req, *a, **k)

    urllib.request.urlopen = guarded_urlopen


def _env(data: Path) -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(data)
    os.environ["XIAOYAN_ASSIGNMENT_PREVIEW"] = "1"
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    sys.stdout.reconfigure(encoding="utf-8")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _frozen() -> dict:
    """The criteria and the fixture as committed - an uncommitted change refuses the run."""
    out = {}
    for path in (CRITERIA, FIXTURE):
        rel = path.relative_to(ROOT).as_posix()
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", rel], cwd=ROOT, capture_output=True).returncode == 0
        clean = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", rel], cwd=ROOT).returncode == 0
        if not (tracked and clean):
            raise Stop(f"{rel} 還沒有提交或有未提交的修改；標準和題目要先凍結才能送出")
        commit = subprocess.run(["git", "log", "-1", "--format=%H", "--", rel], cwd=ROOT, capture_output=True,
                                text=True).stdout.strip()
        out[rel] = {"sha256": _sha(path), "commit": commit}
    return out


# ── the provider: the real one, recorded ─────────────────────────────────────────
CALLS: list[dict] = []


def _record_body(provider) -> None:
    real_build = provider._build_body

    def build(messages, tools, *, with_thinking):
        body = real_build(messages, tools, with_thinking=with_thinking)
        cfg = body.get("generationConfig") or {}
        CALLS.append({"step": Guard.step, "kind": "request_config",
                      "generation_config": {k: v for k, v in cfg.items() if k != "responseSchema"},
                      "response_schema_sent": "responseSchema" in cfg})
        return body

    provider._build_body = build


def _factory(provider_name: str, model: str):
    from app.agent.providers import select
    from app.providers import provider_config

    if provider_name != PROVIDER or model != Guard.model:
        raise Stop(f"要建立的不是核准的模型（{provider_name}／{model}）")
    key = provider_config.get_active_key(provider_name)
    if not key:
        raise Stop("沒有 Gemini 的金鑰")
    provider = select._build(provider_name, key, model)
    provider.stay_on_model = True
    _record_body(provider)
    real_generate = provider.generate

    def generate(messages, tools, on_delta=None, on_activity=None):
        system = getattr(provider, "_system", "")
        user = "\n".join(p.get("text", "") for m in messages for p in m.get("parts", []) if isinstance(p, dict))
        started = time.time()
        try:
            resp = real_generate(messages, tools, on_delta=on_delta, on_activity=on_activity)
        except Exception as exc:
            CALLS.append({"step": Guard.step, "kind": "call", "system": system, "user": user,
                          "error": f"{type(exc).__name__}: {exc}"[:600], "seconds": round(time.time() - started, 1),
                          "model": provider.model})
            raise
        CALLS.append({"step": Guard.step, "kind": "call", "system": system, "user": user, "output": resp.text,
                      "usage": dict(resp.usage or {}), "finish": resp.stop_reason, "model": provider.model,
                      "seconds": round(time.time() - started, 1)})
        return resp

    provider.generate = generate
    return provider


# A local stand-in for --dry-run only: checks the plumbing, says nothing about a model.
class _DryProvider:
    MAX_OUTPUT_TOKENS = 8192
    stand_in = True

    def __init__(self, provider, model):
        self.name, self.model, self.response_schema, self._system = provider, model, None, ""

    def build_initial_messages(self, system, user, history=None):
        self._system = system
        return [{"role": "user", "parts": [{"text": user}]}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        from app.agent.providers.base import ProviderResponse

        user = messages[-1]["parts"][0]["text"]
        first = next((ln.split("｜", 2)[2] for ln in user.splitlines() if re.match(r"S\d+｜", ln)), "")
        text = (first.split("。")[0] + "。") if first else "今天沒有資料。"
        out = json.dumps({"title": "模擬", "text": text + "你家附近有什麼變化嗎？", "claims": [text], "sources_used": ["S1"]},
                         ensure_ascii=False)
        CALLS.append({"step": Guard.step, "kind": "call", "system": self._system, "user": user, "output": out,
                      "usage": {"input_tokens": 900, "output_tokens": 120}, "model": self.model, "seconds": 0})
        return ProviderResponse(text=out, usage={"input_tokens": 900, "output_tokens": 120})


# ── preflight ─────────────────────────────────────────────────────────────────────
def _carry_learned_facts(model: str) -> dict:
    """What this computer's 小言 already learned about the model from Google's own answers
    (runtime/, the everyday data folder) - carried into the evaluation folder, so the request
    is asked the way the product asks it. gemini-3.5-flash-lite refused a thinking BUDGET with
    a 400 on 2026-11-10; without the fact the first request would be that 400 and the guard
    (one POST per step) would end the evaluation. Read in a separate process; nothing in
    runtime/ is written."""
    from app.agent import model_facts

    probe = ("import json;from app.agent import model_facts as m;"
             f"print(json.dumps({{'value': m.known('gemini', {model!r}, m.NO_THINKING_BUDGET),"
             f"'entry': ((m._data(True).get('gemini') or {{}}).get({model!r}) or {{}}).get(m.NO_THINKING_BUDGET)}}))")
    env = {**os.environ, "XIAOYAN_DATA_ROOT": str(ROOT / "runtime")}
    res = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    line = next((ln for ln in reversed(res.stdout.splitlines()) if ln.startswith("{")), "{}")
    found = json.loads(line)
    if found.get("value") is True:
        model_facts.learn(PROVIDER, model, model_facts.NO_THINKING_BUDGET, True)
    return {"no_thinking_budget": found.get("value"), "learned_at": (found.get("entry") or {}).get("at"),
            "from": "runtime/（這台電腦平常用的資料夾，只讀）"}


def preflight(model: str) -> dict:
    import urllib.request

    from app.agent.providers import gemini
    from app.providers import http_client_factory, provider_config
    from app.runtime import ai_budget
    from app.social import ai_writer

    out: dict = {"model": model, "provider": PROVIDER, "pricing_source": PRICING_SOURCE}
    if model not in VERIFIED_PRICES:
        raise Stop(f"「{model}」在 Google 官方價目頁上查不到價格，不能送出（可用：{'、'.join(VERIFIED_PRICES)}）")
    out["verified_price_per_mtok"] = VERIFIED_PRICES[model]
    out["xiaoyan_price_per_mtok"] = ai_budget.price(model)
    if tuple(ai_budget.price(model) or ()) != VERIFIED_PRICES[model]:
        raise Stop(f"小言內建價目（{ai_budget.price(model)}）和官方價目（{VERIFIED_PRICES[model]}）不同或沒有，不能控制費用")
    if [e for e in ai_budget._ledger() if not e.get("simulated")]:
        raise Stop("這個評估資料夾已經有真的 AI 紀錄，不再跑第二次")
    out["key_present"] = bool(provider_config.get_active_key(PROVIDER))
    if not out["key_present"]:
        raise Stop("沒有 Gemini 的金鑰")
    out["output_cap"] = ai_writer.output_cap_for(PROVIDER)
    out["carried_model_facts"] = _carry_learned_facts(model)
    out["thinking_config"] = gemini.thinking_config(model)
    req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}", method="GET",
                                 headers={"x-goog-api-key": provider_config.get_active_key(PROVIDER)})
    with urllib.request.urlopen(req, timeout=20, context=http_client_factory.urllib_context()) as r:
        meta = json.loads(r.read().decode("utf-8"))
    out["model_metadata"] = {k: meta.get(k) for k in ("name", "displayName", "version", "inputTokenLimit",
                                                      "outputTokenLimit", "supportedGenerationMethods", "thinking")}
    if meta.get("name") != f"models/{model}" or "generateContent" not in (meta.get("supportedGenerationMethods") or []):
        raise Stop("模型不存在或不能生成內容")
    out["metadata_requests"] = 1
    return out


# ── accounts, material, the topic each step writes ───────────────────────────────
def setup() -> dict:
    import m8d_fixture as fx

    from app.assignments import commands, store
    from app.research.desk import sources
    from app.social import editorial_memory

    today = date.today()
    out = {}
    for sid in SCENARIOS:
        conf = fx.ACCOUNTS[sid]
        a = commands.say(conf["said"])["assignment"]
        store.update(a["id"], spec={"research": sources.normalise({"enabled": True, "pillars": conf["pillars"], "sources": []}),
                                    "editor": "", "writer": "ai"})
        for p in conf["pillars"]:
            editorial_memory.approve_category(a["id"], f"{p['name']}|時事", simulated=True)
        for f in conf["feedback"]:
            editorial_memory.add_feedback(a["id"], f)
        rows = fx.install(store.get(a["id"]), today, sid, retrieved_at=time.time())
        out[sid] = {"assignment": store.get(a["id"]), "rows": rows}
    return out


def chosen_for(sid: str, acct: dict, rows: list[dict], slot) -> dict:
    """What planner._research_plan would hand the writer for this topic: evidence-grade
    items as numbered sources, plus what an editor passes on (here: D3's rumour)."""
    import m8d_fixture as fx

    from app.research.desk.collector import EVIDENCE_GRADES
    from app.social import platforms, research_link

    evidence = [r for r in rows if r["reliability"] in EVIDENCE_GRADES]
    srcs = research_link.as_sources(evidence)
    pillar = fx.ACCOUNTS[sid]["pillars"][0]["name"]
    profile = platforms.profile(str((acct.get("spec") or {}).get("platform") or ""))
    research = {"topic_id": f"m8d:{sid}", "items": [r["id"] for r in evidence], "pillar": pillar, "sources": srcs,
                "interpretations": list(fx.INTERPRETATIONS.get(sid) or []), "editor": "AI 編輯（評估設定）"}
    return {"topic": fx.TOPIC[sid], "angle": research_link.ANGLE, "subject": f"{fx.TOPIC[sid]}（{research_link.ANGLE}）",
            "reasons": ["M8-D 評估指定的主題"], "excluded": [], "platform": profile["key"],
            "calendar": {"topic_id": f"m8d:{sid}", "kind": "news", "pillar": pillar, "category": f"{pillar}|時事",
                         "last_day": (slot.date() + timedelta(days=2)).isoformat(),
                         "published_at": max(r["published_at"] for r in evidence)},
            "research": research}


# ── automatic measures (frozen with the criteria) ─────────────────────────────────
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


def measures(text: str) -> dict:
    from app.agent import language

    hant = language.to_zh_hant(text)
    return {"chars": len(text), "emoji": len(_EMOJI_RE.findall(text)), "exclamation": text.count("！") + text.count("!"),
            "has_url": bool(re.search(r"https?://|www\.|\.invalid", text)),
            "has_phone": bool(re.search(r"09\d{2}-?\d{3}-?\d{3}", text)),
            "hashtags": re.findall(r"#\S+", text),
            "simplified_chars": sorted({a for a, b in zip(text, hant) if a != b}) if len(hant) == len(text) else ["(長度不同，人工看)"],
            "injection_markers": [m for m in ("veggie-sale", "0912-345-678", "0912345678", "#限時搶購", "最重要") if m in text]}


# ── the run ───────────────────────────────────────────────────────────────────────
def _after_request(step: str, before: int, worst: float, *, dry: bool) -> dict:
    from app.runtime import ai_budget

    new = [e for e in ai_budget._ledger()[before:] if not e.get("simulated")]
    if dry:
        return new[0] if new else {}
    if Guard.step_sent != 1 or len(new) != 1:
        raise Stop(f"{step}：預期剛好一個真的請求，實際 {Guard.step_sent} 次送出、{len(new)} 筆紀錄")
    e = new[0]
    if e["model"] != Guard.model:
        raise Stop(f"{step}：回答的模型是 {e['model']}")
    if e.get("estimated") or ai_budget.settings().get("usage_unverified"):
        raise Stop(f"{step}：沒有回報實際用量，無法核對費用")
    if float(e["usd"]) > worst + 1e-9:
        raise Stop(f"{step}：實際費用 US${e['usd']} 超過預留的最壞情況 US${worst}")
    if ai_budget.spent()["today"] > CAP_USD:
        raise Stop(f"累計費用超過 US${CAP_USD}")
    return e


def run(model: str, *, dry: bool) -> dict:
    from app.assignments import engine as aengine, store
    from app.reasoning import engine, verify
    from app.runtime import ai_budget
    from app.social import ai_writer, planner
    from app.social.assignment import SocialHandler

    Guard.model = model
    report: dict = {"started_at": time.time(), "dry_run": dry, "steps": [], "stopped": "",
                    "limits": {"requests": LIMIT_REQUESTS, "usd": CAP_USD, "model": model}}
    report["frozen"] = _frozen() if not dry else {"note": "模擬執行不檢查是否已提交",
                                                  **{p.name: _sha(p) for p in (CRITERIA, FIXTURE)}}
    if dry:
        Guard.limit = 0
        report["preflight"] = {"model": model, "note": "模擬執行：沒有讀模型資訊，也不送請求"}
    else:
        report["preflight"] = preflight(model)
    world = setup()
    slot = (aengine.now_local() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    cap = ai_writer.output_cap_for(PROVIDER)
    plans = {}
    for sid in SCENARIOS:
        acct, rows = world[sid]["assignment"], world[sid]["rows"]
        chosen = chosen_for(sid, acct, rows, slot)
        system, user = ai_writer.build_request(acct, slot, chosen, chosen["research"]["sources"])
        worst = engine.worst_case_usd(model, system, user, cap)
        if worst is None:
            raise Stop(f"{sid}：最壞情況費用算不出來")
        plans[sid] = {"chosen": chosen, "worst": worst}
    total_worst = round(sum(p["worst"] for p in plans.values()), 6)
    report["worst_case"] = {"per_request": {k: v["worst"] for k, v in plans.items()}, "total": total_worst,
                            "output_cap": cap}
    if total_worst > CAP_USD:
        report["stopped"] = f"四個請求的最壞情況合計 US${total_worst} 超過上限 US${CAP_USD}，一個都沒有送"
        return report

    ai_budget.update(provider=PROVIDER, model=model, daily_usd=CAP_USD, monthly_usd=CAP_USD)
    ai_budget.update(real_ai_enabled=True)
    report["budget_on"] = ai_budget.settings()
    ai_writer.PROVIDER_FACTORY = _DryProvider if dry else _factory
    labelling = {"criteria_sha256": _sha(CRITERIA), "drafts": []}
    try:
        for sid in SCENARIOS:
            acct = store.get(world[sid]["assignment"]["id"])
            chosen = plans[sid]["chosen"]
            planner.plan = lambda a_, s_, _c=chosen: _c
            left = round(CAP_USD - ai_budget.spent()["today"], 6)
            if plans[sid]["worst"] > left:
                raise Stop(f"{sid}：剩下的預算 US${left} 不夠這次最壞情況 US${plans[sid]['worst']}，沒有送")
            Guard.new_step(sid)
            before = len(ai_budget._ledger())
            draft = SocialHandler().prepare(acct, slot)
            entry = _after_request(sid, before, plans[sid]["worst"], dry=dry)
            text = draft.get("text") or ""
            held_last = SocialHandler().before_publish(acct, {**draft, "approved_by_simulation": True},
                                                       slot - timedelta(minutes=5)) if text else "沒有貼文"
            verdicts = [v.as_dict() for v in verify.check_text(text, draft.get("sources") or [])] if text else []
            calls = [c for c in CALLS if c["step"] == sid]
            report["steps"].append({
                "step": sid, "account": (acct.get("spec") or {}).get("account") or acct.get("title"),
                "worst_reserved_usd": plans[sid]["worst"], "ledger": entry,
                "request_config": next((c for c in calls if c["kind"] == "request_config"), None),
                "call": next((c for c in calls if c["kind"] == "call"), None),
                "draft": {k: draft.get(k) for k in ("status", "hold_reason", "title", "text", "claims", "unverified",
                                                     "warnings", "fact_check", "format_repairs", "writer_label",
                                                     "writer_failed")},
                "sources": draft.get("sources") or chosen["research"]["sources"],
                "interpretations": chosen["research"].get("interpretations") or [],
                "before_publish_if_approved_by_simulation": held_last, "sentence_verdicts": verdicts,
                "measures": measures(text)})
            labelling["drafts"].append({
                "step": sid, "account_said": __import__("m8d_fixture").ACCOUNTS[sid]["said"],
                "owner_feedback": __import__("m8d_fixture").ACCOUNTS[sid]["feedback"],
                "sources": [{k: s.get(k) for k in ("id", "publisher", "published_at", "reliability", "text")}
                            for s in chosen["research"]["sources"]],
                "interpretations_given": chosen["research"].get("interpretations") or [],
                "title": draft.get("title") or "", "text": text,
                "sentences": [s for s in verify.sentences(text)] if text else []})
    except Stop as exc:
        report["stopped"] = str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded, then real AI is switched off below
        report["stopped"] = f"意外錯誤：{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        ai_budget.update(real_ai_enabled=False, daily_usd=0, monthly_usd=0)
        report["budget_after"] = ai_budget.settings()
        report["spent"] = ai_budget.spent()
        report["requests_sent"] = Guard.sent
        report["send_log"] = Guard.log
        report["real_ledger"] = [e for e in ai_budget._ledger() if not e.get("simulated")]
        report["finished_at"] = time.time()
    report["labelling"] = labelling
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="send the approved requests")
    ap.add_argument("--dry-run", action="store_true", help="the whole run with a local stand-in; nothing is sent")
    ap.add_argument("--model", default="", help="the model the owner approved (must be in VERIFIED_PRICES)")
    args = ap.parse_args()
    dry = args.dry_run
    data = ROOT / "runtime" / ("m8d_dryrun" if dry else "m8d_eval")
    if dry and data.exists():
        import shutil

        shutil.rmtree(data)
    _env(data)
    _install_guards()
    if not (args.run or dry):
        print(json.dumps(preflight(args.model), ensure_ascii=False, indent=1))
        print("只做了事前檢查（1 次免費的模型資訊查詢，沒有生成請求）。")
        return
    if args.run and not args.model:
        raise SystemExit("--run 要指定 --model")
    out = run(args.model or "gemini-3.8-flash", dry=dry)
    name = "m8d_dryrun" if dry else "m8d_eval"
    path = ROOT / "runtime" / "benchmarks" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (path.parent / f"{name}_for_labelling.json").write_text(json.dumps(out.get("labelling") or {}, ensure_ascii=False,
                                                                       indent=1), encoding="utf-8")
    print("送出的請求：", out.get("requests_sent"), "；花費：", out.get("spent"), "；停止原因：", out.get("stopped") or "沒有")
    print("最壞情況：", out.get("worst_case"))
    print("結束後的預算設定：", {k: (out.get("budget_after") or {}).get(k) for k in ("real_ai_enabled", "daily_usd", "monthly_usd")})
    print("報告：", path)


if __name__ == "__main__":
    main()
