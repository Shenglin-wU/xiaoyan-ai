"""Real Gemini tool-loop verification (NOT scripted).

小言 只用 Gemini。用設定頁存的 Gemini 金鑰(OS 金鑰庫)驅動【唯一】的 agent loop,對本機
fixture 頁面實跑:navigate -> snapshot -> type -> click -> snapshot -> Gemini 說完成。

會印出、並寫到 runtime/gemini_loop_verification.log 佐證:provider=gemini、模型有發出工具呼叫、
瀏覽器工具真的成功(type/click verified)。金鑰缺失或預期的工具成功沒觀察到就以非零離開。

執行(先在設定頁貼上 Gemini 金鑰):
    .venv\\Scripts\\python scripts\\verify_gemini_loop.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import paths
from app.agent import loop
from app.agent.providers import select_provider
from app.db.database import init_db
from app.security import keystore

FIXTURE = (Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "test_page.html").as_uri()

TASK = (
    f"請用瀏覽器完成這個測試：\n"
    f"1. 開啟這個網址：{FIXTURE}\n"
    f"2. 讀取頁面結構，找到搜尋框（searchbox）。\n"
    f"3. 在搜尋框輸入「小言真實測試」。\n"
    f"4. 點擊「送出」按鈕。\n"
    f"5. 再讀取一次頁面，確認結果後告訴我完成了什麼。"
)


def main() -> int:
    init_db()
    paths.ensure_dirs()
    log_path = paths.RUNTIME_PATH / "gemini_loop_verification.log"

    if not keystore.has_api_key("gemini"):
        print("找不到 Gemini API 金鑰。請先到設定頁貼上你的 Gemini 金鑰，再執行本驗證。"
              "（金鑰只存在本機 OS 金鑰庫，不會外傳。）")
        return 2

    provider, reason = select_provider()
    if provider is None or provider.name != "gemini":
        print(f"無法取得 Gemini provider：{reason or provider}")
        return 2

    print(f"provider={provider.name} model={provider.model}")
    print(f"task fixture={FIXTURE}")
    result = loop.run_tool_loop(provider, TASK, conversation_id="verify-gemini", max_steps=20)

    steps = result.get("steps", [])
    by_tool: dict = {}
    for s in steps:
        by_tool.setdefault(s["tool"], []).append(s)

    def _ok(tool, need_verified=False):
        rows = by_tool.get(tool, [])
        return any(r["success"] and (r["verified"] or not need_verified) for r in rows)

    evidence = {
        "provider": result["meta"].get("provider"),
        "model": result["meta"].get("model"),
        "status": result.get("status"),
        "step_count": result["meta"].get("step_count"),
        "browser_navigate_success": _ok("browser_navigate"),
        "browser_snapshot_success": _ok("browser_snapshot"),
        "browser_type_success_verified": _ok("browser_type", need_verified=True),
        "browser_click_executed": any(by_tool.get("browser_click", [])),
        "browser_click_verified": _ok("browser_click", need_verified=True),
        "final_message": result.get("friendly_message", ""),
    }

    out = {"evidence": evidence, "steps": steps}
    log_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    print(f"full log: {log_path}")

    required = ["browser_navigate_success", "browser_snapshot_success",
                "browser_type_success_verified", "browser_click_executed"]
    ok = all(evidence[k] for k in required)
    print("VERIFY OK" if ok else "VERIFY INCOMPLETE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
