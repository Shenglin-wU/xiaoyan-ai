"""Voice Response Planner (人格 §七).

speakable_text and display_text must come from the SAME persona — not two
template sets. So the speakable form is DERIVED from the model's own display
reply: drop URLs / technical records, keep the persona's wording, and compress to
1–3 spoken-style sentences. It never invents a separate canned voice line.
"""

from __future__ import annotations

import re

from app.agent import response_composer as rc

# ASCII only: \S+ ran on through the Chinese after a URL - 「讀了「https://…/」（只讀你
# 給的這個公開網址…）：」 lost everything up to the next space and left a lone 「.
_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'*+,;=%]+")
_EMPTY_QUOTES_RE = re.compile(r"「\s*」|『\s*』|（\s*）|\(\s*\)|\"\s*\"")
# Lines that are screen-only (sources / hashtags / long lists) — not spoken.
_SCREEN_ONLY_PREFIX = ("來源", "資料來源", "http", "#", "・", "-", "*", "｜", "|", "•",
                       "(資料來源", "（資料來源", "(來源", "（來源")
# A drafted letter or notice is for the screen: 「幫我寫一封請假信」 was read aloud from
# 主旨 to 敬上. The voice says the draft is ready and where it is.
_DRAFT_RE = re.compile(r"^\s*主旨[：:]|敬上|敬啟|此致|謹啟|順頌|Best regards|Sincerely|^\s*Dear\b",
                       re.MULTILINE | re.IGNORECASE)


_MARKDOWN_RE = re.compile(r"\*\*|__|`")
# A program is read on screen, never aloud line by line (code written by a web chat came
# back as the whole reply, 2026-11-09).
_FENCED_CODE_RE = re.compile(r"```.*?(?:```|\Z)", re.S)
_SCREEN_TAG_RE = re.compile(r"\[(?:資料夾|檔案|folder|file)\]\s*", re.IGNORECASE)
# After a space, a line start, or the punctuation that opens a list in Chinese:
# 「找到這些：1. 甲 2. 乙」 has no space before the 1.
_NUMBERED_RE = re.compile(r"(?:^|(?<=[\s：:，,。；]))(\d{1,3})[.、](?!\d)", re.MULTILINE)
_KNOWN_FOLDERS = {"downloads": "下載資料夾", "desktop": "桌面", "documents": "文件資料夾",
                  "pictures": "圖片資料夾", "videos": "影片資料夾", "music": "音樂資料夾"}


def _paths_as_said(text: str) -> str:
    """Every path in the text read as the thing it names (files/path_text.py finds them:
    a path written with forward slashes was read out character by character)."""
    from app.files import path_text

    return path_text.replace(text, _spoken_path)


def _spoken_path(raw: str) -> str:
    """A path is read as the thing it names: 「C:\\Users\\...\\合併.xlsx」 was spoken
    character by character; a person says 「合併.xlsx」 or 「下載資料夾」."""
    from pathlib import PureWindowsPath

    path = PureWindowsPath(raw)
    if path.suffix:
        return path.name
    # No quotes of its own: the reply has often quoted the path already, and
    # 「「xiaoyan-photos」資料夾」 was read with the quotes doubled.
    return _KNOWN_FOLDERS.get(path.name.lower()) or f"{path.name}資料夾"


# A heading the screen shows above a group of items (response_formatter writes 【…】).
_HEADING_LINE_RE = re.compile(r"^[ \t]*【[^】\n]{1,40}】[ \t]*$", re.MULTILINE)
_ON_SCREEN = "清單在畫面上。"
_GROUPS_ON_SCREEN = "細項在畫面上。"
# The lead says THINGS are listed (files found, routines, results): then how many is worth
# saying. Kinds of work, reasons, options or steps are not 「N things」 either: 「核心能力
# 涵蓋，共 6 項」 reads as 「it has six abilities」.
_LISTS_THINGS_RE = re.compile(r"找到|列出|搜尋到|查到|共有|清單|結果|檔案|資料夾|項目|[筆則封張首部支]|行程|提醒|"
                              r"新聞|名單|任務|待辦|分頁|視窗|程式")


