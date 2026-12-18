# An acceptance round (Phase 1 and / or Phase 2), run ONCE, in its own PowerShell window.
# Started only after the owner says so at the computer. ASCII only: no names are passed.
#   powershell -File scripts\acceptance\round2_live.ps1 -Round round3_20261209 -Only both
# -Only p2 runs Phase 2 alone: it moves no mouse and presses no key.
# Hands off the mouse and keyboard while Phase 1 runs (it presses with the real mouse in a
# Chrome test window of its own). Close this window to stop; then run
#   .venv\Scripts\python scripts\acceptance\p1_checked_click_live.py stop
#   .venv\Scripts\python scripts\acceptance\p2.py stop
# with the same XIAOYAN_ACCEPTANCE_ROUND set.
param(
    [string]$Round = "round2_20261208",
    [ValidateSet("p1", "p2", "both")][string]$Only = "both"
)
$ErrorActionPreference = "Stop"
if ($Round -notmatch '^round\d+_\d{8}$') { throw "Round must look like round3_20261209" }
$env:XIAOYAN_ACCEPTANCE_ROUND = $Round
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$dir = Join-Path $root ("runtime\acceptance_" + $Round)
New-Item -ItemType Directory -Force $dir | Out-Null
$log = Join-Path $dir "console.txt"
Write-Host ("Xiaoyan acceptance " + $Round + " - " + $Only)
if ($Only -ne "p2") { Write-Host "Please keep your hands off the mouse and keyboard until Phase 1 is done." }
& $py -X utf8 scripts\acceptance\round2.py run --only $Only 2>&1 | Tee-Object -FilePath $log
Write-Host ("Finished. The record is in runtime\acceptance_" + $Round + "\record.json")
Read-Host "Press Enter to close this window"
