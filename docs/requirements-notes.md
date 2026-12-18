# requirements.txt notes (中文說明)

`requirements.txt` 一律維持 **ASCII-only**：pip 在 Windows 上可能以非 UTF-8 的主控台
編碼（例如 cp950）讀取它，若檔內有中文／全形標點／em-dash（—）／箭頭（→）／emoji，
就會出現 `UnicodeDecodeError: 'cp950' codec can't decode ...`，導致安裝中斷、小言無法啟動。
所以套件清單裡只放「套件名稱、版本條件、英文註解」，中文說明放這裡。

## 各套件用途
- **fastapi / uvicorn / jinja2 / python-multipart**：Web 伺服器與 UI。
- **sqlmodel / pydantic / pydantic-settings**：資料模型與設定。
- **keyring / cryptography**：API Key 等機密儲存（OS keyring，不進 DB/log）。
- **anthropic / openai**：LLM 工具呼叫提供者。
- **playwright**：瀏覽器驅動（isolated/CDP/CI 模式才用 bundled Chromium；正式預設走 existing_uia）。
- **comtypes**（Windows）：UIA 無障礙樹，讀取正常瀏覽器頁面內容（無需擴充/CDP）。
- **truststore**：讓 TLS 改用 OS 系統憑證庫，解決公司／防毒（如 Avast）MITM 根憑證問題。
  - 若無法安裝（pip 本身被 TLS 擋住），啟動器會改用 `scripts/win_ca_bundle.py` 從 Windows
    憑證庫產生 CA bundle 並以 `PIP_CERT` 提供給 pip——**不使用 `--trusted-host`、不關閉 SSL 驗證**。
- **pillow**：低資源 CPU 視覺定位（可選；無則退回 .NET System.Drawing）。
- **python-docx / openpyxl / pypdf**：文件工具（Phase 2，已安裝未公開）。
- **pytest / httpx**：測試。

## 不得加入主 .venv
重型語音／GPU 依賴（torch、cosyvoice、gpt-sovits）不得放進主 `.venv`，請放獨立 runtime
（`runtime/voice_engines/...`）。
