"""make_song — a sung song, made by the Gemini app in the owner's own browser.

Instrumental music is made locally (make_music); a song with a voice and words needs
a model this machine cannot run and an API key cannot reach for free. The Gemini app
the owner is signed in to makes one for a free account; this asks, waits, downloads
the MP3 and keeps it in 音樂\\小言作品 (app.browser.web_create).
"""

from __future__ import annotations

import shutil
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    from app.tools import browser

    return browser._browser_available()


def _song(payload: dict) -> ToolResult:
    from app.agent import progress_bus
    from app.browser import web_create
    from app.files import protected_folders
    from app.files.service import _versioned

    about = str(payload.get("about") or "").strip()
    lyrics = str(payload.get("lyrics") or "").strip()
    if not about and not lyrics:
        return results.fail("missing_topic", "要做什麼樣的歌？主題、風格或歌詞都可以。")
    ask = "請幫我做一首有人聲演唱的歌（不是純音樂）。"
    if about:
        ask += f"主題與風格：{about}。"
    if lyrics:
        ask += f"請用這段歌詞：{lyrics}"
    progress_bus.report("請 Gemini 做歌中，通常要 1～2 分鐘")
    r = web_create.create("song", ask)
    if not r.get("success"):
        return ToolResult(success=False, executed=r.get("error_type") not in ("not_sent", "login_required"),
                          verified=False, summary=r.get("error_message") or "沒能做出歌。",
                          error_type=r.get("error_type") or "song_failed", data={"said": r.get("said", "")})
    src = Path(str(r["file"]))
    from app.files import known_folders

    target = protected_folders.place(_versioned(known_folders.real("Music") / "小言作品" / src.name))
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(src), str(target))
    except OSError:
        target = src                                    # left in Downloads; still the owner's file
    ok = target.exists() and target.stat().st_size > 10_000
    note = protected_folders.note_for(target)
    return ToolResult(success=ok, executed=True, verified=ok,
                      summary=(f"歌做好了：{target.name}，存在 {target.parent}（由 Gemini 作曲演唱）。"
                               + (f"{note}" if note else "")) if ok else "下載到的檔案是空的。",
                      data={"local_path": str(target), "mime_type": "audio/mpeg", "said": r.get("said", "")[:400]},
                      verification_evidence=["song_downloaded"] if ok else [])


register(ToolSpec(
    name="make_song", capability_category="media",
    description="做一首有人聲演唱、有歌詞的歌（用使用者瀏覽器裡已登入的 Gemini 做，約 1～2 分鐘），存成 MP3 到"
                "「音樂\\小言作品」。about 寫主題、曲風、心情；有指定歌詞放 lyrics。只要純音樂／配樂用 make_music。",
    parameters_schema={"type": "object", "properties": {
        "about": {"type": "string", "description": "歌的主題、曲風、心情，例如 中秋節賞月、輕快的流行歌、女聲"},
        "lyrics": {"type": "string", "description": "使用者給的歌詞（選填）"}}},
    handler=_song, capability=_available,
    payload_mapper=lambda a: {"about": a.get("about") or "", "lyrics": a.get("lyrics") or ""},
    risk_level="low", state=STABLE, has_integration_test=True, domain="media",
))
