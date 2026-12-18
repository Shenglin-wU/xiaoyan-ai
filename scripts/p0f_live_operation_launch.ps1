# Starts the P0f isolated live-operation test under its outer guard, then ALWAYS its separate cleanup.
#   -Mode dry    offline: the self-checks of the session and of the cleanup (every call that
#                reaches Windows is refused), then a REHEARSAL of the whole upload-dialog session
#                and its cleanup against a made-up Windows (scripts/p0f_rehearsal.py) - every
#                Windows function the path calls must be modelled, and the guard decides each one
#                as it will live. Opens nothing, clicks nothing.
#   -Mode live   ONE approved session, plan "upload_dialog" (B0, E1, B1-B5; no Notepad). The run
#                folder must hold an unused approval.json with scope
#                p0f_isolated_live_operation_upload_dialog.
# The guard is on PYTHONPATH before Python starts, so it is in place before any project module.
#
# Repair (2026-12-02), after the first live run:
#  * the session's process is waited for ON ITS OWN (Process.WaitForExit on the process this
#    script started), never with Start-Process -Wait: that waits for every process the session
#    started, and the test Chrome and Notepad that a guard refusal left open held this script for
#    six minutes;
#  * after the time limit a STOP file asks the session to end; only if it is still running 30 s
#    later is THAT one process ended - this script's own child, held by its handle, never a
#    process found by name;
#  * then, however the session ended, the cleanup supervisor runs in its own process under the
#    guard in cleanup mode (scripts/p0f_live_cleanup.py): it may only ask Chrome or Notepad windows
#    started after this run began to close, after proving them the session's own again;
#  * launcher.json records how the session ended, whether this script had to end it, and whether
#    cleanup completed.
# After the 13:08 run (2026-12-02): plan upload_dialog, no UI Automation read (nothing is typed),
# a rehearsal in the dry check, and after a live run verdict.json (tests/integration/
# p0f_live_verdict): PASS only for what the session itself showed, never for a guard stop.
param(
    [Parameter(Mandatory = $true)][ValidateSet("dry", "live")][string]$Mode,
    [string]$RunDir = "",
    [int]$SessionLimitS = 300
)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $root ".venv\Scripts\python.exe"
$guard = Join-Path $root "scripts\p0f_live_guard"
$script = Join-Path $root "scripts\p0f_live_operation.py"
$cleanupScript = Join-Path $root "scripts\p0f_live_cleanup.py"
if (-not (Test-Path $python)) { Write-Output "refused: no project python"; exit 2 }

if ($RunDir -eq "") { $RunDir = Join-Path $root ("runtime\p0f_live_operation\dry_" + (Get-Date -Format "yyyyMMdd_HHmmss")) }
$RunDir = [System.IO.Path]::GetFullPath($RunDir)
New-Item -ItemType Directory -Force -Path $RunDir | Out-Null

if ($Mode -eq "live") {
    $approvalFile = Join-Path $RunDir "approval.json"
    if (-not (Test-Path $approvalFile)) { Write-Output "refused: no approval in the run folder"; exit 2 }
    $approval = Get-Content -Raw -Encoding UTF8 $approvalFile | ConvertFrom-Json
    if ($approval.state -ne "unused") { Write-Output "refused: the approval was already used"; exit 2 }
    if ($approval.scope -ne "p0f_isolated_live_operation_upload_dialog") { Write-Output "refused: the approval is for something else"; exit 2 }
    # The project's code must be the committed one: nothing under app/ changed.
    Push-Location $root
    try {
        $head = (& git rev-parse HEAD).Trim()
        $dirty = (& git status --porcelain -- app) -join "`n"
    } finally { Pop-Location }
    Set-Content -Encoding UTF8 -Path (Join-Path $RunDir "git_state.txt") -Value ("head " + $head + "`napp_changed " + [bool]$dirty)
    if ($dirty) { Write-Output "refused: files under app/ differ from the commit"; exit 2 }
}

