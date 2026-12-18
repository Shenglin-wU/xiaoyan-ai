@echo off
chcp 65001 >nul
cd /d "%~dp0\.."
echo 小言長期任務預覽啟動中... 用瀏覽器打開 http://127.0.0.1:8820/assignments
echo 只會發到這台電腦上的模擬平台；關掉這個視窗就停止預覽。
start "" "http://127.0.0.1:8820/assignments"
.venv\Scripts\python scripts\phase1_preview.py
pause
