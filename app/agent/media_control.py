"""「把音樂關掉」 actually stops the music.

It was classified as no work at all (semantic_response_required), so the reply
was chat and the music kept playing; 「把音樂關掉進入待機狀態」 was read as a plain
standby. Playback in the browser or a player answers the Windows media keys, so:

* pause: only when sound is really coming out (the media key TOGGLES - pressing
  it on silence would START playback), then check the speakers went quiet;
* next / previous track: the media key, reported as sent (a track change cannot
  be observed from the level alone);
* a trailing 「進入待機 / 休息」 in the same sentence also puts 小言 on standby.

Deterministic and local; nothing here needs the model.
"""
from __future__ import annotations

import re
import threading
import time

PAUSE, NEXT, PREVIOUS = "pause", "next", "previous"
CLOSE_TABS = "close_tabs"

# 「幫我關閉 YouTube 跟 FB」 (installed log, 2026-11-15) pressed the pause key - YouTube
# counted as 「the music」 - and asked 「要我直接關掉那個分頁嗎？」. A site named with 關閉 /
# 關掉 is that site's tab: it is closed, by its own close button, without a question
# (owner, 2026-11-05: 「我要他關閉頁面 我希望都不要二次確認」). 暫停 / 停止 YouTube is still
# the pause key. (What the sentence calls it -> a word every tab of that site carries.)
_SITE_TABS = (
    ("YouTube", r"youtube|yt|油管"),
    ("Facebook", r"facebook|fb|臉書"),
    ("Instagram", r"instagram|ig"),
    ("Threads", r"threads|脆"),
    ("Gmail", r"gmail"),
    ("ChatGPT", r"chatgpt"),
    ("Gemini", r"gemini"),
)
_CLOSE_VERB_RE = re.compile(r"關閉|關掉|關起來|關上")
_CLOSE_FILLER_RE = re.compile(
    r"快點|趕快|幫我|請你|請|麻煩你?|可以|你|我要|我想|先|把|將|給我|一下|都|全部|全都|這兩個|兩個|"
    r"的?(?:分頁|頁面|網頁|網站)|好嗎|可以嗎|謝謝|吧|啦|喔|哦|了|跟|和|與|還有|以及|及")
_ASKS_IF_CLOSED_RE = re.compile(r"了嗎|了沒|有沒有|是不是|還沒|為什麼|怎麼")


def close_sites(message: str) -> list[str]:
    """The sites whose tabs a sentence asks to close - only when it asks nothing else."""
    text = re.sub(r"[\s，。！？、,.!?~～]+", "", message or "").casefold()
    if not text or len(text) > 30 or not _CLOSE_VERB_RE.search(text):
        return []
    if _NEGATION_RE.search(text) or _ASKS_IF_CLOSED_RE.search(text):
        return []
    left = _CLOSE_FILLER_RE.sub("", _CLOSE_VERB_RE.sub("", text))
    found: list[str] = []
    while left:
        for title, words in _SITE_TABS:
            m = re.match(words, left)
            if m:
                if title not in found:
                    found.append(title)
                left = left[m.end():]
                break
        else:
            return []                 # something else is named: not this route
    return found


def close_site_tabs(sites: list[str], *, close=None) -> dict:
    """Close every tab of each named site, in every window of the browser, and say what
    was closed and what was not open. {ok, verified, message, tool}."""
    if close is None:
        from app.agent import executor

        def close(title):
            return executor.run_tool("browser_close_tab", {"title": title, "all": True}, confirmed=False)
    done, missing, failed = [], [], []
    for title in sites:
        try:
            res = close(title)
        except Exception:  # noqa: BLE001 - one site failing does not stop the other
            failed.append(title)
            continue
        if res.success:
            done.append(title)
        elif getattr(res, "error_type", "") == "tab_not_found":
            missing.append(title)
        else:
            failed.append(title)
    parts = []
    if done:
        parts.append("、".join(done) + " 的分頁關掉了")
    if missing:
        parts.append("、".join(missing) + " 沒有開著的分頁" + ("" if done or failed else "，不用關"))
    if failed:
        parts.append("、".join(failed) + " 的分頁我沒關成")
    return {"ok": not failed, "verified": bool(done) and not failed or (not done and not failed),
            "message": "；".join(parts) + "。", "tool": "browser_close_tab"}

_MEDIA_NOUN = r"(?:音樂|歌曲?|影片|youtube|yt|聲音|播放|mv)"
_PAUSE_RE = re.compile(
    rf"(?:把|將)?{_MEDIA_NOUN}(?:先|給我)?(?:關掉|關閉|關起來|停掉|停止|暫停|停下來)"
    rf"|(?:關掉|關閉|停止|暫停|停掉)(?:一下)?(?:正在播的|播放中的|目前的)?{_MEDIA_NOUN}", re.I)
