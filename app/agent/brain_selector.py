"""Hybrid brain selector — decide Flash (fast/cheap) vs Pro (deep) per task.

The user controls the policy and can always take over:
  mode = auto  : decide per task (this module) — the default
  mode = flash : lock Flash
  mode = pro   : lock Pro
A per-message force phrase (「用 Pro 重講」/「用 Flash」) overrides for THAT turn, even when
locked. The decision is transparent: every result carries a human `reason` (which rule /
classifier / bias fired) so the UI can show 「這次用 Flash（查詢類）」 and the user can correct it.

Auto decision order (the user's design):
  1. keyword/verb rules — instant for clear tasks (查/找/播/開… → Flash; 寫/分析/規劃… → Pro).
     Pro is checked FIRST so 「寫一篇查天氣的報告」 → Pro (writing dominates).
  2. ambiguous → classify_task on a cheap (provider-free) understanding.
  3. still unsure → BIAS Flash (daily is mostly simple; cheaper; user can re-ask with Pro).

Rules are DATA (defaults below), overridable + viewable via settings (`brain_rules`), so when
it mis-judges a category the user edits the keywords instead of touching code.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agent import model_router

FAST = model_router.FAST           # "fast"      → Flash
REASONING = model_router.REASONING  # "reasoning" → Pro

# Keyword rules are SHORTCUTS, not the brain — only HIGH-FREQUENCY, ZERO-CONTROVERSY verbs
# stay here; everything else is delegated to classify_task on the (provider-free) understanding.
# CAP (test-enforced): this table must NOT grow — when a category is mis-judged, fix the
# classify PRINCIPLE (see _clearly_complex), never add a keyword here. Removed (→ classify):
#   Flash: 放 開 看 算 實價 房價 均價 稅 費用   (歧義 / 房地產特化 / 長尾)
#   Pro:   報告(單獨) 評估 比較 文章 貼文        (歧義: 讀 vs 寫 / 簡單比較)
DEFAULT_FLASH_RULES = [
    "查", "找", "搜", "播", "列", "念",
    "天氣", "氣溫", "下雨", "股價", "股票", "新聞", "音樂", "歌", "影片",
    "網頁", "網站", "檔案", "資料夾", "電話", "地址",
]
DEFAULT_PRO_RULES = [
    "寫", "撰", "草擬", "分析", "規劃", "設計", "建置", "開發", "程式",
    "整理報告", "文案", "簡報", "傳單", "文宣",
    "企劃", "策略", "市場分析", "商業計畫", "提案",
    # 發文/發布是『創作＋發布』的深任務 → Pro，避免句中夾「新聞」就被誤判成 Flash 而胡言亂語。
    # （不放「貼文」：讀貼文 vs 寫貼文歧義，交給分類器判。）
    "發文", "發布", "草稿", "發一篇", "寫一篇", "po文", "發到", "貼到",
]
# 封頂:規則表是捷徑、不准長大。判錯改 classify 原則(_clearly_complex),不加 keyword。
RULE_CAP = {"flash": len(DEFAULT_FLASH_RULES), "pro": len(DEFAULT_PRO_RULES)}

# Per-message force phrases (single-turn takeover). Honoured even when a tier is locked.
_FORCE_PRO = re.compile(r"用\s*pro|改\s*pro|pro\s*重講|換\s*pro|用(更|比較)?(強|厲害|聰明)的?(腦|模型)?", re.I)
_FORCE_FLASH = re.compile(r"用\s*flash|改\s*flash|flash\s*重講|換\s*flash|用(更)?快的?(腦|模型)?", re.I)


def load_rules() -> dict[str, list[str]]:
    """The active keyword rules — user override from settings, else the defaults."""
    try:
        from app.db import database

        stored = database.get_setting("brain_rules", None)
        if isinstance(stored, dict):
            flash = stored.get("flash") or DEFAULT_FLASH_RULES
            pro = stored.get("pro") or DEFAULT_PRO_RULES
            return {"flash": list(flash), "pro": list(pro)}
    except Exception:  # noqa: BLE001
        pass
    return {"flash": list(DEFAULT_FLASH_RULES), "pro": list(DEFAULT_PRO_RULES)}


# KEEP: the write half of a live feature. _load() already reads the brain_rules
# setting on every selection, so the rules are honoured; nothing writes them yet
# because the settings page for editing them is not built. Deleting this would
# leave a setting that can be obeyed and never changed.
def save_rules(flash: list[str], pro: list[str]) -> dict[str, list[str]]:
    from app.db import database

    rules = {"flash": [w.strip() for w in (flash or []) if w.strip()],
             "pro": [w.strip() for w in (pro or []) if w.strip()]}
    database.set_setting("brain_rules", rules)
    return rules


def resolve_model(provider_name: str, decision: dict) -> Optional[str]:
    """The concrete model id for a decision's tier — an explicit ai_model override (env/DB,
    a developer pin) wins; else model_router maps the tier (fast→Flash, reasoning→Pro)."""
    import os

    from app.db import database

    explicit = os.environ.get("XIAOYAN_AI_MODEL") or database.get_setting("ai_model", None)
    if explicit:
        return explicit
    # The reasoning tier is filled by whatever measured best for it, which is now a
    # Flash model. Someone who says 「用 Pro」 or locks Pro asked for Pro by name.
    if decision.get("tier") == REASONING and decision.get("source") in ("forced", "locked"):
        return model_router.select_model(provider_name, REASONING, mode=model_router.MODE_QUALITY)
    return model_router.select_model(provider_name, decision.get("tier", FAST))


def detect_force(message: str) -> Optional[str]:
    """A single-turn 「用 Pro/Flash」 override → its tier, else None."""
    t = message or ""
    if _FORCE_PRO.search(t):
        return REASONING
    if _FORCE_FLASH.search(t):
        return FAST
    return None


# Two Pro words are ambiguous on their own. Measured on the owner's machine they sent
# 「我現在最前面的是哪個程式」 (which application) and 「幫我寫一段請假的訊息」 (three
# lines) to the reasoning model: 7-11 s instead of about 2 s on Flash. They now count
# only in the sense they were put in the table for - writing code, and writing
# something long. The table itself does not grow (RULE_CAP); a word that stops
# counting falls through to the flash rules, the classifier and the Flash bias.
_PRO_WORD_SENSE: dict[str, "re.Pattern[str]"] = {
    "程式": re.compile(r"(?:寫|開發|改|修|除錯|debug).{0,14}?程式|程式碼|程式設計|"
                      r"程式(?:語言|開發|錯誤|bug)|python|javascript|vba|巨集|script", re.I),
    "寫": re.compile(r"寫.{0,14}?(?:一篇|一份|篇|份|報告|文章|企劃|提案|計畫|計劃|論文|腳本|故事|"
                    r"文案|履歷|自傳|講稿|新聞稿|程式|小說|歌詞|說明書|教學|規格)"),
    # 樞紐分析 is an Excel feature: 「教我用 Excel 做樞紐分析」 is a how-to, 13.7 s on Pro.
    "分析": re.compile(r"(?<!樞紐)分析"),
    # 設計 is also a profession: 「寫一段自我介紹，我是做室內設計的」 went to Pro (12 s).
    # It counts when something is to BE designed.
    "設計": re.compile(r"(?:幫我|幫忙|來|重新|怎麼|如何)設計|設計(?:一|個|出|些|套|張|款|份)"),
}


def _first_hit(message: str, words: list[str]) -> Optional[str]:
    for w in words:
        if not w or w not in message:
            continue
        sense = _PRO_WORD_SENSE.get(w)
        if sense is not None and words is not DEFAULT_FLASH_RULES and not sense.search(message):
            continue
        return w
    return None


def decide(message: str, *, context: Optional[dict] = None, mode: str = "auto",
           understanding: Optional[dict] = None) -> dict[str, Any]:
    """Return {tier, reason, source, mode}. `source` ∈ forced|locked|rule|classifier|bias."""
    msg = message or ""
    mode = (mode or "auto").lower()

    forced = detect_force(msg)
    if forced is not None:
        return {"tier": forced, "mode": mode, "source": "forced",
                "reason": ("你指定這題用 " + ("Pro" if forced == REASONING else "Flash"))}

    if mode == "flash":
        return {"tier": FAST, "mode": mode, "source": "locked", "reason": "你鎖定 Flash"}
    if mode == "pro":
        return {"tier": REASONING, "mode": mode, "source": "locked", "reason": "你鎖定 Pro"}

    # auto
    rules = load_rules()
    hit = _first_hit(msg, rules["pro"])          # writing/analysis dominates → check first
    if hit:
        return {"tier": REASONING, "mode": mode, "source": "rule",
                "reason": f"偵測到「{hit}」→ 需要思考，用 Pro"}
    hit = _first_hit(msg, rules["flash"])
    if hit:
        # A cheap keyword must never downgrade a consequential decision, creative
        # deliverable, or high-stakes financial judgment. Resolve the provider-free
        # understanding only on a Flash-rule hit, then let a clear semantic complexity
        # signal veto the shortcut. Simple high-frequency commands keep the fast path.
        if understanding is None:
            try:
                from app.agent import understanding as und

                understanding = und.understand(msg, context or {})
            except Exception:  # noqa: BLE001
                understanding = None
        if (understanding is not None
                and model_router.classify_task(understanding) == REASONING
                and _clearly_complex(understanding, msg)):
            return {"tier": REASONING, "mode": mode, "source": "classifier",
                    "reason": "語意屬於需要判斷的任務，使用 Pro"}
        return {"tier": FAST, "mode": mode, "source": "rule",
                "reason": f"偵測到「{hit}」→ 簡單任務，用 Flash"}

    # ambiguous → cheap classifier on a provider-free understanding. classify_task DEFAULTS
    # to reasoning on uncertainty, so we only escalate to Pro when there's a CLEAR
    # complexity signal; anything merely unsure biases Flash (daily is mostly simple + cheap).
    u = understanding
    if u is None:
        try:
            from app.agent import understanding as und

            u = und.understand(msg, context or {})
        except Exception:  # noqa: BLE001
            u = None
    if u is not None and model_router.classify_task(u) == REASONING and _clearly_complex(u, msg):
        return {"tier": REASONING, "mode": mode, "source": "classifier",
                "reason": "看起來較複雜（分類器判斷）→ 用 Pro"}
    return {"tier": FAST, "mode": mode, "source": "bias",
            "reason": "一般任務 → 偏 Flash（快又省）"}


# A message is not a document. 「寫一封 email 跟客戶說貨會晚兩天到」 is compose_document
# and went to Pro (9.3 s); the same A/B that measured 「寫一段請假訊息」 found Flash
# writes these just as well in a third of the time. Something long (報告/企劃…) is
# already caught by the 寫 rule above, before the classifier is asked.
_SHORT_FORM_RE = re.compile(
    r"一封|一段|一句|一則|幾句|簡訊|訊息|e-?mail|信|回覆|回信|祝福|卡片|留言|短詩|標語|通知"
    # Post titles and hashtags are throwaway; a NAME (品牌名稱/店名) is a lasting business
    # decision and was put on Pro on purpose, so it is not listed here.
    r"|標題|hashtag", re.I)
_LONG_FORM_RE = re.compile(r"報告|企劃|提案|論文|文章|計畫書|計劃書|簡報|履歷|合約|規格|手冊|講義")


def _only_lists_options(u: dict, message: str) -> bool:
    """「有什麼省電的方法」 is decision_support because it asks for options, but it is a
    list of tips, not a choice to weigh: 16.5 s on Pro. A real decision says so -
    該不該 / 值不值得 / 比較優缺點 - and keeps Pro."""
    if u.get("intent") != "decision_support":
        return False
    from app.agent import understanding as und

    frames = und._DECISION_FRAMES + und._FINANCE_JUDGMENT
    return not any(f in (message or "") for f in frames)


def _short_message(u: dict, message: str) -> bool:
    text = message or ""
    return (u.get("intent") in ("compose_document", "compose", "draft_content",
                                "creative_generation")
            and bool(_SHORT_FORM_RE.search(text)) and not _LONG_FORM_RE.search(text))


def _clearly_complex(u: dict, message: str = "") -> bool:
    """A POSITIVE complexity signal that justifies Pro.

    Principle (this is where mis-judgements are fixed — NOT by adding brain keywords):
    真正偏 Pro 的是【創作 / 分析 / 規劃 / 多步草擬】這類深任務,或【高風險 / 必須釐清】的請求。
    『research / organize』本身【不算】複雜——「查一筆、算一下、比較兩個、整理一下」多半淺,
    應落到 bias→Flash;真正深的 research 會帶 compose/analyze/plan 意圖或 high-risk,由下列
    訊號擋下。(這條原則修掉了「實價/算開銷/比較手機被 research 誤判成 Pro」。)"""
    intent = u.get("intent", "")
    risk = u.get("risk_level") or u.get("risk") or "low"
    if risk != "high" and not u.get("clarification_required") and (
            _only_lists_options(u, message) or _short_message(u, message)):
        return False
    # Side-effect tasks need the stronger brain for RELIABLE honest verification (a weak model
    # confabulates 「做了/沒做」). 刪檔/存檔/整理/發布 改動真實狀態,值得 Pro;單純查詢/開啟維持 Flash。
    return bool(u.get("clarification_required")) or risk == "high" or intent in (
        "compose_document", "compose", "analyze", "plan", "decision_support",
        "creative_generation", "financial_guidance",
        "research_and_draft_for_review", "draft_content",
        "delete_files", "save_result", "organize", "publish_content", "schedule_content")
