# Phase 0 live acceptance on LOCAL MOCK PAGES, run ONCE, in its own PowerShell window.
# Started only after the owner's go-ahead. ASCII only: no names are passed.
#   powershell -File scripts\acceptance\p0_live.ps1 -Round round6_20261209
# It opens a Chrome test window with its own profile folder inside the round folder, on
# pages served from this computer. No real site, no account, no AI. Nothing answers a
# question for the owner. Hands off the mouse and keyboard while it runs: if another
# window comes to the front the run stops by itself.
# To stop it: close this window, then
#   .venv\Scripts\python scripts\acceptance\p0_security_challenge_live.py stop
# with the same XIAOYAN_ACCEPTANCE_ROUND set.
param(
    [string]$Round = "",
    [switch]$Hold
)
$ErrorActionPreference = "Continue"
if ($Round -notmatch '^round\d+_\d{8}$') { throw "Round must look like round6_20261209" }
$env:XIAOYAN_ACCEPTANCE_ROUND = $Round
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$dir = Join-Path $root ("runtime\acceptance_" + $Round + "\p0")
New-Item -ItemType Directory -Force $dir | Out-Null
Write-Host ("Xiaoyan Phase 0 acceptance " + $Round + " - local mock pages only")
Write-Host "Please keep your hands off the mouse and keyboard until it is done."
& $py -X utf8 scripts\acceptance\p0_security_challenge_live.py run *> (Join-Path $dir "run_console.txt")
Write-Host ("First process ended with exit code " + $LASTEXITCODE)
if (Test-Path (Join-Path $dir "record.json")) {
    & $py -X utf8 scripts\acceptance\p0_security_challenge_live.py restart *> (Join-Path $dir "restart_console.txt")
    Write-Host ("Second process ended with exit code " + $LASTEXITCODE)
} else {
    Write-Host "No record.json: the run did not start (see preflight_failed.json or run_console.txt)."
}
Set-Content -Path (Join-Path $dir "launcher_done.txt") -Value (Get-Date -Format "yyyy-MM-dd HH:mm:ss") -Encoding ascii
Write-Host ("Finished. Records are in runtime\acceptance_" + $Round + "\p0")
if ($Hold) { Read-Host "Press Enter to close this window" }
