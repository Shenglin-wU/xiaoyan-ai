"""stock_footage_key: the owner's free Pexels / Pixabay key for real stock footage in films.

The key is taken from the clipboard on the owner's request - typed into the chat it would
be kept in the conversation - checked with one tiny search, and stored in the OS keystore.
It is never repeated back.
"""

from __future__ import annotations

import re

from app.media import stock_footage
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_NAMES = {"pexels": "Pexels", "pixabay": "Pixabay"}
# Pexels keys are a long run of letters and digits; Pixabay's are digits-hex.
_KEY_RE = {"pexels": re.compile(r"\b[A-Za-z0-9]{40,64}\b"),
           "pixabay": re.compile(r"\b\d{5,10}-[0-9a-f]{20,40}\b")}
_SIGN_UP = {"pexels": "https://www.pexels.com/api/", "pixabay": "https://pixabay.com/api/docs/"}


def _status_text() -> str:
    have = stock_footage.configured()
    if not have:
        return ("還沒設定實拍素材的金鑰：做影片時會用 AI 畫圖。要用真實的免版權影片，到 "
                f"{_SIGN_UP['pexels']}（Pexels）或 {_SIGN_UP['pixabay']}（Pixabay）免費申請金鑰，"
                "複製起來後跟我說「把剪貼簿裡的 Pexels 金鑰存起來」。")
    return "已設定實拍素材金鑰：" + "、".join(_NAMES[p] for p in have) + "。做影片時適合實拍的畫面會優先用真實影片。"


def _key(payload: dict, *, read_clipboard=None, check=None) -> ToolResult:
    action = str(payload.get("action") or "status")
    provider = str(payload.get("provider") or "pexels").lower()
    if provider not in _NAMES:
        return results.fail("unknown_provider", "只支援 Pexels 或 Pixabay。")
    if action == "status":
        return results.ok(_status_text(), {"configured": stock_footage.configured()}, verified=True)
    if action == "remove":
        stock_footage.remove_key(provider)
        return results.ok(f"已刪除 {_NAMES[provider]} 金鑰。", {"configured": stock_footage.configured()},
                          executed=True, verified=provider not in stock_footage.configured())
    if read_clipboard is None:
        from app.system import clipboard

        read_clipboard = clipboard.read_text
    clip = read_clipboard()
    found = _KEY_RE[provider].search(getattr(clip, "text", "") or "") if getattr(clip, "ok", False) else None
    if found is None:
        return results.fail("no_key_in_clipboard",
                            f"剪貼簿裡沒有看起來像 {_NAMES[provider]} 金鑰的文字。請到 {_SIGN_UP[provider]} "
                            "複製金鑰後再跟我說一次（我不會把金鑰顯示出來）。")
    ok, why = (check or stock_footage.check_key)(provider, found.group(0))
    if not ok:
        return results.fail("key_refused", f"{_NAMES[provider]} 不接受這組金鑰（{why}），所以沒有存。")
    stock_footage.save_key(provider, found.group(0))
    return results.ok(f"{_NAMES[provider]} 金鑰已存好、也測試過可以用。之後做影片，適合實拍的畫面會用真實的免版權影片。",
                      {"configured": stock_footage.configured()}, executed=True,
                      verified=provider in stock_footage.configured(),
                      verification_evidence=["key_checked_with_one_search", "stored_in_keystore"])


register(ToolSpec(
    name="stock_footage_key",
    description=("管理做影片用的實拍免版權素材金鑰（Pexels、Pixabay，免費申請）：action=save 從剪貼簿讀金鑰、"
                 "測試後存進系統金鑰庫（使用者要先把金鑰複製起來；不要叫他把金鑰貼在對話裡）；"
                 "status 看設定了哪些；remove 刪除。provider 是 pexels 或 pixabay。"),
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": ["save", "status", "remove"]},
        "provider": {"type": "string", "enum": ["pexels", "pixabay"]}}},
    handler=_key, capability=lambda: True,
    payload_mapper=lambda a: {"action": a.get("action"), "provider": a.get("provider")},
    risk_level="low", state=STABLE, has_integration_test=True, domain="media",
    capability_category="system",
))
