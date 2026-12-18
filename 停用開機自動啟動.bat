@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Xiaoyan AI - Disable Autostart
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 -m app.runtime.control disable-autostart
echo Boot auto-start disabled.
pause
