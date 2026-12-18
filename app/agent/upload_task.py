"""What the model needs to know to put a file on a platform in the owner's own Chrome.

「把剛剛那支影片上傳到 YouTube」 is the publish of an upload task (publish_intent:
`upload_media`). The owner is asked ONCE, before the file leaves the machine (a site
stores it the moment it is picked): safety's `upload_and_publish` question names the
file, the platform and who will see it, and a yes covers publishing that upload. The
completion gate wants the file uploaded AND the publication verified. What was missing
was the model knowing which file 「剛剛那支」 is, where a platform takes uploads, and the
order of the steps. This module only writes that note; it drives nothing. No per-site
selectors - the page is read and the buttons are found the way any page's are.
"""

from __future__ import annotations

from pathlib import Path

# Where each platform takes an upload. Data only, like site_catalog.URLS.
UPLOAD_URLS = {
    "youtube": "https://studio.youtube.com/",
    "tiktok": "https://www.tiktok.com/upload",
    "facebook": "https://www.facebook.com/",
    "instagram": "https://www.instagram.com/",
    "threads": "https://www.threads.com/",
    "twitter": "https://x.com/compose/post",
}
from app.agent import site_catalog  # noqa: E402

_NAMES = site_catalog.PLATFORM_NAMES                # the one table of what a platform is called
_AUDIENCE = {"unlisted": "不公開（有連結的人才看得到）", "private": "私人（只有自己）", "public": "公開"}


def question_context(platform: str, visibility: str) -> dict:
    """What the one upload question names: the platform and who will see it."""
    audience = _AUDIENCE.get(visibility, "") or "你沒指定，我會設成私人（只有你看得到），之後要公開再說"
    return {"platform": platform, "platform_name": _NAMES.get(platform, platform),
            "visibility": visibility, "audience": audience}


def latest_made_video() -> str:
    """The newest video 小言 made that is still on disk. Films are registered as
    artifacts, and every edit is also written to the edit history; a file that has
    since been moved or cleaned up is skipped rather than offered."""
    candidates: list[str] = []
    try:
        from app.artifacts import store

        candidates += [str(r.get("local_path") or "") for r in store._load_for_read().values()
                       if str(r.get("mime_type") or "").startswith("video/")]
    except Exception:  # noqa: BLE001 - no store is no video from it
        pass
    try:
        from app.media import edit_history

        candidates += [str(e.get("output") or "") for e in edit_history.load()]
    except Exception:  # noqa: BLE001
        pass
    alive = [Path(c) for c in candidates if c and Path(c).is_file()]
    if not alive:
        return ""
    return str(max(alive, key=lambda f: f.stat().st_mtime))


import re  # noqa: E402 - kept with the helpers that use it

WHICH_VIDEO = "要上傳哪一支影片？告訴我檔名，或它放在哪個資料夾就好。"
_FILE_RE = re.compile(r"\.(?:mp4|mov|m4v|avi|mkv|webm|wmv|mpg|mpeg|3gp|jpe?g|png|gif|heic|webp)\b"
                      r"|[A-Za-z]:[\\/]", re.I)
# Words that only POINT at a video or say where it goes; what is left after them
# describes the video (「台南那支」), and a description is something to look for.
_POINTING_RE = re.compile(
    r"幫我|請|麻煩|把|將|剛剛|剛才|剛做好?的|最新的?|做好的|那支|這支|那部|這部|那個|這個|那段|這段|"
    r"影片|視頻|短影音|片子|上傳|上架|傳到|發到|放上|po到|分享到|貼到|到|至|上|去|"
    r"youtube|yt|油管|tiktok|抖音|臉書|facebook|fb|instagram|ig|threads|粉專|頻道|"
    r"設成|設為|改成|不公開|非公開|公開|私人|私密|只有我|的|一下|吧|好嗎|嗎|[\s，,。！!？?、]", re.I)


def names_a_file(message: str) -> bool:
    return bool(_FILE_RE.search(message or ""))


