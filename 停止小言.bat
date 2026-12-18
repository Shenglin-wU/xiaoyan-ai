@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Xiaoyan AI - Stop
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "ROOT=%~dp0"
set "RUNTIME=%ROOT%runtime"
REM An installed copy (it ships python311) keeps its data under %LOCALAPPDATA%\XiaoyanAI\data,
REM exactly as the launcher (XiaoyanLauncher.pyw --packaged) sets it. Without the same data root the
REM graceful stop looked in the program folder: it never found the running service,
REM and the "stopped on purpose" note was written where the orb never reads it, so
REM every restart and update was followed by a false crash prompt.
if exist "%ROOT%python311\python.exe" if defined LOCALAPPDATA set "XIAOYAN_DATA_ROOT=%LOCALAPPDATA%\XiaoyanAI\data"
if defined XIAOYAN_DATA_ROOT set "RUNTIME=%XIAOYAN_DATA_ROOT%"
set "PIDFILE=%RUNTIME%\xiaoyan.pid"
set "QUIET="
if /I "%~1"=="/quiet" set "QUIET=1"

echo ============================================================
echo  Xiaoyan AI - Stop  (停止小言:大腦 + 對話球 一起關)
echo ============================================================

REM 先要求 Supervisor 停止整棵程序樹並清除單例鎖，再依命令列關掉「這個安裝」留下的
REM 大腦、對話球與瀏覽器驅動(app/bootstrap/stop.py，只關這個資料夾的程序)。
REM 以前這裡用 PowerShell -ExecutionPolicy Bypass 掃全部程序來關，防毒會把它當成可疑行為。
set "PY=%ROOT%python311\python.exe"
if not exist "%PY%" set "PY=%ROOT%.venv\Scripts\python.exe"
if exist "%PY%" (
  "%PY%" -E -s "%ROOT%XiaoyanLauncher.pyw" --stop
) else (
  echo [result] 找不到小言的 Python，沒有可停止的程序。
)

if exist "%PIDFILE%" del "%PIDFILE%" >nul 2>nul
echo.
echo [done] 小言已停止。要看更新後的新版,直接再執行「啟動小言.bat」。
if not defined QUIET pause
endlocal
