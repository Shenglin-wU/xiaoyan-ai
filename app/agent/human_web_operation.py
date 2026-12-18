"""Generic human web-operation playbook.

This is HOW guidance for using websites like a human without hard-coding any
single site's selectors or click sequence. The AI-tool catalog can say WHERE to
go; this module keeps the live loop focused on observe -> act -> verify.
"""

from __future__ import annotations

from typing import Any


STEPS: tuple[str, ...] = (
    "開啟或沿用使用者可見的瀏覽器頁面，不另開隱藏流程。",
    "先觀察目前頁面狀態：是否已登入、是否有彈窗、權限、付費、驗證碼或阻擋。",
    "用可見文字、角色、標籤與候選元素找主要輸入區或操作目標；不要猜固定 selector 或固定座標。",
    "輸入或貼上使用者要求的內容；上傳檔案前必須確認檔案來源與任務需求一致。",
    "送出、生成、搜尋、下載、發布等外部動作依安全規則處理；高風險或帳號對外動作必須確認。",
    "等待頁面回應或進度完成，途中若被登入、訂閱、驗證碼、付款、權限卡住，要誠實回報。",
    "完成後用可見結果、URL 變化、下載檔、頁面訊息或 artifacts 驗證，不可只因為按了按鈕就宣稱完成。",
)

BLOCKERS: tuple[str, ...] = (
    "未登入",
    "登入過期",
    "驗證碼",
    "付款或訂閱",
    "權限請求",
    "網站錯誤",
    "輸出沒有完成",
)


def directive(decision: dict[str, Any] | None = None) -> str:
    label = ((decision or {}).get("label") or "網頁任務").strip()
    return (
        f"人類網頁操作規則:這是「{label}」的可見瀏覽器任務。"
        "按「觀察頁面→找主要輸入區/目標→輸入/上傳→送出→等待→驗證結果」處理。"
        "使用角色、可見文字、標籤、候選元素與頁面狀態判斷，不要寫死單一網站流程、固定選擇器或固定座標。"
        "若遇到未登入、驗證碼、付款/訂閱、權限或看不到結果，停止並誠實說明卡點。"
        "下載、發布、送出表單或帳號對外動作必須有安全確認與完成證據。"
    )


def checklist() -> dict[str, list[str]]:
    """Expose the playbook as structured data for tests/status surfaces."""
    return {"steps": list(STEPS), "blockers": list(BLOCKERS)}
