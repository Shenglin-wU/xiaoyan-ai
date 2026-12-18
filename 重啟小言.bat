@echo off
chcp 65001 >nul
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0"
call "%~dp0停止小言.bat" /quiet
call "%~dp0啟動小言.bat"
exit /b 0