# 「換一首歌」 arrives from speech recognition as 「換一手」 and 「歡迎首歌」 as well; both
# were taken as new requests and billed a generated song each. At the start of the
# sentence they can only be the one command.
# 「重新選擇一首音樂」 opened another YouTube page while the first song still played
# (owner's log, 2026-11-05): choosing again is changing the song.
_NEXT_RE = re.compile(r"下一首|換一首|換首|換別首|切歌|跳過這首|^換一手(?:歌|吧|$)|^歡迎首歌?"
                      r"|重新(?:選擇?|挑|找|放|播)(?:一首|別首|另一首)|換(?:另外|另)一首|(?:再|另外)(?:選|挑|放|播)一首",
                      re.I)
# What is left after the switch words, when the owner also says what they want next:
# 「換一首，要可以安靜工作的」 -> 安靜工作.
_HINT_NOISE_RE = re.compile(
    r"換一首歌|歡迎首歌|換首歌|換別首歌|下一首歌|下一首|換一首|換首|換別首|切歌|跳過這首|換一手|歡迎首|"
    r"重新(?:選擇?|挑|找|放|播)(?:一首|別首|另一首)|換(?:另外|另)一首|(?:再|另外)(?:選|挑|放|播)一首|"
    r"^歌|歌$|音樂$|幫我|請|給我|我要|要|可以|一點|一些|的|吧|啦|喔|了|不要|來|放|播")
_PREVIOUS_RE = re.compile(r"上一首|前一首", re.I)
_STANDBY_TAIL_RE = re.compile(r"(?:然後|再|並|就)?(?:進入|去)?(?:待機|休息|睡覺)(?:狀態|模式)?")
# Anything asked besides the media key belongs to the agent loop, which can do both:
# 「把音樂關掉，直接把音樂頁面關掉」 only paused (the page stayed open) and 「播一首歌，
# 換一首歌」 skipped a track nobody had started.
_OTHER_WORK_RE = re.compile(r"幫我(?:查|找|寫|整理|做)|搜尋|打開(?!.{0,4}音樂)|開啟(?!.{0,4}音樂)|播放(?!中)"
                            r"|頁面|分頁|網頁|視窗|瀏覽器|播一首|播首|放一首|來一首")


# 「不要把音樂關掉」 pressed pause and 「不用換首」 skipped a track: a negation in front
# of the action is the opposite of the command. 「上一首歌叫什麼名字」 and 「下一首是
# 什麼歌」 pressed previous / next: a question asks about the track, it does not
# change it. A polite 「可以換一首嗎」 is still a request, so 嗎 alone is not a question.
_NEGATION_RE = re.compile(r"不要|不用|不必|別|不准|勿|沒有要|不想|先不")
_ASKS_ABOUT_TRACK_RE = re.compile(r"什麼|甚麼|哪一?首|哪個|誰唱|誰的|叫啥|名字|歌名|幾首|多久")


def parse(message: str) -> dict | None:
    # The microphone is 小言's listening, not the music: 「把麥克風聲音關掉」 pressed pause.
    if re.search(r"麥克風|收音|mic", message or "", re.I):
        return None
    sites = close_sites(message)
    if sites:
        return {"action": CLOSE_TABS, "sites": sites, "standby": False, "hint": ""}
    if _CLOSE_VERB_RE.search(message or "") and re.search(r"youtube|(?<![a-z])yt(?![a-z])|油管", message or "", re.I):
        # 「有重複的YouTube，關閉」 pressed the pause key (installed 0.1.97, 2026-11-15): a
        # SITE told to close is about its tabs. Which ones (the duplicates, all but the
        # one playing…) is for the model, which can list the tabs and close the right ones.
        return None
    text = re.sub(r"[\s，。！？、,.!?~～]+", "", message or "")
    if not text or len(text) > 24:
        return None
    match = (_PAUSE_RE.search(text) or _NEXT_RE.search(text) or _PREVIOUS_RE.search(text))
    if match is None:
        return None
    if _PAUSE_RE.search(text):
        action = PAUSE
    elif _NEXT_RE.search(text):
        action = NEXT
    else:
        action = PREVIOUS
    negation = _NEGATION_RE.search(text)
    if negation and negation.start() < match.end():
        return None
    if _ASKS_ABOUT_TRACK_RE.search(text) or _ASKS_IF_CLOSED_RE.search(text):
        return None                 # 「音樂關掉了嗎」 asks; it pressed the pause key
    rest = _PAUSE_RE.sub("", text) if action == PAUSE else text
    if _OTHER_WORK_RE.search(rest):
        return None                 # 「關掉音樂然後幫我查天氣」 belongs to the agent loop
    hint = ""
    if action == NEXT:
        hint = _HINT_NOISE_RE.sub("", _STANDBY_TAIL_RE.sub("", text)).strip()
        hint = hint if len(hint) >= 2 else ""
    return {"action": action, "standby": bool(_STANDBY_TAIL_RE.search(text)), "hint": hint}


