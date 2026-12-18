"""Where Chinese text may be cut into subtitle lines: between words, never inside one.

A subtitle cut at a fixed width split 「並肩作｜戰」 and 「快三｜倍」, and the recogniser
times Chinese a character at a time, so its word list does not know either. Windows
ships a word breaker for Traditional Chinese (Windows.Data.Text.WordsSegmenter,
zh-Hant-TW); it is asked once for a batch of lines through PowerShell (~0.4 s) and the
answer cached. It is not perfect (「手把｜手」), so a caller still prefers natural pauses
among the boundaries it returns. Off Windows, or if it fails, None: no constraint.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

_SCRIPT = r"""
param([string]$TextFile, [string]$Out)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Data.Text.WordsSegmenter, Windows.Data.Text, ContentType = WindowsRuntime] | Out-Null
$seg = New-Object Windows.Data.Text.WordsSegmenter "zh-Hant-TW"
$rows = @()
foreach ($line in (Get-Content -LiteralPath $TextFile -Encoding UTF8)) {
  $rows += ,@($seg.GetTokens([string]$line) | ForEach-Object { [string]$_.Text })
}
ConvertTo-Json -InputObject @{ rows = $rows } -Depth 5 -Compress | Out-File -FilePath $Out -Encoding utf8
"""

_CACHE: dict[str, Optional[frozenset]] = {}


def boundaries_many(texts: list[str]) -> list[Optional[frozenset]]:
    """For each text, the positions where a cut falls between two words (None when
    the word breaker cannot run here)."""
    todo = [t for t in dict.fromkeys(texts) if t and t not in _CACHE]
    fresh: dict = {}
    if todo:
        found = _segment(todo)
        if found:                    # a timed-out breaker is not remembered as 「no words」
            if len(_CACHE) > 4096:
                _CACHE.clear()
            for t, b in zip(todo, found):
                _CACHE[t] = b
        else:
            fresh = {t: None for t in todo}
    return [(_CACHE.get(t) if t in _CACHE else fresh.get(t)) if t else None for t in texts]


def boundaries(text: str) -> Optional[frozenset]:
    return boundaries_many([text])[0]


def _segment(texts: list[str]) -> Optional[list]:
    if os.name != "nt" or any("\n" in t for t in texts):
        return None
    with tempfile.TemporaryDirectory(prefix="xiaoyan_words_") as tmp:
        src = Path(tmp) / "in.txt"
        src.write_text("\n".join(texts), encoding="utf-8")
        script = Path(tmp) / "seg.ps1"
        script.write_text(_SCRIPT, encoding="utf-8-sig")
        out = Path(tmp) / "out.json"
        try:
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                            "-TextFile", str(src), "-Out", str(out)], capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            rows = json.loads(out.read_text(encoding="utf-8-sig")).get("rows") or []
        except Exception:  # noqa: BLE001 - no word breaker: lines are cut by length
            return None
    if len(rows) != len(texts):
        return None
    result = []
    for text, tokens in zip(texts, rows):
        if isinstance(tokens, str):
            tokens = [tokens]                     # a single token arrives unwrapped
        # Token positions come back as zeros through PowerShell's projection of the
        # struct; the token texts are in order, so they are found in the line here.
        cuts, at = set(), 0
        for tok in tokens or []:
            i = text.find(str(tok), at)
            if i < 0:
                continue
            cuts.add(i)
            at = i + len(str(tok))
            cuts.add(at)
        result.append(frozenset(c for c in cuts if 0 < c < len(text)))
    return result


# ── words as a reader sees them (the language model, once per text) ──────────

_READ: dict[str, Optional[frozenset]] = {}
_READ_LIMIT = 1800          # characters asked at a time


def _ask_light(prompt: str) -> Optional[str]:
    """One answer from the light language model, or None (no key, no answer)."""
    try:
        import json as _json

        from app.agent import model_router
        from app.agent.providers.gemini import generate_once, thinking_config
        from app.security import keystore

        key = keystore.get_api_key("gemini")
        if not key:
            return None
        model = model_router.light_model("gemini") or model_router.select_model("gemini", model_router.FAST)
        config: dict = {"temperature": 0}
        # No thinking for a word list (20 s -> ~2 s). How THIS model is asked for that is
        # the provider's one decision; it was a 「"3.5" in the name」 here, so a newer light
        # model would have thought at its default again.
        thinking = thinking_config(model)
        if thinking:
            config["thinkingConfig"] = thinking
        body = _json.dumps({"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                            "generationConfig": config}).encode("utf-8")
        data = generate_once(model, body, key, timeout=30)
        cand = (data.get("candidates") or [{}])[0]
        return "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or [])).strip()
    except Exception:  # noqa: BLE001 - the caller decides without it; not remembered
        return None


def _read_by_model(text: str) -> Optional[frozenset]:
    """Word boundaries from the language model: the text back with a space between
    words, accepted only when it is the same characters. Windows' breaker read
    補不｜出現｜金 and 壁｜癌, and subtitle lines broke there (2026-10-26)."""
    got = _ask_light("把下面這段中文斷詞：在每個詞和詞之間加一個半形空格，成語、數字加單位（幾十萬、三個）、"
                     "固定說法（有沒有、看起來、親自）都算一個詞。一個字都不能改、不能增減，"
                     "只回傳加了空格的文字。\n\n" + text)
    if got is None:
        return None
    pieces = got.split()
    if "".join(pieces) != text or len(pieces) < 2:
        return None
    cuts, at = set(), 0
    for piece in pieces[:-1]:
        at += len(piece)
        cuts.add(at)
    return frozenset(cuts)


def subtitle_boundaries(text: str) -> Optional[frozenset]:
    """Where subtitle lines may break in `text`: the language model's reading of the
    words when it answers (kept on disk per text), else Windows' word breaker."""
    if not text:
        return None
    if text in _READ:
        return _READ[text] or boundaries(text)
    import hashlib

    from app import paths

    path = paths.DATA_ROOT / "word_breaks" / (hashlib.sha1(text.encode("utf-8")).hexdigest()[:24] + ".json")
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("text") == text:
            _READ[text] = frozenset(saved["cuts"])
            return _READ[text]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    found: set = set()
    for start in range(0, len(text), _READ_LIMIT):
        part = text[start:start + _READ_LIMIT]
        got = _read_by_model(part)
        if got is None:
            return boundaries(text)          # one part unread: nothing half-learned is kept
        found |= {start + c for c in got}
        if start + _READ_LIMIT < len(text):
            found.add(start + len(part))
    if len(_READ) > 256:
        _READ.clear()
    _READ[text] = frozenset(found)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"text": text, "cuts": sorted(found)}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return _READ[text]


