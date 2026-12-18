# 用程式碼簽章憑證簽署一個 .exe(去除 Windows SmartScreen「不明發行者」警告)。
# 需要:① 你購買的程式碼簽章憑證 .pfx  ② signtool.exe(隨 Windows SDK 安裝)。
# 用法:  .\sign.ps1 -Exe XiaoyanAI-Setup.exe -Pfx cert.pfx -PfxPassword '你的密碼'
param(
  [Parameter(Mandatory)][string]$Exe,
  [Parameter(Mandatory)][string]$Pfx,
  [string]$PfxPassword,
  [string]$Timestamp = "http://timestamp.digicert.com"
)
$ErrorActionPreference = "Stop"
if (-not (Test-Path $Exe)) { throw "找不到要簽署的檔案:$Exe" }
if (-not (Test-Path $Pfx)) { throw "找不到憑證:$Pfx" }

$st = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin" -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
      Where-Object { $_.FullName -match 'x64' } | Select-Object -First 1
if (-not $st) { throw "找不到 signtool.exe — 請安裝 Windows SDK(勾選 Windows App Certification/Signing Tools)。" }

$args = @("sign", "/fd", "sha256", "/tr", $Timestamp, "/td", "sha256", "/f", $Pfx)
if ($PfxPassword) { $args += @("/p", $PfxPassword) }
$args += $Exe
& $st.FullName @args
& $st.FullName verify /pa $Exe
Write-Output "signed + verified: $Exe"

