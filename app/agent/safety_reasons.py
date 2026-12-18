"""Why the white wall said no, in words the person can act on.

A blocked tool came back as 「blocked_by_safety: read_path_blocked」 - a code, not a
sentence. Asked to read a folder under AppData, 小言 tried file_list three times, then
file_search, and ended the turn with 「我停在『查資料』這一步」: it never told the owner
that the folder itself is out of bounds, or that naming a folder on the desktop would
work. The tools that get as far as running say this properly (app/tools/files.py); a
tool stopped BEFORE it runs must say it too.
"""
from __future__ import annotations

_PROTECTED_PLACES = "（系統資料夾、AppData、瀏覽器設定、金鑰、資料庫、小言自己的程式）"

_REASONS = {
    "read_path_blocked":
        "這個位置屬於受保護的區域" + _PROTECTED_PLACES + "，我不能讀。"
        "換成桌面、文件、下載或其他磁碟的資料夾就可以。",
    "system_path_forbidden":
        "這是系統資料夾，改動它可能讓電腦出問題，所以我不碰。",
    "system_path_forbidden_in_code":
        "這段程式會動到系統資料夾，我不能執行。",
    "protected_path_forbidden":
        "這個位置是受保護的檔案" + _PROTECTED_PLACES + "，我不會改它。",
    "protected_path_forbidden_in_code":
        "這段程式會改到受保護的檔案，我不能執行。",
    "outside_workspace":
        "這個位置範圍太大（整個系統磁碟或使用者資料夾），或是小言自己的資料夾，我不會整個去動它。"
        "告訴我裡面要整理的是哪個資料夾，我問過你就能處理。",
    "path_not_in_authorized_workspace":
        "這個資料夾還沒讓我整理。跟我說要整理它，我會先問你一次，同意後就能處理。",
    "permanent_delete_forbidden":
        "我不會永久刪除檔案。要的話我可以移到回收桶，你隨時救得回來。",
    "close_page_shortcut_forbidden":
        "工作進行中我不會按關閉分頁的快捷鍵，免得關掉你正在看的東西。",
    "publish_requires_authorization":
        "這一步會送出到外面，要你明確說「發布」或「送出」我才會按。",
    # The refusals added by the 2026-09-24 safety sweep. Without a sentence each one
    # reached the owner as 「這個動作基於安全規則被擋下（unknown_key_combo）」.
    "unknown_key_combo":
        "這組按鍵我認不出來，為了不按錯，我先不按。換成一般的快捷鍵寫法（例如 Ctrl+C）就可以。",
    "upload_file_not_allowed":
        "這個檔案在受保護的位置" + _PROTECTED_PLACES + "，我不會把它上傳到網頁。",
    "executable_open_blocked":
        "這是會直接執行的程式或腳本，我不會替你打開它。要執行的話請你自己點。",
    "open_unknown_file_type":
        "這種檔案我不確定打開後會做什麼，先問你一聲再開。",
    "commit_button_click":
        "這個按鈕會把東西送出去，按之前我先跟你確認。",
    "send_message_in_chat_app":
        "在聊天軟體裡按 Enter 會直接把訊息送出去，按之前我先跟你確認。",
    "system_feature_shortcut":
        "這組快捷鍵會切換系統功能，按之前我先跟你確認。",
    "step_needs_its_own_call":
        "連續步驟裡有一步要先問使用者（例如送出、發布、付款的按鈕），這一批一步都沒做。"
        "把那一步拿出來單獨呼叫，其他步驟再用 browser_steps 做。",
}


def explain(reason: str, tool: str = "", params: dict | None = None) -> str:
    """One sentence saying what was refused and what would work instead."""
    text = _REASONS.get(str(reason or ""), "")
    if not text:
        return f"這個動作基於安全規則被擋下（{reason or '未說明原因'}）。"
    path = str((params or {}).get("path") or (params or {}).get("root") or "").strip()
    return f"「{path}」：{text}" if path else text
