"""Have a chat AI the owner is signed in to MAKE something, and bring the file home.

A sung song cannot be made on this machine (no model runs on its 1 GB graphics card)
and Google's music model is paid-only for API keys - but the Gemini app in the
owner's own Chrome makes a sung track for a free account (measured 2026-10-19:
「圓月桂花香」, 1:02, MP3). This asks for it like ask_other_ai does, waits until the
page offers the download, presses it, picks the file kind from the menu the page
opens (by the words on it, no selectors), and waits for the file in Downloads.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable, Optional

# What the finished thing's download button says, per kind (the page's own words).
_DOWNLOAD = {"song": re.compile(r"下載(?:歌曲|曲目|音樂|音訊)|download (?:track|song|audio)", re.I),
             "video": re.compile(r"下載(?:影片|視訊)|download video", re.I),
             # A picture's button is often the word alone (ChatGPT: a 「下載」 over the image).
             "image": re.compile(r"^\s*(?:下載|download)\s*$|下載(?:此|這張)?(?:圖片|影像|圖像|圖)|"
                                 r"download (?:this )?(?:image|picture)", re.I)}
# The file kinds the finished thing arrives as.
_EXTENSIONS = {"song": ["mp3", "m4a", "wav"], "video": ["mp4", "webm", "mov"],
               "image": ["png", "webp", "jpg", "jpeg"]}
# Which entry of the download menu to take.
# In order of preference: 「影片 附封面圖片的音訊」 also says 音訊, so MP3 is looked for first.
_FORMAT = {"song": (re.compile(r"MP3", re.I), re.compile(r"僅音訊|只有音訊|audio only", re.I)),
           "video": (re.compile(r"MP4", re.I), re.compile(r"影片|video", re.I))}
_BUSY = re.compile(r"正在生成|生成中|產生中|正在建立|建立中|正在繪製|繪製中|正在畫|Generating|Creating", re.I)
# The page says it will not make this now: an upgrade wall, or a limit for the day
# (「這次的歌曲創作請求目前無法順利完成。由於系統目前正在 Beta 階段…」, after four songs).
_REFUSED = re.compile(r"升級|訂閱|upgrade|subscribe|無法(?:為你)?(?:製作|生成)|不能(?:製作|生成)|"
                      r"無法(?:順利)?完成|暫時無法|稍後再試|上限|額度|limit|Beta 階段", re.I)


def _buttons(execute: Callable[..., dict], goal: str) -> tuple[list[dict], Any]:
    snap = execute("snapshot", {"goal": goal}, timeout=40)
    items = [it for group in (snap.get("groups") or {}).values() for it in group]
    return items, snap.get("revision")


def _menu_items() -> list[dict]:
    """The open menu's entries on the page: {name, role, bounds}."""
    return _live(50011, "menuitem")


def _live_button(pattern) -> Optional[dict]:
    """The button as it is NOW: the snapshot's position went stale while the reply was
    still scrolling the page, and pressing there found nothing (2026-10-19)."""
    # Chrome fills in its accessibility tree on the first ask: the first look can come
    # back without the button that a second look a moment later finds.
    for attempt in range(3):
        found = next((b for b in _live(50000, "button") if pattern.search(b["name"])), None)
        if found:
            return found
        time.sleep(0.6)
    return None


def _live(control_type: int, role: str, *, offscreen_ok: bool = False) -> list[dict]:
    """The page's controls of one kind, in page order: {name, role, bounds}. A control
    scrolled out of view is left out unless `offscreen_ok` (UIA presses it all the same:
    a long answer's 「Copy」 sits below the visible part of the page)."""
    try:
        from comtypes.gen.UIAutomationClient import TreeScope_Descendants  # type: ignore

        from app.browser import runtime_router
        from app.browser import windows_uia_bridge as bridge

        handle = runtime_router._ensure_normal_window().get("handle")
        iuia = bridge._uia()
        root = iuia.ElementFromHandle(int(handle))
        # Only inside the web page: Chrome's own toolbar has a 「下載」 button (its downloads
        # list) in every window, and a picture's 「下載」 was taken to be it - nothing was
        # downloaded (live on the owner's ChatGPT, 2026-11-09). The press is page-only too.
        documents = root.FindAll(TreeScope_Descendants, iuia.CreatePropertyCondition(30003, bridge._DOCUMENT_CT))
        out = []
        for d in range(min(documents.Length, 4)):
            found = documents.GetElement(d).FindAll(TreeScope_Descendants,
                                                    iuia.CreatePropertyCondition(30003, control_type))
            for i in range(found.Length):
                e = found.GetElement(i)
                if not offscreen_ok and bool(e.CurrentIsOffscreen):
                    continue
                r = e.CurrentBoundingRectangle
                out.append({"name": str(e.CurrentName or ""), "role": role,
                            "bounds": [int(r.left), int(r.top), int(r.right), int(r.bottom)]})
        return out
    except Exception:  # noqa: BLE001 - no menu read is no menu
        return []


