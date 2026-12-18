# One live run of scripts/facebook_pages_list_live.py under its supervisor (2026-12-07), in its
# OWN PowerShell window, because the owner answers there:
#     start powershell -ArgumentList '-NoExit','-File','scripts\facebook_live_supervised.ps1','-RunDir','<run folder>','-Scenario','account_bind'
# This file is ASCII only and passes no name or Chinese text on any command line: the approval
# was written beforehand by `approve` from a UTF-8 file, and every message is printed by Python.
# The supervisor keeps the time limits from outside the run, ends a hung run, closes the run's
# own work window and removes the run's test binding and secret itself.
param(
    [Parameter(Mandatory = $true)][string]$RunDir,
    [Parameter(Mandatory = $true)][string]$Scenario
)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $root ".venv\Scripts\python.exe"
$script = Join-Path $root "scripts\facebook_pages_list_live.py"
$RunDir = [System.IO.Path]::GetFullPath($RunDir)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
Remove-Item Env:XIAOYAN_SECRETS_PATH -ErrorAction SilentlyContinue
Remove-Item Env:XIAOYAN_FERNET_KEY_PATH -ErrorAction SilentlyContinue
Set-Location $root
& $python $script supervise --run-dir $RunDir --scenario $Scenario
Write-Output ("supervisor exit " + $LASTEXITCODE + "  " + $RunDir)
