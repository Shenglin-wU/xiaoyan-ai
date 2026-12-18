"""User-facing progress phases (plain language, no jargon).

The loop emits these as a trace; the UI renders them as live status. Mapping
from a tool's domain to a phase keeps the surface honest — we report what the
agent is actually doing.
"""

from __future__ import annotations

UNDERSTANDING = "正在理解"
CHOOSING_TOOL = "正在選擇工具"
OPERATING_BROWSER = "正在操作瀏覽器"
OPERATING_DESKTOP = "正在操作桌面"
PROCESSING_FILE = "正在處理檔案"
USING_CLIPBOARD = "正在處理剪貼簿"
WAITING_CONFIRMATION = "等待確認"
REPLANNING = "正在重新規劃"
DONE = "已完成"
PARTIAL = "部分完成"
FAILED = "失敗"
CANCELLED = "已取消"
# A high-risk external commit had to stop because the live session needs the user
# (locked screen / logged out / CAPTCHA / 2FA / disabled button / unverifiable).
NEEDS_USER_ATTENTION = "需要你處理"

_DOMAIN_PHASE = {
    "browser": OPERATING_BROWSER,
    "desktop": OPERATING_DESKTOP,
    "file": PROCESSING_FILE,
    "system": USING_CLIPBOARD,
}


def phase_for_domain(domain: str) -> str:
    return _DOMAIN_PHASE.get(domain, CHOOSING_TOOL)
