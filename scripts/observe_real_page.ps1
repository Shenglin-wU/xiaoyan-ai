# Starts the preview server (port 8820, its own data folder) with real read-only observation
# switched ON for this one window, for ONE level: the one the owner approved for this run.
# Close the window (Ctrl+C) to stop: real observation is off again.
#   -Level look | look_and_open_composer | fill_draft   (required; any other level is refused)
#   - XIAOYAN_REAL_OBSERVATION=1    : a consent for a real site may run
#   - XIAOYAN_OBSERVATION_LEVEL     : the only level a consent may have in this window
#   - XIAOYAN_ASSIGNMENT_VIEW_ONLY=1: this server never ticks assignments (no posting, no drafts)
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("look", "look_and_open_composer", "fill_draft", "fill_and_continue")]
    [string]$Level
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:XIAOYAN_REAL_OBSERVATION = "1"
$env:XIAOYAN_OBSERVATION_LEVEL = $Level
$env:XIAOYAN_ASSIGNMENT_VIEW_ONLY = "1"
$env:PYTHONUTF8 = "1"
Write-Host "Read-only observation page: http://127.0.0.1:8820/social-observe"
Write-Host "Level for this window: $Level"
Write-Host "Close this window (Ctrl+C) to stop."
& "$root\.venv\Scripts\python.exe" -X utf8 "$root\scripts\phase1_preview.py"
