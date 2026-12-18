# 小言 AI — 安全與風險筆記

本檔記錄一次風險/盲點審查(Claude Code + Codex 唯讀交叉審查)的結論:已修項目與尚存的
「已知並接受」風險。給後續維護者參考。

## 這次已修(2026-07)

### 安全(高)
- **瀏覽器上傳來源白名單**:`browser_upload_image` 現在只接受 artifact / uploads / 授權
  workspace 內的【圖片】檔,且擋掉禁止路徑(密鑰/.env/憑證/瀏覽器 profile)。
  (`safety.upload_source_allowed`)——防止 LLM 上傳任意本機檔。
- **手機閘道首次設定通行碼只限本機(localhost)**——區網裝置無法搶先設定 owner 通行碼。
- **簽章密鑰改為高熵、非路徑派生**:手機 session token 與 artifact 下載 token 的 HMAC 金鑰
  改用 `keystore.get_or_create_app_secret()`(存在 OS 金鑰庫/加密檔),不再用「安裝路徑 hash」——
  知道路徑不再能偽造 token。兩者 domain-separated。
- **Artifact 只索引安全根目錄內的檔**:`register_existing` 拒絕 workspace/artifact 外或禁止路徑的檔,
  避免帶敏感 `local_path` 的工具結果變成「任意檔下載器」。
- **桌面官網 token 有效期 90 天**(官網 `verify_desktop_token` 過期即刪);球端 token 檔設為
  只有本使用者可讀(Windows icacls / POSIX 0600)。

### 正確性 / 誠實性(中)
- **健康檢查誠實化**:連線探測對 429 回 `rate_limited`、5xx 回 `provider_unavailable`,不再把它們
  當成 `ok`(單一供應商下才不會把額度用完誤判成可用)。
- **發文驗證收緊**:成功訊息只認 toast/alert/aria-live/dialog 區塊內的【明確】字樣(不再掃整頁
  body 的泛用字);editor_cleared 只認夠大的主要編輯器——降低誤判成「已發布」。
- **`run_python` 誠實化**:`verified` 只在程式 exit 0 才為真(當機不算 verified),且明列沙箱邊界。
- **Gemini-only 收尾**:移除殘留的其他供應商文案/死碼;`ai_provider`/`ai_model` 一律走
  `provider_config`(鎖 gemini + gemini 前綴白名單),避免舊 DB 值造成 404/靜默失效。

### 部署(官網)
- 正式環境(`IS_PROD`)若用預設 `SECRET_KEY` → **拒絕啟動**(避免 session 可偽造、金鑰可解密)。
- SQLite 開 WAL + `busy_timeout`,降低多 worker 併發時的 `database is locked`。

## 已知並接受的風險 / 待辦

- **單一供應商(Gemini)= 單點故障**:Gemini 當機或額度用完會讓整個大腦停擺(會誠實停,並有
  429 退避重試)。這是產品決定;若要備援可讓使用者設第二把 Gemini 金鑰/專案。
- **`run_python` 沙箱**:`-I` 隔離 + 暫存目錄 + 逾時,但未封鎖網路/檔案系統;靠「高風險每次需
  確認」把關。要更嚴需 OS 級沙箱(未做)。
- **安裝檔未做程式碼簽章**:Windows SmartScreen / macOS Gatekeeper 會跳警告,使用者需手動略過。
  簽章需付費憑證。
- **Mac 版未真機驗證**:所有 macOS 原生碼只在 Windows 模擬 + 單元測試驗證,需在真 Apple Silicon
  上跑過並授權「輔助使用/螢幕錄製」才算完成(見 `docs/MAC_PORT.md`)。
- **官網走 SQLite**:小流量測試 OK;真有併發流量建議改 Postgres(見 `xiaoyan-web/DEPLOY.md`)。
- **工具契約 manifest 綁 `app.__version__`**:升版號但沒重跑整合測試會讓工具靜默停止公開;
  發版流程須重跑整合測試 + `manifest.record`。
