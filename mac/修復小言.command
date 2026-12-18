#!/bin/bash
# 重建環境(保留你的資料 runtime/)。當套件壞掉或升級後用。
cd "$(dirname "$0")/.." || exit 1
echo "停止服務並重建環境中…"
./.venv/bin/python -m app.runtime.control stop 2>/dev/null
rm -rf .venv
python3 -m venv .venv || { echo "建立 venv 失敗，請先安裝 Python 3.11"; read -r; exit 1; }
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m playwright install chromium
echo "完成。可以再雙擊『啟動小言』了。"
read -r
