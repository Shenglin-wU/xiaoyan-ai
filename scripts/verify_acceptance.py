"""§20 acceptance harness — run the 8 brief commands through the REAL agent.

Run on YOUR machine (it needs a Claude key in Settings + network):
    .venv\\Scripts\\python scripts\\verify_acceptance.py

For each command it prints:
  - 小言's structured understanding (intent / entities / clarify / confidence) — this
    part works offline, with or without a key.
  - the real run result (status, natural display_text, speakable_text, metrics) — this
    needs a usable provider; without one it prints an honest "no provider" line.

Commands 4–6 ("打開剛剛那個 / 第二個 / 不是這個換一個") reuse ONE conversation so
cross-turn context (last candidates / previous task) is exercised as intended.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from app.agent import router as agent_router  # noqa: E402
from app.agent import understanding as u  # noqa: E402
from app.agent.providers import select_provider  # noqa: E402

COMMANDS = [
    "幫我調查桃園市楊梅區中山路275巷附近的實價登錄。",
    "幫我找一下中山路附近最近賣多少。",
    "幫我播放一些放鬆的音樂。",
    "打開剛剛那個。",
    "第二個。",
    "不是這個，換一個。",
    "把結果整理好存起來。",
    "把沒用的檔案刪掉。",
]


def main() -> int:
    provider, reason = select_provider()
    if provider is None:
        print(f"⚠ 尚無可用的 AI 服務（{reason}）。理解層仍會顯示；"
              f"端到端執行請先在設定頁輸入 Claude API Key 並確認可連網。\n")
    conv = ""  # shared conversation so 4–6 carry context
    for i, cmd in enumerate(COMMANDS, 1):
        print("=" * 70)
        print(f"{i}. {cmd}")
        # Understanding (offline, always shown)
        und = u.understand(cmd, context={})
        print("  理解："
              f"intent={und['intent']} risk={und['risk_level']} "
              f"clarify={und['clarification_required']} conf={und['confidence']}")
        if und["entities"]:
            print("  實體：" + json.dumps(und["entities"], ensure_ascii=False))
        if und["missing_information"]:
            print("  缺漏：" + json.dumps(und["missing_information"], ensure_ascii=False))
        # Real run (needs provider + network). Resilient: one failure won't abort.
        try:
            res = agent_router.handle_chat(cmd, conv)
        except Exception as e:  # noqa: BLE001
            print(f"  ✗ 執行發生例外：{type(e).__name__}: {e}")
            continue
        conv = res.get("conversation_id", conv)
        print(f"  狀態：{res.get('status')}")
        print("  回覆：" + (res.get("display_text") or res.get("friendly_message") or ""))
        if res.get("speakable_text"):
            print("  口說：" + res["speakable_text"])
        m = res.get("metrics") or {}
        if m:
            print(f"  指標：首回 {m.get('time_to_first_response_ms','-')}ms / "
                  f"總 {m.get('total_elapsed_ms','-')}ms / 輪 {m.get('llm_rounds','-')} / "
                  f"工具 {m.get('tool_calls','-')} / 重試 {m.get('retries',0)}")
        if res.get("confirmation"):
            print("  ⏸ 需要確認：" + str(res["confirmation"].get("summary", "")))
    print("=" * 70)
    print("完成。請檢視：理解是否正確、是否只在必要時追問、回覆是否自然、"
          "高風險（刪檔）是否要求確認、是否產生 speakable_text。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
