# The one live run of scripts/facebook_pages_list_live.py --scenario page_creation_fill_only
# (2026-12-07): confirm the Facebook account ONCE, recheck it, then fill the Page creation form
# without creating. Started in its OWN PowerShell window, because the owner answers the one
# question there:
#     start powershell -ArgumentList '-NoExit','-File','scripts\facebook_fill_live.ps1','-RunDir','<run folder>'
# The run shares this console (its question is read from here); afterwards the separate cleanup
# process ALWAYS runs, however the run ended (the test binding and this run's own secret).
#   -RunDir  a folder made by `prepare --scenario page_creation_fill_only`, with model_check.json
#            from today and an unused approval_fill.json naming page_name, categories and
#            facebook_account_name
param(
    [Parameter(Mandatory = $true)][string]$RunDir,
    [int]$LimitS = 720
)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $root ".venv\Scripts\python.exe"
$script = Join-Path $root "scripts\facebook_pages_list_live.py"
$RunDir = [System.IO.Path]::GetFullPath($RunDir)
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8

$summary = @{ run_dir = $RunDir }
# The run: in THIS console, so its one question is shown and answered here.
# `supervise` keeps the limits from outside the run (2026-12-07: a hung run ignored its own).
$r = Start-Process -FilePath $python -ArgumentList @(('"' + $script + '"'), "supervise", "--run-dir", ('"' + $RunDir + '"'),
    "--scenario", "page_creation_fill_only") -WorkingDirectory $root -NoNewWindow -PassThru
$null = $r.Handle
if (-not $r.WaitForExit($LimitS * 1000)) {
    # Only this process, held by its handle - never one found by name.
    $r.Kill(); $null = $r.WaitForExit(10000)
    $summary.run_ended_by_launcher = $true
}
$summary.run_exit = $r.ExitCode
$c = Start-Process -FilePath $python -ArgumentList @(('"' + $script + '"'), "cleanup", "--run-dir", ('"' + $RunDir + '"')) `
    -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardOutput (Join-Path $RunDir "cleanup_output.txt") `
    -RedirectStandardError (Join-Path $RunDir "cleanup_errors.txt")
$null = $c.Handle
if (-not $c.WaitForExit(60000)) { $c.Kill(); $summary.cleanup_ended_by_launcher = $true }
$summary.cleanup_exit = $c.ExitCode
$summary | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $RunDir "launcher.json")
Write-Output ("run exit " + $summary.run_exit + ", cleanup exit " + $summary.cleanup_exit + "  " + $RunDir)
