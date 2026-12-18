@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Xiaoyan AI - Repair
cd /d "%~dp0"
set "ROOT=%~dp0"
set "VENV=%ROOT%.venv"
set "VENV_PY=%VENV%\Scripts\python.exe"
set "REQ=%ROOT%requirements.txt"
set "RUNTIME=%ROOT%runtime"
set "CABUNDLE=%RUNTIME%\win-ca-bundle.pem"
set "PIDFILE=%RUNTIME%\xiaoyan.pid"

echo ============================================================
echo  Xiaoyan AI - Repair
echo  Rebuilds .venv and Chromium. Keeps DB, settings, logins, API keys, runtime.
echo ============================================================

REM An installed copy ships its own Python (python311) and its own launcher, which
REM builds the environment from requirements-runtime.txt + requirements-voice.txt and
REM keeps its stamps in %LOCALAPPDATA%\XiaoyanAI\data. Repair used to need a Python on
REM PATH (a new user has none, so it stopped at "Python not found"), and a venv rebuilt
REM here left the launcher's stamps saying the voice packages were still installed.
REM So an installed copy is repaired by stopping it, removing the environment and the
REM stamps, and letting the normal launcher rebuild everything. User data is untouched.
if not exist "%ROOT%python311\python.exe" goto :dev_repair
call "%ROOT%停止小言.bat" /quiet
if exist "%VENV%" rmdir /s /q "%VENV%"
if exist "%VENV%" (
  echo [venv] Could not remove the old environment. Close Xiaoyan and run repair again.
  pause
  exit /b 1
)
set "DATA=%LOCALAPPDATA%\XiaoyanAI\data"
if exist "%DATA%\.req.stamp" del "%DATA%\.req.stamp" >nul 2>nul
if exist "%DATA%\.voice.req.stamp" del "%DATA%\.voice.req.stamp" >nul 2>nul
echo [repair] Starting Xiaoyan; it rebuilds its environment now (a few minutes).
start "" "%ROOT%python311\pythonw.exe" -E -s "%ROOT%XiaoyanLauncher.pyw" --packaged
echo.
echo ============================================================
echo  Repair started. Conversations, settings, voiceprint and skills are kept.
echo ============================================================
pause
endlocal
exit /b 0

:dev_repair

REM --- 0) stop a running server so the venv can be removed ---
if exist "%PIDFILE%" (
  set /p OLDPID=<"%PIDFILE%"
  if defined OLDPID taskkill /PID !OLDPID! /F >nul 2>nul
  del "%PIDFILE%" >nul 2>nul
)
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8800 " ^| findstr LISTENING') do taskkill /PID %%P /F >nul 2>nul

REM --- 1) python present ---
where python >nul 2>nul
if errorlevel 1 (
  echo [Python] Python not found. Please install Python 3.11+ and retry.
  pause
  exit /b 1
)

REM --- 2) rebuild venv ---
echo [venv] Removing old virtual environment ...
if exist "%VENV%" rmdir /s /q "%VENV%"
echo [venv] Creating ...
python -X utf8 -m venv "%VENV%"
if errorlevel 1 (
  echo [venv] Failed to create venv.
  pause
  exit /b 1
)

REM --- 3) CA bundle from the Windows cert store for pip TLS (OS-trusted certs only) ---
if not exist "%RUNTIME%" mkdir "%RUNTIME%" >nul 2>nul
python -X utf8 "%ROOT%scripts\win_ca_bundle.py" "%CABUNDLE%" >nul 2>nul
if exist "%CABUNDLE%" set "PIP_CERT=%CABUNDLE%"

REM --- 4) install requirements (UTF-8; OS trust store; no host bypass) ---
echo [packages] Installing ...
"%VENV_PY%" -X utf8 -m pip install -r "%REQ%" --use-feature=truststore
if errorlevel 1 "%VENV_PY%" -X utf8 -m pip install -r "%REQ%"
if errorlevel 1 (
  echo [packages] Install failed. Check network and system certificates.
  pause
  exit /b 1
)
set "REQHASH="
for /f "usebackq delims=" %%H in (`certutil -hashfile "%REQ%" MD5 ^| find /v ":" ^| find /v "CertUtil"`) do set "REQHASH=%%H"
>"%VENV%\.req.stamp" echo !REQHASH!

REM --- 5) Chromium (bundled; used only by isolated/cdp/CI runtime) ---
echo [Chromium] Installing ...
"%VENV_PY%" -X utf8 -m playwright install chromium

REM --- 6) compile / import smoke ---
echo [check] compile + import ...
"%VENV_PY%" -X utf8 -m compileall -q app
if errorlevel 1 (
  echo [check] compile failed.
  pause
  exit /b 1
)
"%VENV_PY%" -X utf8 -c "import app.main; print('import OK')"
if errorlevel 1 (
  echo [check] import failed.
  pause
  exit /b 1
)

echo.
echo ============================================================
echo  Repair done. Next run: start (the start launcher).
echo ============================================================
pause
endlocal