def sound_playing(duration_s: float = 0.5, threshold: float = 0.02) -> bool | None:
    """Is anything coming out of the speakers? None when it cannot be measured."""
    from app.audio import output_meter

    result: dict = {}

    def sample():
        import ctypes

        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0)
        except Exception:  # noqa: BLE001
            result["peak"] = None
            return
        meter = output_meter._Meter()
        peak = 0.0
        try:
            end = time.monotonic() + duration_s
            while time.monotonic() < end:
                value = meter.peak()
                if value is None:
                    result["peak"] = None
                    return
                peak = max(peak, value)
                time.sleep(0.03)
            result["peak"] = peak
        finally:
            meter.close()
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass

    worker = threading.Thread(target=sample, daemon=True)
    worker.start()
    worker.join(duration_s + 2.0)
    peak = result.get("peak")
    return None if peak is None else peak >= threshold


def _press(key: str) -> bool:
    from app.tools import registry

    result = registry.dispatch("desktop_press_key", {"key": key})
    return bool(result.success)


SETTLE_S = 0.8     # a player needs a moment to go quiet after the key


# Chrome marks a tab that is making sound in its own title (「… - 音訊播放中」).
_TAB_PLAYING_RE = re.compile(r"音訊播放中|播放音訊|playing audio|audio playing", re.I)


def tab_says_playing() -> bool:
    """A browser tab says it is making sound (read from the tab strip, nothing pressed)."""
    try:
        from app.browser import runtime_router

        tabs = runtime_router.execute("list_tabs", {}, timeout=10).get("tabs") or []
    except Exception:  # noqa: BLE001 - not knowing is not 「playing」
        return False
    from app.browser import tab_strip_reader

    # Only the browser's own note at the end of the name, as runtime_router reads it: a
    # tab TITLED 「如何在 Windows 播放音訊檔案」 is not playing.
    return any(_TAB_PLAYING_RE.search(tab_strip_reader.tab_notes(str(t.get("title") or ""))) for t in tabs)


def _compact(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text or "")).casefold()


def tab_playing_titled(title: str, *, wait_s: float = 6.0, every_s: float = 0.7,
                       tabs=None, sleep=time.sleep, clock=time.monotonic) -> bool:
    """The tab showing THIS video says it is making sound.

    Another tab playing music says nothing about the video just opened, so the tab
    must also carry the video's own title (its first dozen letters, compared without
    spaces or punctuation). Looked at until `wait_s`: the player needs a moment.
    """
    want = _compact(title)[:12]
    if len(want) < 4:
        return False
    read = tabs or (lambda: __import__("app.browser.runtime_router", fromlist=["x"])
                    .execute("list_tabs", {}, timeout=5).get("tabs") or [])
    deadline = clock() + max(0.0, wait_s)
    while True:
        try:
            names = [str(t.get("title") or "") for t in read()]
        except Exception:  # noqa: BLE001 - not knowing is not 「playing」
            names = []
        if any(_TAB_PLAYING_RE.search(n) and want in _compact(n) for n in names):
            return True
        if clock() >= deadline:
            return False
        sleep(every_s)


def _playing_now() -> bool | None:
    """Sound from the speakers, or a tab that says it plays: quiet piano music read as
    silence on the level meter and 「把音樂關掉」 answered 「沒有聲音在播放」 (2026-10-18)."""
    heard = sound_playing()
    if heard:
        return True
    return True if tab_says_playing() else heard


def run(action: str, *, playing=None, press=None, settle_s: float | None = None) -> dict:
    """Do it. Returns {ok, verified, message}."""
    settle_s = SETTLE_S if settle_s is None else settle_s
    playing = playing or _playing_now
    press = press or _press
    if action == PAUSE:
        before = playing()
        if before is False:
            return {"ok": True, "verified": True, "message": "目前沒有聲音在播放，不用關。"}
        if not press("media_play_pause"):
            return {"ok": False, "verified": False, "message": "我沒辦法送出暫停鍵，音樂可能還在播。"}
        # The player and the tab's 「音訊播放中」 mark take a moment to go quiet: one look
        # 0.8 s after the key read 「still playing」 for a video that had paused.
        after = None
        for _ in range(4):
            time.sleep(settle_s)
            after = playing()
            if after is False:
                break
        if after is False:
            return {"ok": True, "verified": True, "message": "音樂已經暫停了。"}
        if after is None:
            return {"ok": True, "verified": False, "message": "我按了暫停鍵，請確認音樂有沒有停。"}
        return {"ok": False, "verified": False,
                "message": "我按了暫停鍵，但喇叭還有聲音；可能是其他程式在播，要我直接關掉那個分頁嗎？"}
    key = "media_next" if action == NEXT else "media_prev"
    if not press(key):
        return {"ok": False, "verified": False, "message": "我沒辦法送出換歌的按鍵。"}
    word = "下一首" if action == NEXT else "上一首"
    # A track change cannot be seen from here, so this says the key was pressed.
    return {"ok": True, "verified": False,
            "message": f"我按了「{word}」鍵；如果沒換到，說想聽什麼，我直接幫你找一首來播。"}


