# 小言 AI 正式版上線前檢查清單

這份清單用於每次 Windows 安裝檔上線前。腳本通過不等於正式上線，必須再做乾淨電腦實測。

## 1. 建置前

- `python scripts\release_readiness.py`
- `python scripts\check_bootstrap_files.py`
- `python scripts\architecture_health_check.py`
- `python -m pytest tests\unit\test_release_readiness.py tests\unit\test_runtime_diagnostic_bundle.py tests\unit\test_orb_updater.py tests\unit\test_transcript_normalizer.py`

## 2. 建置

- `python scripts\build_release.py`
- `python scripts\release_readiness.py --zip dist\newxiaoyan-clean.zip`
- `python scripts\package_coldstart_smoke.py --zip dist\newxiaoyan-clean.zip`
- `python scripts\build_installer.py`

確認：

- `dist\XiaoyanAI-Setup.exe` 存在。
- `dist\XiaoyanAI-Setup.sha256` 與官網環境變數一致。
- `dist\installer-report.json` 裡 `ok=true`。
- 目前先以 SHA256 驗證、GitHub Release 來源與官網安裝教學控管下載流程。

## 3. 乾淨 Windows 實測

在另一台沒有開發環境的 Windows 電腦測：

- 安裝：雙擊 `XiaoyanAI-Setup.exe`，不應要求開 CMD 操作。
- 第一次啟動：若語音套件下載失敗，應可重試或略過語音先進入小言。
- 啟動：桌面應有「小言 AI」捷徑，點擊後小言球會出現。
- 登入：使用官網註冊帳號登入小言球，不能再出現官網可登入但球不能登入。
- 語音：叫小言名字 + 早安，文字應出現，低信心時應要求確認。
- 麥克風：輸入或說「語音診斷」，確認麥克風/底噪/辨識狀態。
- YouTube：說「開啟 YouTube 播放熱血音樂」，應合併成單一指令。
- PDF：請小言把一段文字整理成 PDF，下載檔應是 PDF，不是 DOCX。
- 診斷包：輸入「建立小言診斷包」，確認產生 JSON。
- 更新：若官網版本較新，應先提示版本差異與 SHA256 驗證，再由使用者同意更新。
- 解除安裝：解除安裝後小言球與背景服務不能殘留。

## 4. 實測腳本

安裝後可在小言安裝資料夾執行：

```powershell
python scripts\production_smoke_check.py
```

## Automated acceptance report

Run the source/package acceptance suite before publishing an installer:

```powershell
python scripts\production_acceptance.py --zip dist\newxiaoyan-clean.zip
```

The package gate also replaces the whole application tree and verifies that
login state, assistant name, user title, memory, and preferences survive while
the snapshot contains no raw identity, token, or memory values.

Run this on an installed test PC to include the live local runtime probes:

```powershell
python scripts\production_acceptance.py --installed
```

The report keeps manual evidence separate. Physical microphone checks, real
Windows sleep/resume, signed-in web tools, clean-machine install, update, and
uninstall are never marked passed by source-level automation.

## Structured physical evidence

After completing one physical check, first review the screenshot or diagnostic
file and remove Email, tokens, API keys, passwords, full paths, and private chat
content. Then create a release-bound record on that test PC:

```powershell
.venv\Scripts\python scripts\record_field_acceptance.py `
  --check physical_microphone_stt_tts `
  --result pass `
  --installer "$env:USERPROFILE\Downloads\XiaoyanAI-Setup.exe" `
  --evidence-file "C:\redacted\microphone-test.txt" `
  --summary "實體麥克風校準、辨識與語音播放均通過" `
  --confirm-redacted
```

Copy the complete `reports\field-evidence-records` folder back to the release
workspace. Do not edit the JSON records. The formal gate verifies the release
version, installer SHA256, Windows build, timestamp, attachment size, and
attachment SHA256. A missing or modified attachment does not count.

## Local computer and LINE operation evidence

Before a public installer is treated as ready, collect focused product HTTP
evidence for ordinary local actions:

- Open a local folder.
- Open a local file.
- Open LINE.
- Read the currently visible LINE conversation without exposing message
  content in the report.
- Draft a LINE reply without sending it.

Run the safe focused session while Xiaoyan is running:

```powershell
python scripts\local_operation_field_session.py --operator-confirm
python scripts\local_operation_field_readiness.py
```

Only test actual LINE sending in a disposable chat, and only with the explicit
send flags:

```powershell
python scripts\local_operation_field_session.py --operator-confirm --include-send --i-understand-line-send
python scripts\local_operation_field_readiness.py
```

The generated readiness report stores task ids, routes, statuses, and timings
only. It must not store LINE message text, prompts, accounts, URLs, full local
paths, tokens, or payloads.

## Overnight standby monitor

Leave Xiaoyan running, then start:

```powershell
python scripts\standby_soak_test.py --hours 8 --interval 30
```

The JSON report records runtime outages, keepalive failures, sampling gaps that
indicate sleep/resume, and whether the service recovered after the gap.

腳本會產生 `production-smoke-report.json`。這不會取代手動語音/YouTube/PDF/解除安裝測試。
