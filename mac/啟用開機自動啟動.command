#!/bin/bash
# 開機(登入)自動啟動小言 — 安裝 launchd LaunchAgent。
cd "$(dirname "$0")/.." || exit 1
./.venv/bin/python -m app.runtime.control enable-autostart
read -r
