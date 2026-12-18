# 小言 AI 安裝檔（Windows / Inno Setup）

可重現的安裝檔建置。產物 `XiaoyanAI-Setup.exe`：繁體中文安裝精靈、桌面＋開始選單捷徑、
安裝完自動啟動（會浮出對話球）。

## 建置

需先安裝 [Inno Setup 6](https://jrsoftware.org/isdl.php)。

```powershell
# 未簽署（會有 SmartScreen「不明發行者」警告）
.\build.ps1

# 簽署（去除 SmartScreen 警告，需要你購買的憑證）
.\build.ps1 -Pfx C:\path\to\cert.pfx -PfxPassword '你的密碼'
```

`build.ps1` 會：組裝 payload（排除 .venv/.git/runtime/快取）→ 用 `ChineseTraditional.isl`
編譯 → 可選簽署 → 佈到 `..\..\xiaoyan-web\downloads\XiaoyanAI-Setup.exe`。

## 簽署（去除 SmartScreen 警告）

未簽署的安裝檔，使用者第一次執行會看到藍色「Windows 已保護您的電腦／不明發行者」警告。
要消除它需要 **程式碼簽章憑證（Code Signing Certificate）**——這是**付費**且**綁定你／公司身分**
的東西，我（AI）無法代購或代辦。

**你要做的：**

1. **買憑證**（擇一）：
   - **OV（標準）**：約 US$150–400/年。SmartScreen 信譽要累積一段下載量才會完全消警告。
     供應商：Sectigo、DigiCert、SSL.com、Certum（Certum 對個人/小團隊較便宜）。
   - **EV（延伸驗證）**：約 US$250–600/年，**立即**獲得 SmartScreen 信譽（無累積期），
     但憑證存在硬體 USB token / 雲端 HSM。要「裝好就零警告」選這個。
2. **裝 signtool**：安裝 [Windows SDK](https://developer.microsoft.com/windows/downloads/windows-sdk/)，
   勾「Windows SDK Signing Tools」即可（不需整包 Visual Studio）。
3. **拿到 .pfx**（OV）或依供應商指示用 token（EV），然後：
   ```powershell
   .\build.ps1 -Pfx cert.pfx -PfxPassword '密碼'
   # 或單獨簽既有檔：.\sign.ps1 -Exe XiaoyanAI-Setup.exe -Pfx cert.pfx -PfxPassword '密碼'
   ```

`sign.ps1` 會用 SHA-256＋時間戳（DigiCert timestamp）簽署並驗證。EV token 通常改用
`/sha1 <憑證指紋>` 或供應商 KSP，屆時把 `sign.ps1` 的 `/f $Pfx` 換成 token 參數即可。

## 檔案

- `xiaoyan.iss` — Inno Setup 腳本（Build 目錄由 `build.ps1` 以 `/DBuild` 傳入）
- `build.ps1` — 組裝 payload + 編譯 +（可選）簽署 + 佈署
- `sign.ps1` — 用 .pfx 簽署任意 exe
- `xiaoyan.ico` — 應用程式/捷徑/安裝檔圖示
- `ChineseTraditional.isl` — 繁體中文安裝精靈語言檔（Inno Setup 官方）
- `build/` — 建置產物（git 忽略）