def only_points_at_a_video(message: str) -> bool:
    """「把剛剛那支影片上傳到 YouTube」 names no file and describes none."""
    return not names_a_file(message) and not _POINTING_RE.sub("", message or "").strip()


def which_video_question(message: str, u: dict) -> str:
    """Ask before any browser work when there is nothing to upload: the sentence only
    points at 「剛剛那支」 and 小言 has no video of its own still on disk. Guessing
    from a search picked a test clip from the developer's folder."""
    if (u or {}).get("content_task_intent") != "upload_media":
        return ""
    if only_points_at_a_video(message) and not latest_made_video():
        return WHICH_VIDEO
    return ""


def continue_after_file_answer(history: list, message: str) -> str:
    """The owner's last request was an upload and this message only names the file
    (the answer to 「要上傳哪一支？」, or a different file than the one 小言 offered):
    carry on with THAT upload instead of reading the file name as a new request - read
    alone it has no platform, so the upload's one question was lost and asked twice."""
    from app.agent import publish_intent

    turns = [h for h in (history or []) if isinstance(h, dict)]
    text = (message or "").strip()
    if len(turns) < 2 or not names_a_file(text) or publish_intent.asks_to_upload(text):
        return ""
    last, before = turns[-1], turns[-2]
    if str(last.get("role")) != "assistant" or str(before.get("role")) != "user":
        return ""
    asked = str(before.get("content") or "").strip()
    if not publish_intent.asks_to_upload(asked):
        return ""
    return f"{asked}，檔案是：{text}"


def note(u: dict) -> str:
    """The loop note for an upload task, or "" when the turn is not one."""
    if (u or {}).get("content_task_intent") != "upload_media":
        return ""
    platform = str(u.get("target_platform") or "")
    name = _NAMES.get(platform, platform or "平台")
    audience = str(u.get("publish_visibility") or "")
    video = latest_made_video()
    lines = [
        f"這是上傳任務：把檔案放到使用者自己已登入的 {name}（用他平常的 Chrome，不是另開的瀏覽器）。",
        f"上傳入口：{UPLOAD_URLS.get(platform, '該平台首頁')}。",
        "要上傳的檔案：使用者說了檔名或路徑就用那個；說「剛剛那支／這支」就用小言最後做的影片"
        + (f"：{video}" if video else "——但目前找不到小言做過、還在電腦裡的影片，先問他是哪一支或檔名")
        + "。不要用 video_find 或搜尋去猜「剛剛那支」是哪個檔案。",
        "步驟：開上傳入口 → 找到上傳／建立／選取檔案的按鈕並點它（會跳出 Windows 選檔視窗）"
        " → 用 browser_upload_file 交出檔案完整路徑 → 等頁面顯示這個檔案（進度或縮圖）"
        " → 填標題與說明（使用者沒給就依影片內容擬一個簡短的）"
        " → 設定觀看範圍 → 一路按「下一步」 → 真正的發布／儲存按鈕用 browser_commit_action。",
        "觀看範圍：" + (f"使用者指定「{_AUDIENCE.get(audience, audience)}」，照這個設。" if audience else
                       "使用者沒說，設成私人（只有他自己看得到），這也是問他時說好的；不要自己改成公開。"),
        "交出檔案（browser_upload_file）時會先問使用者一次，問題已經說清楚檔案、平台和觀看範圍；"
        "他同意就涵蓋這次發布，之後不要再問。不要自己先用文字問「要繼續嗎」，直接呼叫它；"
        "只有平台跳出他還沒決定的新選項時才停下來問。",
        "完成的證據是頁面出現影片連結或「已上傳／已發布」之類的訊息；只選了檔案、還在處理中都不算完成，"
        "要說實際停在哪一步。拿到連結就把連結給他。",
        "沒登入、要驗證碼或要輸入密碼時就停下來請使用者自己處理，不要替他登入、不要改帳號設定。",
    ]
    return "\n".join(lines)
