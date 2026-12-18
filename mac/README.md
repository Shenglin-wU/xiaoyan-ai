# 小言 AI — macOS 版（Apple Silicon）

小言的 Mac 版與 Windows 版**同一套程式碼**，用 `app/hostos` 依系統選後端（Windows 走 Win32、
macOS 走 AppleScript/內建工具）。這個資料夾放 Mac 專用的啟動器與說明。

> 現況：大腦（伺服器）、官網、瀏覽器（Playwright）、對話球、剪貼簿、語音（`say`）、桌面控制
> （AppleScript）、開機自動啟動（launchd）都已就緒。**這些 Mac 原生部分在開發機（Windows）上
> 只做了模擬＋單元測試，真的能不能用需要你在 Mac 上跑過並授權權限後才算數。**

## 需求
- macOS（Apple Silicon）
- Python 3.11 以上（`python3 --version` 確認；沒有的話到 python.org 或用 Homebrew `brew install python@3.11`）

## 第一次啟動
1. 打開「終端機」到專案資料夾，先給啟動器執行權限（只需一次）：
   ```bash
   chmod +x mac/*.command
   ```
2. 在 Finder **雙擊** `mac/啟動小言.command`（第一次會自動建立環境、下載 Chromium，需幾分鐘）。
   - 若被 Gatekeeper 擋：對著檔案**按右鍵 → 打開**，再確認一次。
3. 啟動後小言在背景跑（`http://127.0.0.1:8800`），桌面對話球會出現。

## 權限（重要）
小言要操作你的電腦，macOS 會要求授權。第一次用到時到
**系統設定 → 隱私權與安全性** 允許：
- **輔助使用（Accessibility）**：控制視窗、打字、按鍵、開啟 App
- **螢幕錄製（Screen Recording）**：截圖 / 看畫面

沒授權時，小言會誠實回報「需要在輔助使用允許小言控制電腦」，不會假裝成功。

## 其他啟動器
- `停止小言.command`：停背景服務
- `修復小言.command`：重建環境（保留你的資料 `runtime/`）
- `啟用開機自動啟動.command` / `停用開機自動啟動.command`：登入時自動啟動（launchd LaunchAgent，
  裝在 `~/Library/LaunchAgents/com.xiaoyan.supervisor.plist`，不需要管理員）

## 打包成 .app / .dmg（尚未完成）
目前 Mac 版是「原始碼直接跑」（雙擊 `啟動小言.command`）。打包成單一 `.app` + `.dmg`
（py2app/PyInstaller + 簽章 + 公證）是後續工作，需要在真 Mac 上建置與驗證——見專案
`docs/MAC_PORT.md` 增量 (9)。

## 語音（可選）
系統內建 `say` 已可讓小言「開口說話」，不需額外安裝。若要更好的語音辨識（STT）與神經語音，
再另外安裝 `faster-whisper` / `sounddevice` 等（跨平台，pip 安裝）。
