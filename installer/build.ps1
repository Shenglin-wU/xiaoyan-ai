# 建置小言 AI 安裝檔(Inno Setup)。可選簽署。
# 用法:
#   .\build.ps1                              # 建未簽署安裝檔,佈到官網下載資料夾
#   .\build.ps1 -Pfx cert.pfx -PfxPassword x # 同時用程式碼簽章憑證簽署(去 SmartScreen 警告)
param(
  [string]$Pfx,
  [string]$PfxPassword,
  [string]$Out = "$PSScriptRoot\..\..\xiaoyan-web\downloads"
)
$ErrorActionPreference = "Stop"
$root  = (Resolve-Path "$PSScriptRoot\..").Path
$build = Join-Path $PSScriptRoot "build"
$iscc  = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { throw "找不到 ISCC.exe — 請先安裝 Inno Setup 6。" }

# 1) 組裝 build\payload\newxiaoyan(允許清單:只收執行真正需要的,
#    自然排除 .venv/.git/runtime/tests/dist/vision_trace_*/settings_debug 等除錯與開發產物)
$payload = Join-Path $build "payload\newxiaoyan"
if (Test-Path $payload) { Remove-Item $payload -Recurse -Force }
New-Item -ItemType Directory -Force $payload | Out-Null
$include = @("app", "scripts", "docs", "requirements.txt",
             "tool_contract_manifest.json", "README.md", "CLAUDE.md", "THIRD_PARTY_NOTICES.md")
foreach ($it in $include) { $s = Join-Path $root $it; if (Test-Path $s) { Copy-Item $s $payload -Recurse -Force } }
Get-ChildItem $root -Filter *.bat | Copy-Item -Destination $payload -Force
Get-ChildItem $payload -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item "$PSScriptRoot\xiaoyan.ico" $build -Force
Copy-Item "$PSScriptRoot\ChineseTraditional.isl" $build -Force

# 2) 編譯
& $iscc "/DBuild=$build" "$PSScriptRoot\xiaoyan.iss" | Select-Object -Last 2
$exe = Join-Path $build "XiaoyanAI-Setup.exe"
if (-not (Test-Path $exe)) { throw "編譯失敗:找不到 $exe" }

# 3) 簽署(可選)
if ($Pfx) { & "$PSScriptRoot\sign.ps1" -Exe $exe -Pfx $Pfx -PfxPassword $PfxPassword }

# 4) 佈署到官網下載資料夾
if ($Out -and (Test-Path $Out)) {
  Copy-Item $exe (Join-Path $Out "XiaoyanAI-Setup.exe") -Force
  Write-Output "deployed -> $Out\XiaoyanAI-Setup.exe"
}
$f = Get-Item $exe
Write-Output ("built: {0}  ({1:N1} MB)" -f $exe, ($f.Length/1MB))


