# Starts the read-only live window diagnostic under its outer guard.
#   -Mode dry    offline self-check: every window call is refused; reads no window.
#   -Mode live   ONE approved session (the run folder must hold an unused approval.json).
# Nothing here opens a window, sends input or reaches the network.
param(
    [Parameter(Mandatory = $true)][ValidateSet("dry", "live")][string]$Mode,
    [string]$RunDir = ""
)

# Native programs write notes to stderr; that is not a failure here - exit codes are checked.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $root ".venv\Scripts\python.exe"
$guard = Join-Path $root "scripts\window_readonly_diag_guard"
$script = Join-Path $root "scripts\window_readonly_live_diag.py"
if (-not (Test-Path $python)) { Write-Output "refused: no project python"; exit 2 }

if ($RunDir -eq "") { $RunDir = Join-Path $root ("runtime\window_readonly_diag\dry_" + (Get-Date -Format "yyyyMMdd_HHmmss")) }
$RunDir = [System.IO.Path]::GetFullPath($RunDir)
New-Item -ItemType Directory -Force -Path $RunDir | Out-Null

$guardMode = "dry"
if ($Mode -eq "live") {
    $approvalFile = Join-Path $RunDir "approval.json"
    if (-not (Test-Path $approvalFile)) { Write-Output "refused: no approval in the run folder"; exit 2 }
    $approval = Get-Content -Raw -Encoding UTF8 $approvalFile | ConvertFrom-Json
    if ($approval.state -ne "unused") { Write-Output "refused: the approval was already used"; exit 2 }
    $guardMode = [string]$approval.titles
    # The project's code must be the committed one: nothing under app/ changed.
    Push-Location $root
    try {
        $head = (& git rev-parse HEAD).Trim()
        $dirty = (& git status --porcelain -- app) -join "`n"
    } finally { Pop-Location }
    Set-Content -Encoding UTF8 -Path (Join-Path $RunDir "git_state.txt") -Value ("head " + $head + "`napp_changed " + [bool]$dirty)
    if ($dirty) { Write-Output "refused: files under app/ differ from the commit"; exit 2 }
}

$env:PYTHONPATH = $guard
$env:XIAOYAN_WINDIAG_GUARD_LOG = Join-Path $RunDir "guard_log.jsonl"
$env:XIAOYAN_WINDIAG_GUARD_MODE = $guardMode
$env:XIAOYAN_DATA_ROOT = Join-Path $RunDir "data"
$env:XIAOYAN_FORCE_FERNET = "1"
$env:PYTHONIOENCODING = "utf-8"
Remove-Item Env:XIAOYAN_LIVE_SESSION_APPROVAL -ErrorAction SilentlyContinue
Remove-Item Env:XIAOYAN_LIVE_WEB -ErrorAction SilentlyContinue

$out = Join-Path $RunDir "output.txt"
$err = Join-Path $RunDir "errors.txt"
if ($Mode -eq "dry") {
    $arguments = @(('"' + $script + '"'), "selfcheck")
} else {
    $arguments = @(('"' + $script + '"'), "run", "--run-dir", ('"' + $RunDir + '"'))
}
# No new window: the program writes to two files in the run folder.
$p = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -NoNewWindow -Wait -PassThru `
    -RedirectStandardOutput $out -RedirectStandardError $err
$code = $p.ExitCode
Write-Output ("exit " + $code + "  run folder " + $RunDir)
exit $code