def _press(execute, item: dict, revision) -> bool:
    """The page's own button by UIA Invoke when it can be found, else a click by ref."""
    from app.browser import runtime_router
    from app.browser import windows_uia_bridge as bridge

    handle = runtime_router._ensure_normal_window().get("handle")
    try:
        r = bridge.invoke_page_element(handle, name=str(item.get("name") or ""),
                                       role=str(item.get("role") or ""), bounds=item.get("bounds"))
        if r.get("success"):
            return True
    except Exception:  # noqa: BLE001 - fall back to the click
        pass
    if item.get("ref"):
        return bool(execute("act_by_ref", {"ref": item.get("ref"), "revision": revision},
                            timeout=30).get("success"))
    return False


# The page's own 「copy this picture」 button. ChatGPT shows no download button beside a
# drawn picture, only 「編輯生成的圖像 1」「分享生成的圖像 1」「複製圖像」 (measured on the
# owner's ChatGPT, 2026-11-09); the copy gives the picture itself.
_COPY_PICTURE = re.compile(r"^\s*(?:複製(?:圖像|圖片|影像|這張圖)|copy (?:image|picture))\s*$", re.I)


def _newest(pattern) -> Optional[dict]:
    """The last button of the page with that name: the newest answer's."""
    for attempt in range(3):          # Chrome fills its accessibility tree on the first ask
        found = [b for b in _live(50000, "button") if pattern.search(b["name"])]
        if found:
            return found[-1]
        time.sleep(0.6)
    return None


def _picture_ready(may_hover: bool = True) -> Optional[dict]:
    """How the finished picture can be taken: its download button, else its copy button
    ({..., "how": "download" | "copy"}). Some pages draw them only while the pointer is
    over the picture: then the pointer goes onto the newest large picture (only while the
    browser is the window there) and the page is looked at again."""
    for attempt in range(2):
        found = _newest(_DOWNLOAD["image"])
        if found:
            return {**found, "how": "download"}
        found = _newest(_COPY_PICTURE)
        if found:
            return {**found, "how": "copy"}
        if attempt or not may_hover or not _hover_newest_picture():
            return None
    return None


def _clipboard_picture() -> bytes:
    """The picture on the clipboard as PNG bytes (b"" when there is none)."""
    try:
        from PIL import Image, ImageGrab

        got = ImageGrab.grabclipboard()
        if isinstance(got, Image.Image):
            import io

            out = io.BytesIO()
            got.convert("RGB").save(out, format="PNG")
            return out.getvalue()
    except Exception:  # noqa: BLE001 - nothing readable is nothing
        pass
    return b""


def _copy_picture(button: dict) -> bytes:
    """Press the page's copy button and take the picture off the clipboard; the owner's
    clipboard is saved first and put back, format by format."""
    from app.browser import runtime_router
    from app.system import clipboard

    saved = clipboard.snapshot()
    if saved is None:
        return b""
    data = b""
    try:
        clipboard.clear()
        runtime_router.execute("bring_to_front", {}, timeout=10)   # a page copies only while focused
        if _press(None, button, None):
            for _ in range(20):
                time.sleep(0.3)
                data = _clipboard_picture()
                if data:
                    break
    except Exception:  # noqa: BLE001
        data = b""
    finally:
        clipboard.put_back(saved, what="picture copy")
    return data


def _hover_newest_picture() -> bool:
    pictures = [p for p in _live(50006, "image")
                if (p["bounds"][2] - p["bounds"][0]) >= 200 and (p["bounds"][3] - p["bounds"][1]) >= 200]
    if not pictures:
        return False
    left, top, right, bottom = pictures[-1]["bounds"]
    x, y = (left + right) // 2, (top + bottom) // 2
    try:
        import ctypes

        from app.browser import runtime_router
        from app.desktop import input_controller
        from app.desktop.drivers import mouse

        handle = str(runtime_router._ensure_normal_window().get("handle") or "")
        under = int(input_controller.window_at(x, y) or 0)
        if not handle or not under or int(ctypes.windll.user32.GetAncestor(under, 2) or 0) != int(handle):
            return False
        mouse.hover(x, y)    # the page shows its picture buttons only under the pointer
    except Exception:  # noqa: BLE001 - no hover, no button
        return False
    time.sleep(0.8)
    return True


