@echo off
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
set "PS1=%~dp0scripts\install_voice_engine.ps1"

if not exist "%PS1%" (
  echo [ERROR] Missing voice installer script:
  echo %PS1%
  pause
  exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1%"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [ERROR] Voice engine installation failed. Exit code: %RC%
  pause
  exit /b %RC%
)

echo.
echo Voice engine installation completed. Please restart Xiaoyan AI.
pause
endlocal
