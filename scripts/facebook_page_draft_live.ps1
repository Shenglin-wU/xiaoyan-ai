# The first real Facebook Page draft test (scripts/facebook_page_draft_live.py), run ONCE after the
# owner's approval: the run, then ALWAYS the separate cleanup process, however the run ended.
#   -RunDir  a folder made by `facebook_page_draft_live.py prepare`, with config.json filled in,
#            model_check.json from today, and an unused approval.json naming the same Page
param(
    [Parameter(Mandatory = $true)][string]$RunDir,
    [int]$LimitS = 660
)
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $root ".venv\Scripts\python.exe"
$script = Join-Path $root "scripts\facebook_page_draft_live.py"
$RunDir = [System.IO.Path]::GetFullPath($RunDir)
$env:PYTHONIOENCODING = "utf-8"

function Start-Own([string]$cmd, [string]$out, [string]$err) {
    $p = Start-Process -FilePath $python -ArgumentList @(('"' + $script + '"'), $cmd, "--run-dir", ('"' + $RunDir + '"')) `
        -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardOutput (Join-Path $RunDir $out) `
        -RedirectStandardError (Join-Path $RunDir $err)
    $null = $p.Handle
    return $p
}

$summary = @{ run_dir = $RunDir }
$r = Start-Own "run" "run_output.txt" "run_errors.txt"
if (-not $r.WaitForExit($LimitS * 1000)) {
    # Only this process, held by its handle - never one found by name.
    $r.Kill(); $null = $r.WaitForExit(10000)
    $summary.run_ended_by_launcher = $true
}
$summary.run_exit = $r.ExitCode
$c = Start-Own "cleanup" "cleanup_output.txt" "cleanup_errors.txt"
if (-not $c.WaitForExit(60000)) { $c.Kill(); $summary.cleanup_ended_by_launcher = $true }
$summary.cleanup_exit = $c.ExitCode
$summary | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $RunDir "launcher.json")
Write-Output ("run exit " + $summary.run_exit + ", cleanup exit " + $summary.cleanup_exit + "  " + $RunDir)
