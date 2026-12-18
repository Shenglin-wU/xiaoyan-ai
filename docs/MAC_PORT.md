# 小言 AI — macOS 版移植計畫 / 進度

目標:做出 **Apple Silicon Mac** 可用的小言,功能與 Windows 版一致,**不覆蓋 Windows 版**。
做法:單一程式碼庫 + 平台抽象(`app/hostos` 判斷,`sys.platform` 選 `windows` / `darwin` 後端),
不是 fork、不是第二套核心。大腦(agent loop / registry / tools / 官網 / 瀏覽器)完全共用。

## 驗證限制(誠實)
開發機是 Windows,**無法在此真機驗證 macOS 原生控制**(Accessibility 權限、AXUIElement、Quartz)。
本文件標「Mac 待驗」的項目都是「已寫、Windows 上以模擬/單元測試驗證,但需在真 Mac 上跑過才算完成」。
小言不得以 mock 冒充真機成功。

## 哪些本來就跨平台(Mac 幾乎不用改)
- 大腦:FastAPI server、agent loop、router、LLM providers(Claude/OpenAI/OpenRouter/Gemini)、
  understanding/planning/composer、技能 + 技能市集、artifacts。
- 官網:`xiaoyan-web`(Flask)——完全可攜。
- 瀏覽器:bundled Playwright Chromium——跨平台。
- 對話球外殼:Tkinter 本身可在 macOS 跑(但發光渲染依賴 Win32 layered window,見下)。

## 進度

### ✅ 已完成(Windows 驗證 + Mac 模擬)
- **(1) 跨平台底層 + 匯入安全** — `app/hostos`;`orb/layered.py`、`orb/tray.py` 的模組級
  `ctypes.windll` / `WINFUNCTYPE` 改為僅 Windows 綁定,非 Windows no-op。模擬 `sys.platform=darwin`
  可完整 import `app.main`。commit: 跨平台底層(1/n)。
- **(2) macOS 剪貼簿 + TTS** — clipboard 走 pbcopy/pbpaste;`macos_say` provider(系統 `say`→wav)
  與 Windows SAPI 同層保底;對話球 `voice_out` 在 Mac 走 `say`(可 barge-in)。commit: 跨平台底層(2/n)。

- **(3) macOS 桌面控制** ✅ 已完成(Mac 待驗) — `app/desktop/drivers/macos.py`(AppleScript/osascript +
  `open -a` + screencapture)+ `app/desktop/macos_worker.py`(同 Windows worker 的指令契約與回傳格式),
  `desktop/service` 依 `hostos.is_mac()` 選驅動。已支援:前景視窗 / 列視窗 / 開 App / 聚焦 / 置前 /
  打字 / 按鍵(含 cmd+c 等組合)/ 截圖;snapshot/set_text/click/list_apps 誠實回報尚未支援(需 AX 元素樹)。
  打字不假裝 verified(AppleScript 無法讀任意控制項文字);無輔助使用權限 → error_type=
  accessibility_permission_needed。純組裝邏輯已單元測試。真機需 Mac 開「輔助使用/螢幕錄製」驗證。
  commit: 跨平台底層(3/n)。

- **(4) 對話球在 Mac 的渲染** ✅ 已完成(Mac 待驗) — `app/orb/mac_render.py`:透明 Tk 視窗
  (`-transparent` + `systemTransparent`)+ Label 顯示 PIL RGBA 影像取代 Win32 layered window;
  脈動幀在主執行緒轉 ImageTk;模式淡化用視窗 `-alpha`;拖曳/選單事件綁到 Label。
  `orb/app.py` 以 `hostos.is_mac()` 分派,Windows 路徑不變。系統列(Mac 選單列)仍待做。
  真機需驗證透明合成與拖曳。commit: 跨平台底層(4/n)。
- **(8) launchd 開機自啟** ✅ 已完成(Mac 待驗) — 見上,commit(8+10)。
- **(10) 啟動器/依賴** ✅ 已完成 — `mac/*.command` 啟動器 + `mac/README`;base requirements 已跨平台
  (comtypes 限 win32)。commit(8+10)。

