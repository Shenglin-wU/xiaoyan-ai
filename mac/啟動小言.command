#!/bin/bash
# 小言 AI — macOS 啟動器(雙擊即可)。第一次會自動建立環境。
cd "$(dirname "$0")/.." || exit 1

if [ ! -d .venv ]; then
  echo "第一次啟動，建立環境中（需要 Python 3.11+）…"
  python3 -m venv .venv || { echo "建立 venv 失敗，請先安裝 Python 3.11"; read -r; exit 1; }
  ./.venv/bin/python -m pip install --upgrade pip
  ./.venv/bin/python -m pip install -r requirements.txt || { echo "安裝套件失敗"; read -r; exit 1; }
  ./.venv/bin/python -m playwright install chromium
fi

echo "小言啟動中…  介面: http://127.0.0.1:8800"
echo "（第一次操作桌面/瀏覽器時，macOS 會要求『輔助使用』與『螢幕錄製』權限，請到"
echo "  系統設定 → 隱私權與安全性 允許小言）"
exec ./.venv/bin/python -m app.runtime.supervisor
