@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Xiaoyan AI - Stop Background Service
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 -m app.runtime.control stop
echo Requested stop of the Xiaoyan background service.
pause