def _how_many(lead: str, n: int) -> str:
    """「共 N 項，清單在畫面上。」 for a list of things; no number for anything else, or
    when the lead already counts."""
    if not _LISTS_THINGS_RE.search(lead):
        return _GROUPS_ON_SCREEN
    return ("" if re.search(r"\d", lead) else f"共 {n} 項，") + _ON_SCREEN


def _collapse_list(text: str) -> str:
    """A numbered list is for the screen. 「列出下載資料夾」 read out all 251 items and
    「最大的檔案」 all ten: two sentences is the rule, but a list has no 。 in it, so
    the whole of it counted as one. The lead is kept and the count said.

    A count is said only of ONE list. Items in groups under headings are not 「N things」:
    asked what it can do, 小言 showed four kinds of work with nine examples and SAID
    「共 13 項，清單在畫面上」 - headings counted too - and the owner heard that it has
    thirteen functions (2026-11-11). Grouped items are 「細項在畫面上」, no number."""
    found = list(_NUMBERED_RE.finditer(text))
    numbers = [int(m.group(1)) for m in found]
    run = 0
    for want, got in zip(range(1, len(numbers) + 1), numbers):
        if want != got:
            break
        run += 1
    if run < 3:
        # Bulleted too: 「現在的例行任務： ・1月1日…：交屋 ・2月1日…：完稅 ・3月1日…」 was
        # read out item by item.
        bullets = list(re.finditer(r"(?:^|\s)[・•]\s*\S", text, re.MULTILINE))
        if len(bullets) < 3:
            return text
        begins = bullets[0].start()
        heading = next((h for h in _HEADING_LINE_RE.finditer(text)
                        if h.start() < begins and not text[h.end():begins].strip()), None)
        if heading is not None:
            begins = heading.start()
        body = text[begins:bullets[-1].start()]
        grouped = bool(_HEADING_LINE_RE.search(body)) or bool(re.search(r"\n[ \t]*\n", body))
        lead = text[:begins].strip().rstrip("：:，, ")
        if grouped:
            return (lead + "，" if lead else "") + _GROUPS_ON_SCREEN
        return (lead + "，" if lead else "") + _how_many(lead, len(bullets))
    lead = text[:found[0].start()].strip().rstrip("：:，, ")
    # Numbered kinds with their own items under them are groups too.
    if re.search(r"\n[ \t]+[-*•・][ \t]*\S", text[found[0].start():]):
        return (lead + "，" if lead else "") + _GROUPS_ON_SCREEN
    # The lead usually counts already (「有 251 個項目」); a count of our own can be
    # wrong - a listing whose numbering breaks off was said to have 24 items.
    return (lead + "，" if lead else "") + _how_many(lead, run)


