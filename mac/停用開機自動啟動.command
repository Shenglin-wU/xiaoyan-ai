#!/bin/bash
# 取消開機自動啟動 — 移除 launchd LaunchAgent。
cd "$(dirname "$0")/.." || exit 1
./.venv/bin/python -m app.runtime.control disable-autostart
read -r