def handle(message: str, user_title: str = "") -> dict | None:
    parsed = parse(message)
    if not parsed:
        return None
    outcome = (close_site_tabs(parsed["sites"]) if parsed["action"] == CLOSE_TABS
               else run(parsed["action"]))
    text = outcome["message"]
    if parsed["standby"]:
        who = f"，{user_title}" if user_title else ""
        text = text.rstrip("。") + f"。我先進入待機{who}；叫我的名字就會回來。"
    return {**outcome, "message": text, "standby": parsed["standby"], "action": parsed["action"]}


# ── 換一首 / 上一首 in the app that is actually playing ─────────────────────────
def _env(ok: bool, verified: bool, message: str, action: str, **meta) -> dict:
    from app.agent import progress

    return {"status": progress.DONE if ok else progress.PARTIAL, "friendly_message": message,
            "steps": [{"tool": "media_session", "success": ok, "verified": verified}],
            "confirmation": None, "context_update": {},
            "meta": {"reason": "media_control", "action": action, "verified": verified,
                     "tool_loop": False, **meta}}


def _youtube_in_front(session: dict) -> bool:
    """Is the browser that plays this playing YouTube? Its window title says so, or - with
    the song's tab behind another one - one of its tabs is YouTube and marked as playing
    sound (installed log 2026-11-23: 「幫我換一首音樂」 an hour after the song started, the
    music tab behind another, was answered 「歌名沒有變，可能這個清單已經到底」)."""
    try:
        from app.browser import tab_strip_reader
        from app.desktop.drivers import windows_uia

        app = str(session.get("app") or "").lower()
        mine = [w for w in windows_uia.list_windows() if str(w.get("process_name") or "").lower() == app]
        if any("youtube" in str(w.get("title") or "").lower() for w in mine):
            return True
        for w in mine[:8]:
            for t in (tab_strip_reader.read_tabs(str(w.get("window_handle") or "")).get("tabs") or []):
                title = str(t.get("title") or "")
                if "播放" in tab_strip_reader.tab_notes(title) and                         "youtube" in tab_strip_reader.without_tab_notes(title).casefold():
                    return True
        return False
    except Exception:  # noqa: BLE001
        return False


def switch_track(action: str, conversation_id: str, *, user_title: str = "",
                 hint: str = "") -> dict | None:
    """「換一首」 where the music is: the playing app's own next/previous, checked by
    its title; a YouTube video that has no 「next」 gets another good match in the
    same tab. None = the media sessions cannot be read (fall back to the key)."""
    from app.audio import media_sessions
    from app.agent.skills import youtube_play

    who = f"{user_title}，" if user_title else ""
    word = "下一首" if action == NEXT else "上一首"
    found = media_sessions.sessions()
    if found is None:
        return None
    playing = media_sessions.now_playing(found)
    if playing is None:
        if action == NEXT and youtube_play.has_recent_play(conversation_id):
            return youtube_play.next_song(conversation_id)
        return _env(True, True, who + "現在沒有在播的音樂，要我放點什麼嗎？", action, source="none")
    label = media_sessions.app_label(playing)
    browser = media_sessions.is_browser(playing)
    youtube = browser and (youtube_play.has_recent_play(conversation_id) or _youtube_in_front(playing))
    source = "YouTube" if youtube else label
    can = bool(playing.get("can_next" if action == NEXT else "can_previous"))
    if can:
        r = media_sessions.skip(playing, "next" if action == NEXT else "previous")
        if r.get("changed"):
            return _env(True, True, f"{who}{source} 換好了，現在播：{r['after']}。", action,
                        source=source)
        if not youtube or action != NEXT:
            return _env(False, False,
                        f"{who}我叫 {source} 換{word}了，但歌名沒有變，可能這個清單已經到底。", action,
                        source=source)
    if youtube and action == NEXT:
        # 「換一首，要可以安靜工作的」 names what the next one should be: search for that.
        env = (youtube_play.play_like(conversation_id, hint) if hint
               else youtube_play.next_song(conversation_id, seed=playing))
        if env is not None:
            return env
    if youtube:
        return _env(False, False, f"{who}YouTube 這支影片沒有{word}可以回，要我找別首來播嗎？",
                    action, source=source)
    return _env(False, False, f"{who}{source} 這邊不讓我直接換{word}，要我改到 YouTube 幫你找一首嗎？",
                action, source=source)
