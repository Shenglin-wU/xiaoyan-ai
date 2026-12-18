"""View what 小言 has LEARNED from real runs: per-(situation, action) success/fail and
the recent experience log. Run after some real operations to see it getting smarter.

Usage:
    .venv\\Scripts\\python scripts\\view_experience.py            # aggregate, worst-first
    .venv\\Scripts\\python scripts\\view_experience.py log 30     # last 30 raw entries
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import experience_memory as exp


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "log":
        n = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 30
        rows = exp.timeline(limit=n)
        if not rows:
            print("（經驗 log 是空的；先在實機跑幾次操作再看。）")
            return 0
        print(f"=== 最近 {len(rows)} 筆經驗（依時間） ===")
        for e in rows:
            ok = "�MISS✗" if e.get("success") is False else ("✓OK" if e.get("success") else "·")
            print(f"  [{ok}] {e.get('situation')} | {e.get('action')} -> {e.get('outcome')}")
        return 0

    rows = exp.summary()
    if not rows:
        print("（經驗庫是空的；先在實機跑幾次操作再看。）")
        print(f"經驗庫位置：{exp._store_path()}")
        return 0
    print(f"=== 小言學到的經驗（{len(rows)} 種情境×做法，最差優先） 位置：{exp._store_path()} ===")
    for e in rows:
        flag = "  ⟵ 使用者糾正" if e.get("last_outcome") == "user_rejected" else (
            "  ⟵ 使用者確認" if e.get("last_outcome") == "user_confirmed" else "")
        print(f"  prior={e['prior']:+.2f}  n={e['n']} (成功{e['success']}/失敗{e['fail']})  "
              f"最後={e['last_outcome']!r}{flag}")
        print(f"        情境={e['situation']}  做法={e['action']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
