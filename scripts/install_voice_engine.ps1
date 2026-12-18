$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
$voiceReq = Join-Path $root "requirements-voice.txt"

# Writable state lives under XIAOYAN_DATA_ROOT. Guessing <root>/runtime here was
# right only in a dev tree: an installed copy keeps its data under AppData, so the
# Whisper model was downloaded a SECOND time into a folder the app never reads, and
# on a fresh install the engines landed where speech-to-text could not find them.
#
# The rule has ONE owner - app/bootstrap/user_data.py, the launcher's first step - and
# the .bat entry point runs this script directly, so the variable is simply unset here.
# Ask the owner (through the install's own Python) rather than restating the rule in a
# second place that can drift from it.
if (-not $env:XIAOYAN_DATA_ROOT) {
    $bundled = Join-Path $root "python311\python.exe"
    $owner = if (Test-Path -LiteralPath $bundled) { $bundled } else { $venvPy }
    if (Test-Path -LiteralPath $owner) {
        # (PowerShell 5.1 drops an empty-string argument, so the flag is "1" / "0")
        $packaged = if (Test-Path -LiteralPath $bundled) { "1" } else { "0" }
        $code = "import sys; sys.path.insert(0, sys.argv[1]); from app.bootstrap import user_data; " +
                "print(user_data.configure(sys.argv[1], sys.argv[2] == '1'))"
        $resolved = & $owner -E -s -X utf8 -c $code "$root" "$packaged" | Select-Object -Last 1
        if ($LASTEXITCODE -eq 0 -and $resolved) { $env:XIAOYAN_DATA_ROOT = $resolved.Trim() }
    }
}
if (-not $env:XIAOYAN_DATA_ROOT) {
    throw "XIAOYAN_DATA_ROOT could not be resolved. Start Xiaoyan once, then rerun."
}
$dataRoot = [System.IO.Path]::GetFullPath($env:XIAOYAN_DATA_ROOT)
$caBundle = Join-Path $dataRoot "win-ca-bundle.pem"

function Run-Step {
    param(
        [string]$Title,
        [string]$FilePath,
        [string[]]$Arguments
    )
    Write-Host ""
    Write-Host "==> $Title"
    Push-Location $root
    try {
        & $FilePath @Arguments
        $rc = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($rc -ne 0) {
        throw "$Title failed with exit code $rc"
    }
}

Write-Host "Xiaoyan AI voice engine installer"
Write-Host "This installs local microphone speech recognition packages and selects a Whisper model for this computer."
Write-Host "Network access is required the first time."

if (-not (Test-Path $venvPy)) {
    Write-Host ""
    Write-Host "[ERROR] Xiaoyan Python environment was not found."
    Write-Host "Please launch Xiaoyan AI once, wait until first-run setup finishes, then run this again."
    exit 1
}

if (-not (Test-Path $voiceReq)) {
    Write-Host ""
    Write-Host "[ERROR] Missing voice dependency file:"
    Write-Host $voiceReq
    Write-Host "Please download the latest Xiaoyan AI installer."
    exit 1
}

$pipArgs = @("-X", "utf8", "-m", "pip", "install")
if (Test-Path $caBundle) {
    $pipArgs += @("--cert", $caBundle)
}
$pipArgs += @("-r", $voiceReq)
Run-Step -Title "Installing voice Python packages" -FilePath $venvPy -Arguments $pipArgs

if (Test-Path $caBundle) {
    $env:SSL_CERT_FILE = $caBundle
    $env:REQUESTS_CA_BUNDLE = $caBundle
}

$modelName = if ($env:XIAOYAN_WHISPER_MODEL) {
    $env:XIAOYAN_WHISPER_MODEL
} else {
    Push-Location $root
    try {
        $selected = & $venvPy -X utf8 -c "from app.voice.stt.model_selection import select_whisper_model; print(select_whisper_model())"
        $selectionExitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($selectionExitCode -ne 0 -or -not $selected) {
        throw "Whisper model benchmark failed with exit code $selectionExitCode"
    }
    ($selected | Select-Object -Last 1).Trim()
}
$env:XIAOYAN_MODEL_DOWNLOAD_NAME = $modelName
$env:XIAOYAN_MODEL_DOWNLOAD_ROOT = Join-Path $dataRoot "whisper_models"
$modelCode = "import os, numpy as np; from faster_whisper import WhisperModel as W; m=W(os.environ['XIAOYAN_MODEL_DOWNLOAD_NAME'], device='cpu', compute_type='int8', download_root=os.environ['XIAOYAN_MODEL_DOWNLOAD_ROOT']); list(m.transcribe(np.zeros(1600, dtype=np.float32), language='zh', beam_size=1, vad_filter=False)[0]); print('voice model downloaded and warmed')"
Run-Step -Title "Downloading and warming Whisper $modelName model" -FilePath $venvPy -Arguments @("-X", "utf8", "-c", $modelCode)

# Wake-on-name. Without this the KWS engine is never installed on a real machine,
# so standby reports engine_available=false forever and wake-on-name cannot work.
# Failure here must NOT fail the whole install: speech-to-text still works without it.
$kwsSetup = Join-Path $root "scripts\setup_kws_wakeword.py"
if (Test-Path $kwsSetup) {
    Write-Host ""
    Write-Host "Installing wake-word engine (say your name to wake Xiaoyan)..."
    Push-Location $root
    try {
        & $venvPy -X utf8 $kwsSetup --model
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[warn] Wake-word engine not installed (exit $LASTEXITCODE)."
            Write-Host "       Speech-to-text still works; you just cannot wake by name yet."
        }
    } finally {
        Pop-Location
    }
}

Write-Host ""
Write-Host "DONE. Restart Xiaoyan AI. The top-right voice status should become ready."
exit 0