# ── phrases: where a subtitle line reads best broken ─────────────────────────
# Words are not enough: 只｜看, 簽約｜前, 房屋｜總價 are each two words, and lines broke
# there - 「第三個坑是只｜看屋況好壞」「如果在簽約｜前沒有預留」 (2026-10-27). A phrase
# (意群) is what a reader takes in at once; a line should end between two of them.

_PHRASES: dict[str, Optional[frozenset]] = {}
PHRASE_VERSION = "2026-10-27"
_PHRASE_PROMPT = ("把下面的中文切成字幕用的意群，在意群和意群之間加「｜」，每段 3 到 8 個字。"
                  "緊密的短語不能拆開（例如：只看、簽約前、房屋總價、居住品質、不同時段、看起來、一成左右）；"
                  "「只、都、在、把、和、與、或」這類字跟著後面的詞；「…的＋短名詞」放在同一段"
                  "（違約金的風險、要買房的朋友），不要讓兩個字的名詞單獨一段。"
                  "例：如果在簽約前｜沒有預留｜足夠的流動資金；簽約後｜甚至可能面臨｜違約金的風險。"
                  "一個字都不能改、不能增減，標點照原樣，只回傳加了「｜」的文字。\n\n")


def _phrases_by_model(text: str) -> Optional[frozenset]:
    got = _ask_light(_PHRASE_PROMPT + text)
    if got is None:
        return None
    got = got.replace("|", "｜").strip()
    pieces = [x for x in got.split("｜")]
    if "".join(pieces) != text or len(pieces) < 2:
        return None
    cuts, at = set(), 0
    for piece in pieces[:-1]:
        at += len(piece)
        cuts.add(at)
    return frozenset(c for c in cuts if 0 < c < len(text))


def phrase_boundaries(text: str) -> Optional[frozenset]:
    """Where a subtitle line reads best broken in `text` (positions between two
    phrases), from the language model, kept on disk per text; None when it cannot
    answer - callers then break by words alone."""
    if not text:
        return None
    if text in _PHRASES:
        return _PHRASES[text]
    import hashlib

    from app import paths

    key = (PHRASE_VERSION + text).encode("utf-8")      # a changed prompt is asked again
    path = paths.DATA_ROOT / "word_breaks" / ("p_" + hashlib.sha1(key).hexdigest()[:24] + ".json")
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("text") == text:
            _PHRASES[text] = frozenset(saved["cuts"])
            return _PHRASES[text]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    found: set = set()
    for start in range(0, len(text), _READ_LIMIT):
        part = text[start:start + _READ_LIMIT]
        got = _phrases_by_model(part)
        if got is None:
            return None                      # not remembered: asked again next time
        found |= {start + c for c in got}
        if start + _READ_LIMIT < len(text):
            found.add(start + len(part))
    if len(_PHRASES) > 512:
        _PHRASES.clear()
    _PHRASES[text] = frozenset(found)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"text": text, "cuts": sorted(found)}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return _PHRASES[text]


def phrase_boundaries_many(texts: list) -> None:
    """Asks for several texts at once, in parallel (a film's scenes), so each later
    phrase_boundaries call is answered from what was kept."""
    todo = [t for t in dict.fromkeys(texts) if t and t not in _PHRASES]
    if not todo:
        return
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(6, len(todo))) as pool:
        list(pool.map(phrase_boundaries, todo))
