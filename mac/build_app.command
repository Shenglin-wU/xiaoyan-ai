#!/bin/bash
# 把小言打包成 macOS .app(PyInstaller)。**必須在真 Mac 上執行與驗證。**
#
# 現況/誠實提醒:
# - 小言是多行程架構(supervisor 會用 `python -m uvicorn` / `python -m app.orb` 生子行程)。
#   打包成單一 .app 後 sys.executable 會變成 App 本體,`-m` 子行程需改成呼叫凍結後的進入點——
#   這需要在 Mac 上實測調整(見 docs/MAC_PORT.md 增量 9)。
# - Playwright 的 Chromium 不會被打包;第一次執行時仍以 `playwright install chromium` 下載。
# - 簽章(codesign)與公證(notarytool)是另外的步驟,對外散佈才需要。
#
# 目前對外散佈的「正式安裝檔」是 Windows 版(Inno Setup 的乾淨 Setup.exe);Mac 版建議先用
# 原始碼 + `mac/啟動小言.command` 執行,待這支腳本在真 Mac 驗證通過再改為 .app/.dmg。
set -e
cd "$(dirname "$0")/.." || exit 1

if [ ! -d .venv ]; then
  echo "請先執行 mac/啟動小言.command 建立環境"; exit 1
fi
./.venv/bin/python -m pip install pyinstaller

# 進入點:啟動 supervisor。--windowed 讓它不開終端機視窗。
./.venv/bin/python -m PyInstaller \
  --name "小言AI" \
  --windowed \
  --noconfirm \
  --collect-all app \
  --hidden-import app.main \
  --osx-bundle-identifier com.xiaoyan.app \
  -c app/runtime/supervisor.py

echo
echo "若成功,產物在 dist/小言AI.app"
echo "（首次執行仍會下載 Chromium;frozen 子行程 spawn 需在 Mac 實測調整。）"
read -r
