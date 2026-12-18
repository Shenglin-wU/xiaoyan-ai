"""真機測試：背景待命喚醒詞偵測（Stage 1）。

讀使用者為小言取的名字（設定 assistant_nickname，預設「小言」），開麥克風即時聆聽，
**喊出那個名字** 就會印出偵測結果。這是「喊名字能被偵測」的單獨驗證，尚未接 Agent。

用法（專案根目錄）：
    .venv\\Scripts\\python scripts\\test_wake_word.py
    .venv\\Scripts\\python scripts\\test_wake_word.py --name 小美   # 臨時指定喚醒詞

按 Ctrl+C 結束。這支腳本只在前景跑、看得見，不是常駐背景服務。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.voice.wakeword import kws_bridge  # noqa: E402


def _assistant_name() -> "str | None":
    """The configured assistant name (= the wake word). Returns None only if the DB is
    unreachable (caller then requires --name). When no VALID custom name is stored — the
    row is absent OR its JSON value is corrupt (get_setting returns the default in BOTH
    cases) — it falls back to the product default 「小言」 but SAYS SO out loud, so 小言 is
    never used silently."""
    try:
        from app.db import database

        database.init_db()
        # Sentinel default distinguishes "valid custom name" from "absent-or-corrupt"
        # (both of which make get_setting return its default), so the 小言 fallback is
        # explicit, not silent.
        sentinel = "\x00__no_name__"
        stored = database.get_setting("assistant_nickname", sentinel)
        # Valid custom name = a non-empty STRING. Sentinel (row absent / corrupt JSON) OR a
        # non-string value (null/123/true/[] — legal JSON but not a name) → no valid name.
        if stored == sentinel or not isinstance(stored, str) or not stored.strip():
            print("（未設定有效的自訂名字，使用預設喚醒詞「小言」）")
            return "小言"
        return stored.strip()
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ 讀不到設定（{type(e).__name__}），無法得知小言的名字。請用 --name 指定喚醒詞。")
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="", help="臨時指定喚醒詞（預設讀設定的小言名字）")
    args = ap.parse_args()

    name = args.name.strip() or _assistant_name()
    if not name:
        return 1                     # settings unreadable and no --name → honest stop, no 小言
    if not kws_bridge.live_available():
        print("❌ KWS 引擎尚未就緒（缺隔離 venv／worker／模型）。請先安裝語音引擎。")
        return 1

    print(f"🎤 待命中——請對著麥克風喊：「{name}」（按 Ctrl+C 結束）")
    print("   （偵測在本機進行，不上傳；這是單獨測試，還沒接到任務執行）\n")

    cmd = kws_bridge.live_command(name)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", env=env)
    except Exception as e:  # noqa: BLE001
        print(f"❌ 無法啟動偵測程序：{type(e).__name__}: {e}")
        return 1

    hits = 0
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            kind = ev.get("event")
            if kind == "ready":
                print(f"·引擎就緒（喚醒詞 token：{ev.get('tokens')}）")
            elif kind == "listening":
                print("·麥克風已開，開始聆聽…\n")
            elif kind == "wake":
                hits += 1
                print(f"✅ 第 {hits} 次：聽到了！偵測到「{ev.get('keyword')}」")
            elif kind == "error":
                print(f"❌ 偵測程序回報錯誤：{ev.get('error')}")
                break
    except KeyboardInterrupt:
        print("\n（結束）")
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()

    print(f"\n共偵測到 {hits} 次喚醒詞。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
