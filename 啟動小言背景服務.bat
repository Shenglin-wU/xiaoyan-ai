@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Xiaoyan AI - Background Service
cd /d "%~dp0"
start "Xiaoyan Supervisor" ".venv\Scripts\pythonw.exe" -m app.runtime.supervisor
echo Xiaoyan background service started (supervisor + auto-restart).
