@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
REM Opens 小言 the same way the desktop shortcut does: the launcher, run by the install's
REM own pythonw.exe (a development tree uses its .venv).
set "PYW=%~dp0python311\pythonw.exe"
set "MODE=--packaged"
if not exist "%PYW%" (
  set "PYW=%~dp0.venv\Scripts\pythonw.exe"
  set "MODE="
)
if not exist "%PYW%" (
  echo [Python] 找不到小言的 Python，請重新執行小言安裝檔。
  pause
  exit /b 1
)
start "" "%PYW%" -E -s "%~dp0XiaoyanLauncher.pyw" %MODE%
exit /b 0