# The only programs the session may start: the approved Chrome installs and Notepad.
$programs = @(
    (Join-Path $env:ProgramFiles "Google\Chrome\Application\chrome.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
    (Join-Path $env:LOCALAPPDATA "Google\Chrome\Application\chrome.exe"),
    (Join-Path $env:SystemRoot "System32\notepad.exe")
) -join [System.IO.Path]::PathSeparator

# Every process of this run started after this moment; the cleanup guard closes nothing older.
$runStarted = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0

$env:PYTHONPATH = $guard
$env:XIAOYAN_P0F_RUN_DIR = $RunDir
$env:XIAOYAN_P0F_PROGRAMS = $programs
$env:XIAOYAN_P0F_RUN_STARTED = [string]$runStarted
$env:XIAOYAN_DATA_ROOT = Join-Path $RunDir "data"
$env:XIAOYAN_FORCE_FERNET = "1"
$env:XIAOYAN_BROWSER_RUNTIME = "existing_uia"
$env:XIAOYAN_BROWSER_MAXIMIZE = "0"
$env:PYTHONIOENCODING = "utf-8"
Remove-Item Env:XIAOYAN_LIVE_SESSION_APPROVAL -ErrorAction SilentlyContinue
Remove-Item Env:XIAOYAN_LIVE_WEB -ErrorAction SilentlyContinue
Remove-Item Env:XIAOYAN_LIVE_VISION -ErrorAction SilentlyContinue
Remove-Item Env:XIAOYAN_P0F_FAKE_STATE -ErrorAction SilentlyContinue

function Start-Guarded([string]$guardMode, [string]$logName, [string]$targetsName, [string[]]$arguments,
                       [string]$outName, [string]$errName, [bool]$uiaRead) {
    $env:XIAOYAN_P0F_GUARD_MODE = $guardMode
    $env:XIAOYAN_P0F_GUARD_LOG = Join-Path $RunDir $logName
    $env:XIAOYAN_P0F_TARGETS = Join-Path $RunDir $targetsName
    if ($uiaRead) { $env:XIAOYAN_P0F_UIA_PASSWORD_CHECK = "1" } else { Remove-Item Env:XIAOYAN_P0F_UIA_PASSWORD_CHECK -ErrorAction SilentlyContinue }
    # No targets until the process writes them: nothing input-capable can pass before that.
    if (Test-Path $env:XIAOYAN_P0F_TARGETS) { Remove-Item -Force $env:XIAOYAN_P0F_TARGETS }
    $p = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -NoNewWindow -PassThru `
        -RedirectStandardOutput (Join-Path $RunDir $outName) -RedirectStandardError (Join-Path $RunDir $errName)
    $null = $p.Handle          # keep the handle: the exit code stays readable, the pid cannot be reused
    return $p
}

# Waits for THIS process only (never its children); after the limit asks it to stop (STOP file),
# and ends only this one process if it is still running 30 s later.
function Wait-Own($p, [int]$limitS, [string]$what) {
    $info = @{ what = $what; pid = $p.Id; timed_out = $false; ended_by_launcher = $false; exit = $null }
    if (-not $p.WaitForExit($limitS * 1000)) {
        $info.timed_out = $true
        Set-Content -Path (Join-Path $RunDir "STOP") -Value "launcher time limit"
        if (-not $p.WaitForExit(30000)) {
            $p.Kill()
            $null = $p.WaitForExit(10000)
            $info.ended_by_launcher = $true
        }
    }
    $info.exit = $p.ExitCode
    return $info
}

$summary = @{ mode = $Mode; run_dir = $RunDir; run_started = $runStarted }
if ($Mode -eq "dry") {
    $s = Start-Guarded "dry" "guard_log.jsonl" "targets.json" @(('"' + $script + '"'), "selfcheck") "output.txt" "errors.txt" $false
    $summary.session = Wait-Own $s 120 "session_selfcheck"
    $c = Start-Guarded "dry" "cleanup_guard_log.jsonl" "cleanup_targets.json" @(('"' + $cleanupScript + '"'), "selfcheck") "cleanup_output.txt" "cleanup_errors.txt" $false
    $summary.cleanup = Wait-Own $c 120 "cleanup_selfcheck"
    # The rehearsal: unguarded itself (it only starts the two guarded children and reads files).
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    $rehearsalDir = Join-Path $RunDir "rehearsal"
    $r = Start-Process -FilePath $python -ArgumentList @(('"' + (Join-Path $root "scripts\p0f_rehearsal.py") + '"'), "--run-dir", ('"' + $rehearsalDir + '"')) `
        -WorkingDirectory $root -NoNewWindow -PassThru -RedirectStandardOutput (Join-Path $RunDir "rehearsal_output.txt") `
        -RedirectStandardError (Join-Path $RunDir "rehearsal_errors.txt")
    $null = $r.Handle
    $summary.rehearsal = Wait-Own $r 300 "rehearsal"
    $env:PYTHONPATH = $guard
} else {
    $s = Start-Guarded "live" "guard_log.jsonl" "targets.json" @(('"' + $script + '"'), "run", "--run-dir", ('"' + $RunDir + '"'), "--plan", "upload_dialog") "output.txt" "errors.txt" $false
    $summary.session = Wait-Own $s $SessionLimitS "session"
    # Always, however the session ended: the separate cleanup.
    $c = Start-Guarded "cleanup" "cleanup_guard_log.jsonl" "cleanup_targets.json" @(('"' + $cleanupScript + '"'), "run", "--run-dir", ('"' + $RunDir + '"'), "--test-exit", [string]$summary.session.exit) "cleanup_output.txt" "cleanup_errors.txt" $false
    $summary.cleanup = Wait-Own $c 120 "cleanup"
    # What each step showed, from the files alone (unguarded: it reads files, nothing else).
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    & $python -c "import json,sys; sys.path.insert(0, r'$root'); from tests.integration import p0f_live_verdict as v; open(r'$RunDir\verdict.json','w',encoding='utf-8').write(json.dumps(v.classify_run_dir(r'$RunDir'), ensure_ascii=False, indent=1))"
}
$summary.ended_at = (Get-Date -Format "yyyy-MM-ddTHH:mm:ss")
$summary | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 -Path (Join-Path $RunDir "launcher.json")
Write-Output ("session exit " + $summary.session.exit + ", cleanup exit " + $summary.cleanup.exit + "  run folder " + $RunDir)
if ($summary.session.exit -ne 0) { exit $summary.session.exit }
if ($Mode -eq "dry" -and $summary.rehearsal.exit -ne 0) { exit 5 }
exit $summary.cleanup.exit
