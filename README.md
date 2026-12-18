# 小言 AI（Xiaoyan AI）

**中文** | [English](README.en.md)

小言是一個住在 Windows 電腦上的 AI 管家。你用一句話告訴它要做什麼，它就自己操作瀏覽器、檔案、Office 文件和常用程式，把事情從頭做到尾，做完再回報。它不會假裝做完。

這個 repo 是小言的**完整原始碼**，以 MIT 授權開源。從大腦迴圈、瀏覽器與桌面操控、視覺、語音、小言球，到社群經營、影片剪輯和各種日常工具，全部都在這裡。

只想要其中幾個能單獨使用的功能？例如詐騙檢查、電子發票解析、防手震、Windows OCR，可以直接用 [xiaoyan-skills](https://github.com/Shenglin-wU/xiaoyan-skills)。那裡每個技能都整理成獨立套件，附中英文說明。

---

## 小言能做什麼

| 類別 | 能力 |
|---|---|
| 操作電腦 | 用使用者**平常登入的 Chrome / Edge** 開網頁、填表單、選下拉選單、上傳檔案、按按鈕並確認結果；用 Windows UI Automation 操作桌面程式（記事本、LINE、Office 等）；圈選畫面提問 |
| 視覺 | 看不懂網頁結構時，截圖交給視覺模型，在截圖上標出編號（Set-of-Mark），再換算成正確的螢幕座標（處理 DPI）去點；點完會確認畫面真的有變化 |
| 檔案與文件 | 搜尋、整理、改名、分類檔案（可以復原）；讀 Word / Excel / PDF / PPT / ODF；製作 Excel、Word、簡報（依內容自己設計版面，不套固定模板）；轉 PDF；把整個資料夾的文件建成索引來回答問題 |
| 影片與圖片 | 剪輯短影音（找出精華、字幕、轉場、音效、封面、配樂、防手震、降噪、剪掉講錯的地方）；一句話做出整支影片；翻譯和配音；畫圖、海報、QR Code；照片轉印刷品質 |
| 語音 | 叫名字喚醒、聲紋只聽主人的聲音、雙辨識引擎、隨時打斷；講話快慢會自動適應；把語音辨識的口誤改回來 |
| 社群 | 在 Facebook 粉專、個人頁、Threads、Instagram 寫文、排程、回留言；操作速度有上限；發文前一定先問主人 |
| 日常 | 天氣、匯率、股價、行事曆、提醒、晨間簡報、發票對獎、詐騙訊息檢查、房貸與所得稅試算、農曆換算、Gmail 整理、電腦空間清理、防毒檢查 |
| 記憶與學習 | 記住主人說過的事實與規則（有版本，可以還原）；從被糾正的經驗學習；把常做的事記成技能或工作流 |
| 背景工作 | 開機常駐、排程任務、長期交辦（例如每天準備一篇貼文）、手機或 LINE 遠端下指令 |

## 設計原則

- **只有一條執行路徑。** `/api/chat` → 路由器 → **唯一的** Agent 迴圈 → 工具登錄表 → 本機安全檢查 → 執行 → 驗證 → 回覆。沒有固定流程，也沒有第二套迴圈。
- **AI 負責想，本機負責做和把關。** 語言模型決定要做什麼。工具、安全檢查、確認、執行後的驗證都在本機。風險判斷永遠不交給 AI。
- **不假裝成功。** 每個工具都會回報「有沒有執行」和「有沒有真的看到效果」這兩件事。沒有證據，就不說完成。
- **工具要通過完整契約才會開放給 AI 使用。** 條件包括：有定義、有對應程式、有能力檢查、有整合測試的證據。沒做完的工具不會讓 AI 看到。
- **對外的動作一定先問。** 發文、寄信、付款、刪除、覆蓋檔案都要主人當下同意。小言不會替人輸入密碼或驗證碼，也不會繞過安全驗證。

架構細節見 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)、[docs/CANONICAL_MODULES.md](docs/CANONICAL_MODULES.md) 和 [docs/project_plan.md](docs/project_plan.md)。

## 從原始碼執行（Windows）

需要 Python 3.11。

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8800
```

開啟 http://127.0.0.1:8800 ，到「設定」貼上你自己的 AI 金鑰（Gemini、OpenAI、Claude 或 OpenRouter）。金鑰只存在這台電腦的 Windows 認證管理員裡。

- **語音**：另外安裝 `requirements-voice.txt`。
- **桌面上的小言球**：執行 `python -m app.orb`。小言球預設要登入小言官網的會員帳號；自己架設時，可以用環境變數 `XIAOYAN_SITE_URL` 指向你自己的網站。
- **macOS**：見 [docs/MAC_PORT.md](docs/MAC_PORT.md)。部分功能只支援 Windows，例如 UI Automation、Windows OCR 和人臉偵測。

給一般使用者的操作說明在 [docs/USER_GUIDE.md](docs/USER_GUIDE.md)。

## 目錄

| 路徑 | 內容 |
|---|---|
| `app/agent/` | 大腦：理解、路由、Agent 迴圈、安全、確認、回覆、記憶 |
| `app/tools/` | 每個工具的定義（schema、對應、處理程式）與登錄表 |
| `app/browser/` | 操作使用者平常的瀏覽器：UI Automation、視覺、點擊、驗證 |
| `app/desktop/` | Windows 桌面操作：視窗、鍵盤、滑鼠、截圖 |
| `app/media/` | 影片、圖片、聲音處理 |
| `app/voice/`、`app/orb/` | 語音辨識與合成、聲紋、桌面小言球 |
| `app/social/`、`app/assignments/` | 社群經營、長期交辦 |
| `app/files/`、`app/routines/`、`app/mail/` | 檔案、排程與提醒、Gmail |
| `app/safety/`、`app/security/` | 密碼與驗證碼保護、帳號安全暫停、金鑰保存 |
| `tests/unit/` | 離線單元測試 |
| `tests/integration/` | 會操作真實桌面與瀏覽器的整合測試（請在自己的測試電腦上跑） |
| `scripts/` | 打包、基準測試、真機測試工具 |

## 測試

```bash
.venv\Scripts\python -m pytest tests/unit
```

`tests/integration/` 會真的開瀏覽器、按鍵盤滑鼠，請在可以被操作的測試電腦上執行。

目前已知有 109 個單元測試沒有通過，都列在 [tests/known_failures.txt](tests/known_failures.txt)，並自動標成 xfail，原因各自寫明。有些是開發分支上原本就存在的問題，有些需要讀取沒有公開的開發紀錄或建置檔才能跑。

## 這份開源版本沒有包含的東西

- **開發歷史**：git 紀錄裡有大量個人資料，所以這裡是全新的第一個版本。
- **開發日誌和真機測試紀錄**：例如對話內容、真實帳號和粉專的觀察紀錄、截圖。這些是個人紀錄，不是技術。引用這些紀錄的歷史驗收測試也一併移除。
- **任何金鑰、帳號和憑證**：使用者要自己準備 AI 金鑰；程式碼簽章憑證也不在這裡。

測試和範例裡的人名、店名、電話、地址全部是虛構的。

## 授權

MIT，見 [LICENSE](LICENSE)。第三方程式與素材的授權見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

歡迎提 issue 和 pull request。
