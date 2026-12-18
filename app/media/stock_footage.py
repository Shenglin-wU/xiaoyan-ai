"""Real stock footage for a produced film, from Pexels and Pixabay (the owner's free keys).

The idea comes from MoneyPrinterTurbo (harry0703, MIT): a scene that is better shown than
drawn gets a real clip found by short English search terms, filtered by orientation and
resolution, long enough for what is said over it. Written here for 小言's scenes; no code
was copied. Both services are free but need the user's own key (Pexels: Authorization
header; Pixabay: key parameter); keys live in the OS keystore, never in a message. Clips
are cached for a day, and each one keeps who made it and where it came from so the reply
can say so.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

PROVIDERS = ("pexels", "pixabay")
_KEY_NAME = {"pexels": "stock_pexels", "pixabay": "stock_pixabay"}
CACHE_S = 24 * 3600


def key_for(provider: str) -> Optional[str]:
    from app.security import keystore

    try:
        return keystore.get_api_key(_KEY_NAME[provider]) or None
    except Exception:  # noqa: BLE001
        return None


def save_key(provider: str, key: str) -> None:
    from app.security import keystore

    keystore.save_api_key(_KEY_NAME[provider], key)


def remove_key(provider: str) -> None:
    from app.security import keystore

    keystore.delete_api_key(_KEY_NAME[provider])


def configured() -> list[str]:
    return [p for p in PROVIDERS if key_for(p)]


def _get_json(url: str, headers: Optional[dict] = None, timeout: float = 20.0) -> dict:
    from app.providers import http_client_factory

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 XiaoyanAI", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout, context=http_client_factory.urllib_context()) as r:
        return json.loads(r.read().decode("utf-8"))


def check_key(provider: str, key: str, *, get=None) -> tuple[bool, str]:
    """(works, why not). One tiny search; a refused key is said plainly."""
    get = get or _get_json
    try:
        if provider == "pexels":
            get("https://api.pexels.com/videos/search?query=city&per_page=1", {"Authorization": key})
        else:
            get("https://pixabay.com/api/videos/?" + urllib.parse.urlencode({"key": key, "q": "city", "per_page": 3}))
        return True, ""
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403):
            return False, "金鑰不對或還沒啟用"
        return False, f"服務回應 HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001
        return False, f"連不上（{type(exc).__name__}）"


def _orientation(aspect: str) -> str:
    from app.media import aspects

    shape = aspects.normalize(aspect)
    if shape in ("original", ""):
        shape = "9:16"
    try:
        w, h = (float(x) for x in shape.split(":"))
    except ValueError:
        return "portrait"
    return "portrait" if h > w else "landscape" if w > h else "square"


def _pexels(terms: str, orientation: str, key: str, get) -> list[dict]:
    data = get("https://api.pexels.com/videos/search?" + urllib.parse.urlencode(
        {"query": terms, "orientation": orientation, "per_page": 15}), {"Authorization": key})
    out = []
    for v in data.get("videos") or []:
        for f in v.get("video_files") or []:
            if str(f.get("file_type") or "").endswith("mp4") and f.get("link") and f.get("width"):
                out.append({"url": f["link"], "width": int(f["width"]), "height": int(f.get("height") or 0),
                            "seconds": float(v.get("duration") or 0), "by": (v.get("user") or {}).get("name", ""),
                            "page": v.get("url", ""), "source": "Pexels"})
    return out


def _pixabay(terms: str, orientation: str, key: str, get) -> list[dict]:
    data = get("https://pixabay.com/api/videos/?" + urllib.parse.urlencode(
        {"key": key, "q": terms, "per_page": 15, "safesearch": "true"}))
    out = []
    for h in data.get("hits") or []:
        for size in ("large", "medium", "small"):
            f = (h.get("videos") or {}).get(size) or {}
            if f.get("url") and f.get("width"):
                out.append({"url": f["url"], "width": int(f["width"]), "height": int(f.get("height") or 0),
                            "seconds": float(h.get("duration") or 0), "by": h.get("user", ""),
                            "page": h.get("pageURL", ""), "source": "Pixabay"})
    return out


def choose(candidates: list[dict], orientation: str, need_seconds: float, long_side: int = 1920) -> Optional[dict]:
    """The clip that fits: the right way round, long enough, closest to the film's size
    (not a 4K file for a 1080 film), seen first among equals."""
    def right_way(c):
        if not c["height"]:
            return orientation == "landscape"
        return {"portrait": c["height"] > c["width"], "landscape": c["width"] > c["height"],
                "square": abs(c["width"] - c["height"]) < 0.1 * c["width"]}[orientation]
    fit = [c for c in candidates if right_way(c) and max(c["width"], c["height"]) >= 720]
    if not fit:
        return None
    long_enough = [c for c in fit if c["seconds"] >= need_seconds] or fit
    return min(long_enough, key=lambda c: abs(max(c["width"], c["height"]) - long_side))


def _cache_dir() -> Path:
    from app import paths

    d = paths.DATA_ROOT / "stock_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _download(url: str, to: Path) -> None:
    from app.files import download

    download.to_file(url, to, user_agent="Mozilla/5.0 XiaoyanAI")


def find(terms: str, aspect: str, need_seconds: float, *, get=None, download=None,
         keys: Optional[dict] = None) -> Optional[dict]:
    """{"path", "by", "page", "source"} for a clip of `terms`, or None (no key, nothing
    fitting, or the services unreachable - the scene is then drawn as before)."""
    terms = " ".join(str(terms or "").split())[:60]
    if not terms:
        return None
    get = get or _get_json
    keys = keys if keys is not None else {p: key_for(p) for p in PROVIDERS}
    orientation = _orientation(aspect)
    candidates: list[dict] = []
    for provider, search in (("pexels", _pexels), ("pixabay", _pixabay)):
        if not keys.get(provider):
            continue
        try:
            candidates += search(terms, orientation, keys[provider], get)
        except Exception:  # noqa: BLE001 - one service down is not the scene failing
            continue
        if choose(candidates, orientation, need_seconds):
            break
    pick = choose(candidates, orientation, need_seconds)
    if pick is None:
        return None
    name = hashlib.sha1(pick["url"].encode("utf-8")).hexdigest()[:20] + ".mp4"
    path = _cache_dir() / name
    if not (path.exists() and time.time() - path.stat().st_mtime < CACHE_S and path.stat().st_size > 10_000):
        try:
            (download or _download)(pick["url"], path)
        except Exception:  # noqa: BLE001
            path.unlink(missing_ok=True)
            return None
    return {"path": path, "by": pick["by"], "page": pick["page"], "source": pick["source"]}


def finder() -> Optional[Callable[[str, str, float], Optional[dict]]]:
    """The callable produce() uses, or None when no key is set."""
    return find if configured() else None