def create(kind: str, request: str, *, ai: str = "gemini", url: str = "", wait_s: float = 300.0,
           execute: Optional[Callable[..., dict]] = None,
           wait_for_file: Optional[Callable[[float], dict]] = None,
           sleep: Callable[[float], None] = time.sleep,
           clock: Callable[[], float] = time.monotonic,
           picture_button: Optional[Callable[..., Optional[dict]]] = None,
           copy_picture: Optional[Callable[[dict], bytes]] = None,
           cancelled: Optional[Callable[[], bool]] = None) -> dict[str, Any]:
    """{success, file | png, name, said, ai, error_type, error_message}."""
    from app.browser import ask_ai

    if cancelled is None:
        if execute is None:
            # The owner's 「停」 is heard while a picture or a song is being made: the wait
            # (up to five minutes) never looked, and the turn went on to press, download
            # and report (review, 2026-11-11).
            from app.agent import cancellation

            cancelled = cancellation.active_cancelled
        else:
            cancelled = lambda: False                       # noqa: E731 - a stand-in page in a test
    if execute is None:
        from app.browser import runtime_router

        execute = runtime_router.execute
    asked = ask_ai.ask(ai, request, url=url, wait_s=60, execute=execute, sleep=sleep, clock=clock)
    name = str(asked.get("ai") or ai)
    stopped = {"success": False, "ai": name, "error_type": "task_cancelled",
               "error_message": "好，停下來了，沒有再等它做完。"}
    if asked.get("error_type") == "task_cancelled" or cancelled():
        return stopped
    if not asked.get("sent"):
        return {"success": False, "ai": name, "error_type": asked.get("error_type") or "not_sent",
                "error_message": asked.get("error_message") or f"沒能把要求送到 {name}。"}
    if asked.get("error_type") in ("verification_required", "login_required", "agreement_required"):
        # Sent, then the page asked for the owner (a code, a sign-in): nothing to wait for.
        return {"success": False, "ai": name, "error_type": asked["error_type"],
                "error_message": asked.get("error_message") or ""}
    said = str(asked.get("answer") or "")
    started = clock()
    button = None
    revision = None
    hovered = False
    while clock() - started < wait_s:
        if cancelled():
            return stopped
        page = str(execute("read_page", {"max_chars": 20000}, timeout=30).get("text") or "")
        if ask_ai.checks_a_person(page) and not ask_ai.checks_a_person(request):
            return {"success": False, "ai": name, "error_type": "verification_required",
                    "error_message": f"{name} 要先確認是你本人，我先停下來，沒有再試。"}
        if not _BUSY.search(page[-1500:]):
            if kind == "image":
                # The pointer goes over the picture once at most: the owner's mouse is not
                # moved again every few seconds while the page is still drawing.
                button = (picture_button or _picture_ready)(may_hover=not hovered)
                hovered = True
            else:
                items, revision = _buttons(execute, "下載")
                button = next((it for it in items if _DOWNLOAD[kind].search(str(it.get("name") or ""))), None)
            if button:
                break
            reply = ask_ai.extract_answer(page, request, set(), name) or page[-300:]
            # Only what was written after the request: the page's own upgrade offers and
            # menus are not this answer.
            if _REFUSED.search(reply[-800:]):
                return {"success": False, "ai": name, "error_type": "not_offered", "said": reply[:400],
                        "error_message": f"{name} 這次沒有做：「{reply[:160]}」"}
        for _ in range(6):                                  # six seconds, a stop heard each second
            if cancelled():
                return stopped
            sleep(1.0)
    if cancelled():
        return stopped
    if not button:
        return {"success": False, "ai": name, "error_type": "not_finished", "said": said,
                "error_message": f"等了一陣子，{name} 還沒做好可以下載的檔案。"}
    import time as _wall

    pressed_at = _wall.time()
    if kind == "image" and button.get("how") == "copy":
        data = (copy_picture or _copy_picture)(button)
        if not data:
            return {"success": False, "ai": name, "error_type": "not_downloaded", "said": said,
                    "error_message": f"{name} 畫好了，但我沒能把圖拿回來。"}
        return {"success": True, "ai": name, "png": data, "said": said}
    if kind == "image":
        # A picture downloads at once; there is no menu of kinds to choose from.
        _press(execute, button, None)
    else:
        for _ in range(3):
            live = _live_button(_DOWNLOAD[kind])
            if (live and _press(execute, live, None)) or _menu_items():   # its position now
                break
            sleep(1.0)
        else:
            _press(execute, button, revision)
        # The download menu (影片 / 僅音訊 MP3) is read straight from the page: a snapshot
        # taken a moment after the press came back without it (2026-10-19).
        for _ in range(8):
            sleep(0.8)
            menu = _menu_items()
            choice = next((m for pattern in _FORMAT[kind] for m in menu if pattern.search(m["name"])), None)
            # A menu still opening moves under the press (page_element_not_found): read it again.
            if choice and _press(execute, choice, None):
                break
    if wait_for_file is None:
        from app.tools.registry import dispatch

        # Only a file that appeared after the press, of the kind chosen: an earlier
        # download (the video version of the same song) was taken as the song.
        want = _EXTENSIONS[kind]

        def wait_for_file(timeout: float) -> dict:
            since = max(5.0, _wall.time() - pressed_at + 1.0)
            r = dispatch("file_wait_for_download", {"timeout_seconds": timeout, "since_seconds": since,
                                                    "extensions": want})
            return {"ok": bool(r.success and (r.data or {}).get("downloaded_to")), **(r.data or {})}
    got = wait_for_file(90.0)
    if not got.get("ok"):
        return {"success": False, "ai": name, "error_type": "not_downloaded", "said": said,
                "error_message": "做好了，但下載沒有開始（可能要在瀏覽器按允許下載）。"}
    return {"success": True, "ai": name, "file": got.get("downloaded_to"), "name": got.get("name"), "said": said}
