#!/bin/bash
# 停止小言背景服務(supervisor + server)。
cd "$(dirname "$0")/.." || exit 1
./.venv/bin/python -m app.runtime.control stop
echo "已送出停止指令。"
