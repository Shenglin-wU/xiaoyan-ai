"""brain_selector refactor lock (規則降為捷徑,classify 當預設大腦).

- Accuracy on brain_eval.jsonl must stay ≥ baseline (15/20=75%); the refactor reached 17/20.
- The rule table is a CAPPED shortcut list — it must not grow, and the removed (delegated)
  keywords must stay gone (fix mis-judges via the classify PRINCIPLE, never a new keyword).
- The classify principle: simple research/lookup/calc → Flash (not Pro just for being research).
"""

from __future__ import annotations

import json
from pathlib import Path

from app.agent import brain_selector as bs

_EVAL = Path(__file__).resolve().parents[1] / "data" / "brain_eval.jsonl"
_TIER = {bs.FAST: "flash", bs.REASONING: "pro"}


def _cases():
    return [json.loads(ln) for ln in _EVAL.read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_eval_accuracy_at_least_baseline():
    cases = _cases()
    correct = sum(1 for c in cases
                  if _TIER.get(bs.decide(c["msg"])["tier"]) == c["expected"])
    assert correct >= 17, f"accuracy regressed: {correct}/{len(cases)} (baseline 15, refactor 17)"


def test_rule_table_capped_and_not_grown():
    rules = bs.load_rules()
    assert len(rules["flash"]) <= bs.RULE_CAP["flash"]
    assert len(rules["pro"]) <= bs.RULE_CAP["pro"]


def test_removed_keywords_are_gone():
    # delegated to classify — must NOT be re-added as shortcuts
    for w in ("放", "開", "看", "算", "實價", "房價", "均價", "稅", "費用"):
        assert w not in bs.DEFAULT_FLASH_RULES
    for w in ("評估", "比較", "文章", "貼文"):
        assert w not in bs.DEFAULT_PRO_RULES
    assert "報告" not in bs.DEFAULT_PRO_RULES and "整理報告" in bs.DEFAULT_PRO_RULES  # 單獨「報告」移除


def test_kept_high_freq_shortcuts_present():
    for w in ("查", "新聞", "天氣", "股價", "播", "檔案"):
        assert w in bs.DEFAULT_FLASH_RULES
    for w in ("寫", "分析", "規劃", "程式", "文案"):
        assert w in bs.DEFAULT_PRO_RULES


def test_principle_simple_research_is_flash_not_pro():
    # the fixed principle: a plain lookup/compare/calc is Flash even though intent=research
    for msg in ("查桃園楊梅的實價登錄成交價", "幫我算這個月總共花了多少錢",
                "幫我比較這兩支手機哪支電池比較大"):
        assert _TIER.get(bs.decide(msg)["tier"]) == "flash", msg
