from __future__ import annotations

import importlib.util
from pathlib import Path


_PATH = Path(__file__).resolve().parents[2] / "scripts" / "stt_accuracy_baseline.py"
_SPEC = importlib.util.spec_from_file_location("stt_accuracy_baseline", _PATH)
baseline = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(baseline)


def test_character_error_rate_ignores_punctuation_case_and_domain_normalization():
    assert baseline.character_error_rate("開啟 YouTube，查實價登錄", "開啟youtube查時價登陸") == 0.0


def test_keyword_recall_is_explicit_and_not_fuzzy_success():
    recall = baseline.keyword_recall("幫我打開 YouTube 播放音樂", ("youtube", "播放", "熱血音樂"))
    assert recall == 0.6667


def test_distance_handles_empty_and_substitution():
    assert baseline.character_error_rate("小言", "") == 1.0
    assert baseline.character_error_rate("小言", "小顏") == 0.5