def _spoken_numbers(text: str) -> str:
    """Only forms with one reading: a clock time, a full date, a range, a temperature.
    9/16 is left alone - it may be a date or a fraction, and a wrong guess is worse."""
    t = re.sub(r"(\d{4})/(\d{1,2})/(\d{1,2})",
               lambda m: f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日", text)
    # Not before AM/PM: an English sentence is read in English (「10:00 AM」 was 「10點 AM」).
    t = re.sub(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(?!\s*[AaPp]\.?[Mm]\b)",
               lambda m: f"{int(m.group(1))}點" + (f"{int(m.group(2))}分" if int(m.group(2)) else ""), t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*[–—~～]\s*(\d+(?:\.\d+)?)", r"\1到\2", t)
    # A span of clock times, once each is said: 「14點–15點」 -> 「14點到15點」.
    t = re.sub(r"(\d+點(?:\d+分)?)\s*[–—~～-]\s*(\d+點)", r"\1到\2", t)
    t = re.sub(r"\s*°C", "度", t)
    return t


def _ends_on_screen(text: str) -> str:
    """「明細如下：」 promised what only the screen shows, and the voice stopped there."""
    t = re.sub(r"如下[：:]\s*$", "在畫面上。", text.strip())
    return re.sub(r"[：:]\s*$", "，詳細在畫面上。", t)


def to_speakable(display_text: str, *, max_sentences: int = 3,
                 assistant_name: str = "", user_title: str = "",
                 whole_if_short: bool = False) -> str:
    """Compress the model's display reply into a short, natural spoken form, in the
    same voice. No template substitution — it is the same words, shortened."""
    text = display_text or ""
    if len(_DRAFT_RE.findall(text)) >= 1 and len(text) > 80:
        return "草稿寫好了，完整內容在畫面上，可以直接複製使用。"
    if _FENCED_CODE_RE.search(text):
        text = _FENCED_CODE_RE.sub("\n程式碼在畫面上。\n", text)
    text = _MARKDOWN_RE.sub("", text)
    text = _SCREEN_TAG_RE.sub("", text)
    text = _paths_as_said(text)
    text = _collapse_list(text)
    # keep only sentences that are speech-appropriate (skip source/url/list lines)
    lines = [ln.strip() for ln in text.replace("【", "").replace("】", "").split("\n")]
    kept = []
    for ln in lines:
        if not ln:
            continue
        low = ln.lower()
        if low.startswith(_SCREEN_ONLY_PREFIX) or re.match(r"^\d{1,3}[.、]\s", ln):
            # The list the lead introduced is on screen only; a lead left ending on
            # 「三個重點如下，BOSS：」 introduced nothing that was said.
            if kept and kept[-1].rstrip().endswith(("：", ":")):
                kept[-1] = _ends_on_screen(kept[-1])
            continue
        ln = _URL_RE.sub("", ln).strip()
        ln = re.sub(r"(^|\s)#[\w\u4e00-\u9fff_-]+", "", ln).strip()
        if not ln:
            continue
        kept.append(ln)
    spoken = " ".join(kept) if kept else text
    spoken = _URL_RE.sub("", spoken)
    spoken = _EMPTY_QUOTES_RE.sub("", spoken)
    spoken = rc.sanitize(spoken)
    spoken = _smooth_for_speech(spoken)
    spoken = _professionalize(spoken, assistant_name=assistant_name, user_title=user_title)
    spoken = _spoken_numbers(spoken)
    return _ends_on_screen(_shorten(spoken.strip(), max_sentences, whole_if_short))


# A short conversational reply is said whole: 「收到，BOSS…有什麼需要我幫忙的嗎？
# 我注意到…要我把它記成一個技能嗎？」 was cut after the first question, so the
# question the user had to answer was never heard. The cut exists for long replies.
SPEAK_WHOLE_CHARS = 140


def _sentences(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"(?<=[。！？!?])", text or "") if p.strip()]


def _shorten(spoken: str, max_sentences: int, whole_if_short: bool) -> str:
    if whole_if_short and len(spoken) <= SPEAK_WHOLE_CHARS:
        return spoken
    parts = _sentences(spoken)
    short = "".join(parts[:max(1, max_sentences)]) if parts else spoken
    # A long reply still says the question it ends on (with the sentence that
    # sets it up), or the user is asked something they never heard.
    asked = [i for i, part in enumerate(parts) if part.endswith(("？", "?"))]
    if asked and asked[-1] >= max(1, max_sentences) and asked[-1] >= len(parts) - 3:
        q = asked[-1]
        tail = "".join(parts[max(max(1, max_sentences), q - 1):q + 1])
        if len(tail) <= 90:
            short = short + tail
        else:
            short = short + parts[q]
    return short


def spoken_sentence(text: str, *, assistant_name: str = "", user_title: str = "") -> str:
    """One sentence as it will be heard - markdown, paths, jargon, names and numbers
    rewritten exactly as to_speakable() rewrites them, but with no list collapsing,
    no 「在畫面上」 ending and no shortening: it is the opening of a longer reply."""
    text = _MARKDOWN_RE.sub("", text or "")
    text = _SCREEN_TAG_RE.sub("", text)
    text = _paths_as_said(text)
    text = _URL_RE.sub("", text)
    text = _EMPTY_QUOTES_RE.sub("", text)
    text = rc.sanitize(text)
    text = _smooth_for_speech(text)
    text = _professionalize(text, assistant_name=assistant_name, user_title=user_title)
    return _spoken_numbers(text).strip()


READ_WHOLE_CHARS = 600


def read_whole(reply) -> str:
    """The reply read in full, for when nobody is looking at the screen (a routine
    reporting by itself) or the reply is meant to be heard (a briefing): every
    paragraph and every list item whole, links skipped (read_aloud.whole_speech),
    numbers said the spoken way, cut at a sentence near READ_WHOLE_CHARS. `reply` is
    the envelope (its content_blocks) or a read-aloud plan; "" when neither has text."""
    from app.agent import read_aloud

    reply = reply if isinstance(reply, dict) else {}
    text = ""
    if reply.get("content_blocks"):
        text = read_aloud.whole_speech(reply["content_blocks"]).strip()
    if not text:
        plan = reply.get("read_aloud") if isinstance(reply.get("read_aloud"), dict) else reply
        text = str(plan.get("speak_text") or "").strip()
    if not text:
        return ""
    # The same clean-up every other spoken path gets: a folder path read as its name,
    # links dropped. A routine report read 「C:\Users\example\Desktop\…」 letter by letter.
    text = _URL_RE.sub("", _paths_as_said(text))
    text = _spoken_numbers(" ".join(line.strip() for line in text.splitlines() if line.strip()))
    if len(text) > READ_WHOLE_CHARS:
        cut = max(text.rfind(mark, 0, READ_WHOLE_CHARS) for mark in "。！？")
        text = (text[:cut + 1] if cut > READ_WHOLE_CHARS // 2 else text[:READ_WHOLE_CHARS]) + "其餘在畫面上。"
    return text


# Tools whose answer is meant to be HEARD: a turn that used one speaks the whole reply.
HEARD_IN_FULL_TOOLS = ("today_briefing",)


CODE_ON_SCREEN = "程式碼在畫面上。"


def without_code(blocks) -> list:
    """The reply's blocks as they are to be heard: a program is said to be on screen,
    never read line by line (a web chat's code came back as the whole reply and the voice
    would have read 「import os import sys def find_large_files…」, 2026-11-09)."""
    out: list = []
    for b in blocks or []:
        if isinstance(b, dict) and b.get("code"):
            if not out or out[-1].get("text") != CODE_ON_SCREEN:
                out.append({"type": "paragraph", "text": CODE_ON_SCREEN})
        else:
            out.append(b)
    return out


def spoken_source(display_text: str, blocks) -> str:
    """The display text to speak from: the same, with every code block replaced by a
    pointer to the screen. The display text itself carries no fence marks any more, so
    the blocks are what tell a program from prose."""
    if not any(isinstance(b, dict) and b.get("code") for b in blocks or []):
        return display_text
    from app.agent import response_formatter

    return response_formatter._blocks_to_plain(without_code(blocks))


def for_voice(display_text: str, *, has_card: bool = False, max_sentences: int = 2,
              assistant_name: str = "", user_title: str = "") -> str:
    """What the user HEARS: a short action/result line, not the whole written content.
    When the full content is shown on screen (a card / a long reply), say what was done
    and point to the screen instead of reading the article word-by-word. Same persona,
    Traditional Chinese, spoken + short."""
    if has_card:
        lead = to_speakable(display_text, max_sentences=1, assistant_name=assistant_name,
                            user_title=user_title).rstrip("。!！?？ ").strip()
        if not lead:
            lead = "我整理好了"
        if "畫面" not in lead and "螢幕" not in lead:
            lead = lead + "，完整內容在畫面上"
        return lead + "。"
    return to_speakable(display_text, max_sentences=max_sentences,
                        assistant_name=assistant_name, user_title=user_title)


def _smooth_for_speech(text: str) -> str:
    """Make deterministic status text less robotic when spoken.

    This does not change facts; it only removes screen-ish punctuation and stiff
    tool-report wording so TTS sounds closer to a human assistant.
    """
    t = text or ""
    replacements = {
        "尚未取得": "還沒取得",
        "可靠證據": "可靠證據",
        "草稿已保留": "草稿我先留著",
        "尚未發布": "還沒發布",
        "沒有發布": "沒有發布",
        "我已嘗試": "我試過",
        "已嘗試": "試過",
        "目前": "現在",
    }
    for old, new in replacements.items():
        t = t.replace(old, new)
    t = re.sub(r"[；;]", "，", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _configured_identity(*, assistant_name: str = "", user_title: str = "") -> tuple[str, str]:
    if assistant_name or user_title:
        return (assistant_name or "小言").strip(), (user_title or "").strip()
    try:
        from app.db import database
        from app.voice import wake_names

        return (
            wake_names.configured_name(),
            str(database.get_setting("user_title", "") or "").strip(),
        )
    except Exception:  # noqa: BLE001
        return "小言", ""


# The names a reply may leak, not every way a microphone mishears them: the wake-word
# homophones (小研, 小炎…) turned 「小研究」 into the assistant's name. And only as a
# word on its own - 「xiaoyan-learn.txt」 was spoken as 「Friday-learn.txt」 and the
# folder newxiaoyan as newFriday: the file it named did not exist.
_PRODUCT_NAMES = ("小言", "xiaoyan")

_NAME_EDGE = r"A-Za-z0-9_\-./\\"


def _replace_unconfigured_assistant_names(text: str, assistant_name: str) -> str:
    configured = (assistant_name or "小言").strip() or "小言"
    for alias in _PRODUCT_NAMES:
        if alias.casefold() == configured.casefold():
            continue
        text = re.sub(rf"(?<![{_NAME_EDGE}]){re.escape(alias)}(?![{_NAME_EDGE}])",
                      configured, text, flags=re.IGNORECASE)
    return text


def _strip_unconfigured_user_title(text: str, user_title: str) -> str:
    configured = (user_title or "").strip()
    # BOSS/boss is allowed only when the user explicitly chose that title.
    if configured.lower() == "boss":
        return text
    return re.sub(r"\bBOSS[，,、：:\s]*", "", text, flags=re.IGNORECASE)


def _professionalize(text: str, *, assistant_name: str = "", user_title: str = "") -> str:
    """Keep spoken replies compact, confident, and Taiwan Traditional Chinese.

    The screen can carry detail; voice should sound like a capable desktop
    assistant: acknowledge, state the result, and stop. This never changes the
    underlying task result or invents completion.
    """
    t = (text or "").strip()
    if not t:
        return ""
    configured_assistant, configured_title = _configured_identity(
        assistant_name=assistant_name, user_title=user_title)
    # Do not let provider habits leak into the spoken personality, but preserve
    # the names the user explicitly configured.
    t = _strip_unconfigured_user_title(t, configured_title)
    t = _replace_unconfigured_assistant_names(t, configured_assistant)
    replacements = [
        ("好的，我已經", "已經"),
        ("好的，我會", "我會"),
        ("沒問題，我已經", "已經"),
        ("沒問題，我會", "我會"),
        ("收到，我已經", "已經"),
        ("收到，我會", "我會"),
        ("請問今天有什麼事情需要我幫忙處理嗎？", "還有什麼要我接著處理？"),
        ("如果還有其他事情需要我協助，隨時叫我。", "需要我接著處理時直接說。"),
    ]
    for old, new in replacements:
        t = t.replace(old, new)
    t = re.sub(r"\s+", " ", t).strip(" ，,")
    return t
