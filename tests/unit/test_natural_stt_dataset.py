import json
from pathlib import Path

from app.voice.stt.evaluation import error_rates


def test_natural_dataset_has_50_varied_non_template_utterances():
    path = Path(__file__).parents[1] / "fixtures" / "voice" / "taiwan_natural_50.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert len(rows) == 50
    assert len({row["text"] for row in rows}) == 50
    assert len({row["kind"] for row in rows}) >= 10
    assert sum("幫我" in row["text"] for row in rows) < 20


def test_error_rates_measure_character_and_word_errors():
    exact = error_rates("Threads 上的脆文", "Threads 上的脆文")
    wrong = error_rates("楊梅下午會下雨", "楊冪下午會下雨")
    assert exact == {"cer": 0.0, "wer": 0.0}
    assert wrong["cer"] > 0
    assert wrong["wer"] > 0
