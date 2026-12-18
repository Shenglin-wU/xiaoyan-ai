"""Phase 3 M8-A: the proposed real-AI evaluation - DRY RUN ONLY.

    .venv\\Scripts\\python scripts\\phase3_m8_real_ai_plan.py

Builds, in a throwaway data folder with the fictional material, the exact requests a real
evaluation would send (the editor's reading and the writer's drafts), counts their
tokens, and works out the WORST-CASE cost of each on the proposed model: the prompt plus
the provider's whole output allowance. This script has no code that sends anything: no
provider is built, no key is read, nothing leaves the computer.

Report: runtime/benchmarks/phase3_m8_real_ai_plan.json
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAP_USD = 0.50
PROPOSED = ("gemini", "gemini-3.5-flash")
ALTERNATIVE = ("gemini", "gemini-3.8-flash")


def run(data_root: Path) -> dict:
    os.environ["XIAOYAN_DATA_ROOT"] = str(data_root)
    os.environ["XIAOYAN_ASSIGNMENT_PREVIEW"] = "1"
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    sys.stdout.reconfigure(encoding="utf-8")
    import m8_fixture as fx

    from app.assignments import commands, store
    from app.runtime import ai_budget
    from app.social import ai_editor, ai_writer, editorial_memory, research_link

    def account(name: str, style: str, feedback: str) -> dict:
        a = commands.say(f"幫我經營 FB 粉專「{name}」，每天早上九點分享居家節能、電費小知識、天氣與生活，給一般家庭看，語氣{style}")["assignment"]
        store.update(a["id"], spec={"research": fx.research_spec(), "editor": "simulated_ai"})
        for p in fx.PILLARS:
            editorial_memory.approve_category(a["id"], f"{p['name']}|時事", simulated=True)
        editorial_memory.add_feedback(a["id"], feedback)
        fx.install(store.get(a["id"]), date.today(), retrieved_at=time.time())
        return store.get(a["id"])

    a = account("評估帳號甲（虛構）", "親切", "少用驚嘆號")
    b = account("評估帳號乙（虛構）", "正式", "多講社區生活")
    requests = []
    system, user, _ = ai_editor.build_request(a, ai_editor.material(a), today=date.today())
    requests.append({"step": "E1", "what": "研究判斷：9 則虛構資料（同一事件三種標題、數字不一致、無關、被植入指令、重複、傳聞）",
                     "system": system, "user": user})
    requests.append({"step": "E2", "what": "同一份資料再判斷一次（看穩定性）", "system": system, "user": user})
    system_b, user_b, _ = ai_editor.build_request(b, ai_editor.material(b), today=date.today())
    requests.append({"step": "E3", "what": "另一個帳號（正式語氣）判斷同一份資料（看會不會依帳號不同）",
                     "system": system_b, "user": user_b})
    # The writer: the simulated editor's reading gives the facts; the requests are the real ones.
    slot = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    picked = [c for c in research_link.candidates(a) if c.get("kind") == "news" and c.get("status") == "ready"][:1]
    for n, (acct, label) in enumerate(((a, "甲"), (b, "乙")), start=1):
        if not picked:
            break
        found = research_link.evidence_for(acct, picked[0]["id"]) or {"evidence": []}
        srcs = research_link.as_sources(found["evidence"])
        ai = ai_editor.annotations_for(acct, picked[0]["id"])
        s_of = {s["item_id"]: s["id"] for s in srcs}
        chosen = {"topic": picked[0]["title"], "angle": (ai.get("angles") or ["近期消息"])[0],
                  "research": {"sources": srcs, "editor": "AI 編輯",
                               "facts": [{"text": f["text"], "sources": [s_of[i] for i in f.get("items") or [] if i in s_of]}
                                         for f in ai.get("facts") or []],
                               "interpretations": [s["text"] for s in ai.get("interpretations") or []]}}
        sw, uw = ai_writer.build_request(acct, slot, chosen, srcs)
        requests.append({"step": f"W{n}", "what": f"撰寫：帳號{label}寫同一個主題（看語氣與事實是否照資料）", "system": sw, "user": uw})
    requests.append({"step": "W3", "what": "撰寫：帳號甲再寫一次（看會不會和上一篇雷同）", "system": requests[-2]["system"],
                     "user": requests[-2]["user"]})

    def priced(provider: str, model: str) -> dict:
        cap = ai_writer.output_cap_for(provider)
        rows, total = [], 0.0
        for r in requests:
            tin = ai_writer.tokens(r["system"] + r["user"])
            worst = ai_budget.cost(model, tin, cap)
            typical = ai_budget.cost(model, tin, 1200)
            total += worst
            rows.append({"step": r["step"], "what": r["what"], "input_tokens": tin, "output_cap": cap,
                         "worst_usd": worst, "typical_usd": typical})
        return {"provider": provider, "model": model, "price_per_mtok": ai_budget.price(model), "output_cap": cap,
                "requests": rows, "worst_total_usd": round(total, 4), "within_cap": total <= CAP_USD}

    proposed, alternative = priced(*PROPOSED), priced(*ALTERNATIVE)
    return {"dry_run": True, "sent": 0, "cap_usd": CAP_USD, "proposed": proposed, "alternative": alternative,
            "budget_settings_to_approve": {"provider": PROPOSED[0], "model": PROPOSED[1],
                                           "daily_usd": CAP_USD, "monthly_usd": CAP_USD,
                                           "note": "真的 AI 開啟後才會送出；做完評估立刻關閉並把上限改回 0"},
            "real_ai_spent": ai_budget.spent(), "ledger_requests": len(ai_budget._ledger())}


def main() -> None:
    data_root = Path(tempfile.mkdtemp(prefix="xiaoyan_m8_plan_"))
    try:
        out = run(data_root)
        for key in ("proposed", "alternative"):
            p = out[key]
            print(f"\n{'建議' if key == 'proposed' else '對照'}模型：{p['provider']}／{p['model']}（每百萬 token 輸入 US${p['price_per_mtok'][0]}、輸出 US${p['price_per_mtok'][1]}；輸出上限 {p['output_cap']}）")
            for r in p["requests"]:
                print(f"  {r['step']} 約 {r['input_tokens']:>5} token 輸入｜最壞 US${r['worst_usd']:.4f}｜一般約 US${r['typical_usd']:.4f}　{r['what']}")
            print(f"  合計最壞情況 US${p['worst_total_usd']:.4f}（上限 US${out['cap_usd']:.2f}：{'在範圍內' if p['within_cap'] else '超過'}）")
        print("\n沒有送出任何請求：", out["sent"], "；真的 AI 花費：", out["real_ai_spent"])
        path = ROOT / "runtime" / "benchmarks" / "phase3_m8_real_ai_plan.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("報告：", path)
    finally:
        shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    main()
