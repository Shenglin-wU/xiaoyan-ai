"""真機測試：背景待命語音端到端（Stage 2）。

不開網頁。喊小言的名字 → 接著說指令 → 本地 whisper 轉文字 → 走同一個 Agent 執行 → 用喇叭念回覆。
全程本地、不上傳；只有「喊名字之後」那一小段指令會被錄音轉文字，環境語音只進喚醒詞偵測。

用法（專案根目錄）：
    .venv\\Scripts\\python scripts\\run_standby_voice.py
    .venv\\Scripts\\python scripts\\run_standby_voice.py --name 小安   # 臨時指定喚醒詞

按 Ctrl+C 結束。喚醒詞請用「可唸的中文名字」（純數字/英文可能無法轉成偵測用的拼音）。
這支腳本在前景跑、看得見，還不是常駐背景服務（那是 Stage 3 接開機自動啟動）。
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.voice import standby_service  # noqa: E402
from app.voice.wakeword import kws_bridge  # noqa: E402


def _assistant_name() -> "str | None":
    try:
        from app.db import database

        database.init_db()
        sentinel = "\x00__no_name__"
        stored = database.get_setting("assistant_nickname", sentinel)
        if stored == sentinel or not isinstance(stored, str) or not stored.strip():
            print("（未設定有效的自訂名字，使用預設喚醒詞「小言」）")
            return "小言"
        return stored.strip()
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ 讀不到設定（{type(e).__name__}），請用 --name 指定喚醒詞。")
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="", help="臨時指定喚醒詞（預設讀設定的小言名字）")
    args = ap.parse_args()

    name = args.name.strip() or _assistant_name()
    if not name:
        return 1
    if not kws_bridge.live_available():
        print("❌ KWS 引擎尚未就緒（缺隔離 venv／worker／模型）。")
        return 1

    print(f"🎤 背景待命中——喊「{name}」，聽到後接著說指令（例如：現在台北幾度）。")
    print("   全程本地、不上傳；按 Ctrl+C 結束。\n")

    svc = standby_service.StandbyVoiceService(
        name, on_state=lambda s: print(f"·狀態：{s}", flush=True))
    if not svc.start():
        print("❌ 無法啟動背景待命（引擎不可用或喚醒詞無法轉拼音，請改用中文名字）。")
        return 1

    stop = threading.Event()
    try:
        while not stop.is_set():
            time.sleep(0.5)
            if svc._thread and not svc._thread.is_alive():
                break
    except KeyboardInterrupt:
        print("\n（結束）")
    finally:
        svc.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