- **(6) 正常瀏覽器探索(Mac)** ✅ 已完成(Mac 待驗) — `system_browser_discovery` 新增 macOS 路徑:
  以 `/Applications/*.app` 判斷已安裝、執行中 App 名稱判斷是否在跑、LaunchServices 讀 https 預設瀏覽器
  (讀不到誠實回 None);不碰 cookie/密碼/profile。同 Windows 版結果形狀。**完整 Mac 瀏覽器「接管」
  (AppleScript 驅動 Safari/Chrome 讀頁面/點擊)仍是後續大工程**,這裡只做探索。commit: 跨平台底層(6/n)。

- **(5) 座標點擊** ✅ 已完成(Mac 待驗) — `macos.click_at/double_click_at/move_to` 用 `cliclick`
  (`brew install cliclick`);沒裝就誠實回 `coordinate_click_unavailable`(不假裝點了)。worker 新增
  `click_at` 指令供 vision 流程用;座標點擊不宣稱 verified(交給下一步觀察畫面)。commit(5+7+9)。
- **(7) STT / 音量偵測** ✅ 已滿足(Mac 待驗) — faster-whisper、sounddevice 本就跨平台(pip),
  `orb/voice_native` 在 Mac import OK;`windows_audio_session` 在非 Windows 已誠實回 `non_windows`
  → 改用畫面播放訊號;語音「開口說」已用 `say`。(Mac 原生 CoreAudio 音量後端為未來加分項。)
- **(9) 打包 .app / .dmg** ⚠️ 提供腳本,需真 Mac 建置 — `mac/build_app.command`(PyInstaller 骨架)。
  誠實:多行程 supervisor 的 frozen 子行程 spawn 需在 Mac 實測調整;簽章/公證另計。目前 Mac 建議
  原始碼 + `mac/啟動小言.command` 執行。**對外正式安裝檔仍是 Windows 版乾淨 Setup.exe。**

### ⏳ 待做(加分項)
- **系統列(menu bar)** — Mac 版對話球的選單列圖示(球已有右鍵選單,menu bar 為加分項)。
- **Mac .app/.dmg 真機建置 + 簽章公證**(增量 9 的真機部分)。
- **(5) 螢幕/視窗擷取 + 座標點擊** — `screencapture` + Quartz CoreGraphics(CGEvent)點擊/DPI 對應
  (Retina backing scale)。取代 `window_capture.py` / `dpi_scaling.py` / `mouse.py` 的 Win32 版。
- **(6) 正常瀏覽器接管** — Windows 走 UIA;Mac 改用 AppleScript 驅動 Safari/Chrome(`tell application`)
  + Accessibility。`system_browser_discovery` 讀 macOS 預設瀏覽器(LSCopyDefaultHandler / `defaults`)。
- **(7) STT/喚醒** — faster-whisper 跨平台(pip)。麥克風/音訊裝置在 Mac 用 sounddevice(可攜)。
  背景音量偵測 `windows_audio_session` 需 Mac 版(AVAudioEngine/CoreAudio)或退回時間/播放狀態判斷。
- **(8) 背景常駐 / 自動啟動** — Windows 是 Task Scheduler;Mac 改 **launchd LaunchAgent**(per-logon plist)。
  `runtime/service_manager`、`supervisor` 加 Mac 分支。
- **(9) 打包** — Windows 是 Inno Setup;Mac 用 **py2app / PyInstaller → .app → .dmg**(arm64),
  簽章/公證(notarization)視需要。金鑰/帳號同樣不入安裝檔。
- **(10) 啟動器/依賴** — Mac 用 `.command` 或 shell 腳本取代 `.bat`;`requirements-mac.txt`
  (不含 pywin32 之類;含 pyobjc 若採 Quartz)。

## 命名/慣例
- 平台分支只在 `app/hostos` 命名判斷;新程式用 `hostos.is_mac()` 而非散落的 `sys.platform` 字串。
- 每個 OS 專屬模組:模組載入不得呼叫該 OS 專屬 API(包在函式內或用 `_AVAILABLE` 守衛),
  這樣另一個平台 import 不會崩。
