# Targeted acceptance of the Phase 0 security-recovery changes, on LOCAL MOCK PAGES.
# ATTENDED: the owner must be at this computer. The run asks the owner two questions in THIS
# window; only an answer the owner types here counts, and nothing answers for the owner.
# Started only after the owner's own go-ahead. ASCII only: no names are passed.
#   powershell -File scripts\acceptance\p0_recovery_live.ps1 -Round round7_20261210
# Between the questions keep your hands off the mouse and keyboard: the run works in a
# Chrome test window of its own and stops if another window comes to the front.
# To stop it: close this window, then
#   .venv\Scripts\python scripts\acceptance\p0_recovery_targeted.py stop
# with the same XIAOYAN_ACCEPTANCE_ROUND set.
param([string]$Round = "")
$ErrorActionPreference = "Continue"
if ($Round -notmatch '^round\d+_\d{8}$') { throw "Round must look like round7_20261210" }
$env:XIAOYAN_ACCEPTANCE_ROUND = $Round
$env:PYTHONIOENCODING = "utf-8"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
Write-Host ("Xiaoyan Phase 0 recovery acceptance " + $Round + " - local mock pages, attended")
Write-Host "You will be asked two questions in this window. Type your answer here yourself."
# The output is NOT redirected: the questions must be seen here. The record is written by the run.
& $py -X utf8 scripts\acceptance\p0_recovery_targeted.py run
Write-Host ("Ended with exit code " + $LASTEXITCODE + ". Records: runtime\acceptance_" + $Round + "\p0_recovery")
Read-Host "Press Enter to close this window"
