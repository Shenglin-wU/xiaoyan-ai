@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Xiaoyan AI - Orb
cd /d "%~dp0"

set "ROOT=%~dp0"
set "VENV=%ROOT%.venv"
set "VENV_PY=%VENV%\Scripts\python.exe"
set "VENV_PYW=%VENV%\Scripts\pythonw.exe"
set "REQ=%ROOT%requirements.txt"
set "STAMP=%VENV%\.req.stamp"
set "RUNTIME=%ROOT%runtime"
set "LOGS=%RUNTIME%\logs"
set "OUTLOG=%LOGS%\server.log"
set "ERRLOG=%LOGS%\server-error.log"
set "CABUNDLE=%RUNTIME%\win-ca-bundle.pem"
set "HOST=127.0.0.1"
set "PORT=8800"

if not exist "%VENV_PY%" (
  echo [first run] Building local environment. This may take a few minutes.
  where python >nul 2>nul
  if errorlevel 1 (
    echo [Python] Python not found. Please install Python 3.11+.
    pause
    exit /b 1
  )
  python -X utf8 -c "import sys; sys.exit(0 if sys.version_info[:2]>=(3,11) else 1)"
  if errorlevel 1 (
    echo [Python] Python 3.11+ required.
    pause
    exit /b 1
  )
  python -X utf8 -m venv "%VENV%"
  if errorlevel 1 (
    echo [venv] Failed to create venv.
    pause
    exit /b 1
  )
)

if not exist "%LOGS%" mkdir "%LOGS%" 2>nul
if not exist "%VENV_PYW%" set "VENV_PYW=%VENV_PY%"

python -X utf8 "%ROOT%scripts\win_ca_bundle.py" "%CABUNDLE%" >nul 2>nul
if exist "%CABUNDLE%" set "PIP_CERT=%CABUNDLE%"

set "NEED_INSTALL=0"
if not exist "%STAMP%" set "NEED_INSTALL=1"
set "REQHASH="
for /f "usebackq delims=" %%H in (`certutil -hashfile "%REQ%" MD5 ^| find /v ":" ^| find /v "CertUtil"`) do set "REQHASH=%%H"
if exist "%STAMP%" (
  set /p OLDHASH=<"%STAMP%"
  if not "!REQHASH!"=="!OLDHASH!" set "NEED_INSTALL=1"
)
if "%NEED_INSTALL%"=="1" (
  echo [packages] Installing/updating ...
  "%VENV_PY%" -X utf8 -m pip install -r "%REQ%" --use-feature=truststore
  if errorlevel 1 "%VENV_PY%" -X utf8 -m pip install -r "%REQ%"
  if errorlevel 1 (
    echo [packages] Install failed. Check network and system certificates.
    pause
    exit /b 1
  )
  >"%STAMP%" echo !REQHASH!
)

"%VENV_PY%" -X utf8 -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); exe=p.chromium.executable_path; p.stop(); import os,sys; sys.exit(0 if os.path.exists(exe) else 1)" 2>nul
if errorlevel 1 (
  echo [Chromium] Installing ...
  "%VENV_PY%" -X utf8 -m playwright install chromium
)

REM Ensure the Xiaoyan server is running. Start python.exe hidden; pythonw.exe is
REM reserved for the desktop orb itself because uvicorn is more reliable with
REM normal stdio handles.
"%VENV_PY%" -X utf8 -c "import urllib.request,sys; urllib.request.urlopen('http://%HOST%:%PORT%/healthz',timeout=1); sys.exit(0)" 2>nul
if errorlevel 1 (
  echo [service] starting Xiaoyan ...
  powershell -NoProfile -Command "Start-Process -FilePath '%VENV_PY%' -ArgumentList '-X','utf8','-m','uvicorn','app.main:app','--host','%HOST%','--port','%PORT%' -WorkingDirectory '%ROOT%' -RedirectStandardOutput '%OUTLOG%' -RedirectStandardError '%ERRLOG%' -WindowStyle Hidden"
  set /a TRIES=0
  :waitloop
  set /a TRIES+=1
  "%VENV_PY%" -X utf8 -c "import urllib.request,sys; urllib.request.urlopen('http://%HOST%:%PORT%/healthz',timeout=1); sys.exit(0)" 2>nul
  if errorlevel 1 (
    if !TRIES! lss 40 (
      ping -n 2 127.0.0.1 >nul
      goto waitloop
    )
    echo [failed] Service not ready in time. Last error log:
    if exist "%ERRLOG%" powershell -NoProfile -Command "Get-Content -Tail 30 -Encoding utf8 '%ERRLOG%'"
    pause
    exit /b 1
  )
)

REM Launch the desktop orb with pythonw.exe, not python.exe.
start "" "%VENV_PYW%" -m app.orb
exit /b 0
