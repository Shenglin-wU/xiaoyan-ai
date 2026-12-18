# 小言 AI Companion 擴充套件

讓小言在你**平常使用、已登入的正常 Chrome / Edge** 中操作已授權的分頁，**不需要 CDP、不需要 Chrome for Testing、不需要 remote debugging**。

## 安裝（一次性）

1. 開啟 `chrome://extensions`（Edge 用 `edge://extensions`）。
2. 右上角開啟「開發人員模式」。
3. 點「載入未封裝項目」，選擇此資料夾：`newxiaoyan/extension`。
4. 小言服務啟動後（`http://127.0.0.1:8800`），擴充套件圖示會顯示 `ON`，表示已連線。

## 它做什麼 / 不做什麼

- 只透過 **localhost（127.0.0.1:8800）** 與小言通信，並用**短期 session token** 驗證。
- 只在小言**為目前任務請求時**，讀取**指定／作用中分頁**的：
  - 可操作元素（按鈕、連結、輸入框、影片、分頁）與其位置、文字、是否可見/可用。
  - 媒體狀態（playing / paused / current_time / duration）。
  - 可授權的分頁清單（用於重用既有 YouTube/Facebook/實價登錄/Gmail 分頁、保護小言AI控制頁）。
- **不會**讀取或傳送密碼（密碼欄位的值一律不讀）、**不匯出 Cookie**、**不讀取密碼管理器**、**不長期上傳整頁內容**、**不監控未授權分頁**、**不把資料送到第三方**。

## 運作優先順序

小言操作正常瀏覽器時：Extension（本套件）→ Windows UIA → 同一瀏覽器的可選 CDP → Vision → 座標 → 誠實停止。本套件是**主要**的頁面理解管道；Vision 只是補位。
