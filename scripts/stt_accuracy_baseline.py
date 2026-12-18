"""Synthetic Taiwan-Mandarin STT regression baseline for base/small Whisper.

Windows SAPI generates deterministic speech in a temporary directory. This is
useful for model/configuration A/B regression checks, but is explicitly not a
physical microphone, room-noise, accent, or real-user quality sample.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.voice import transcript_filter  # noqa: E402


_S2TW = None


CASES = [
    ("greeting_en", "Friday 早安", ("friday", "早安")),
    ("wake", "小言起床", ("小言", "起床")),
    ("youtube_music", "幫我開啟 YouTube 播放熱血音樂", ("youtube", "播放", "熱血音樂")),
    ("real_estate", "幫我查桃園市楊梅區中山路的實價登錄", ("桃園市", "楊梅區", "中山路", "實價登錄")),
    ("pdf", "幫我把這份資料整理成 PDF", ("資料", "整理", "pdf")),
    ("line_reply", "幫我打開 LINE 回覆最新留言", ("line", "回覆", "留言")),
    ("screenshot", "幫我截圖並儲存到下載資料夾", ("截圖", "儲存", "下載資料夾")),
    ("reminder", "明天下午三點提醒我繳健保費", ("明天", "下午三點", "提醒", "健保費")),
    ("invoice", "查詢統一編號和電子發票", ("統一編號", "電子發票")),
    ("chrome_weather", "打開 Chrome 搜尋台北天氣", ("chrome", "搜尋", "台北", "天氣")),
    ("continue", "繼續剛才的任務", ("繼續", "剛才", "任務")),
    ("stop", "停止，不要再執行", ("停止", "不要", "執行")),
    ("gmail", "幫我開啟 Gmail 回覆郵件", ("gmail", "回覆", "郵件")),
    ("excel_pdf", "幫我把 Excel 匯出成 PDF", ("excel", "匯出", "pdf")),
    ("labor", "我想查勞保年資", ("勞保", "年資")),
]


def _compact(value: str) -> str:
    global _S2TW
    text = value or ""
    if _S2TW is None:
        try:
            import opencc
            _S2TW = opencc.OpenCC("s2twp")
        except Exception:  # noqa: BLE001
            _S2TW = False
    if _S2TW:
        text = _S2TW.convert(text)
    text = transcript_filter.normalize_domain_terms(text)
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text.lower())


def _distance(left: str, right: str) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for row, char in enumerate(left, 1):
        current = [row]
        for col, other in enumerate(right, 1):
            current.append(min(current[-1] + 1, previous[col] + 1,
                               previous[col - 1] + (char != other)))
        previous = current
    return previous[-1]


def character_error_rate(expected: str, actual: str) -> float:
    expected_compact = _compact(expected)
    actual_compact = _compact(actual)
    return round(_distance(expected_compact, actual_compact) / max(1, len(expected_compact)), 4)


def keyword_recall(actual: str, keywords: tuple[str, ...]) -> float:
    compact = _compact(actual)
    hits = sum(1 for keyword in keywords if _compact(keyword) in compact)
    return round(hits / max(1, len(keywords)), 4)


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return round(ordered[index], 1)


def _generate_audio(folder: Path) -> list[Path]:
    paths = []
    for case_id, text, _keywords in CASES:
        output = folder / f"{case_id}.wav"
        escaped_path = str(output).replace("'", "''")
        escaped_text = text.replace("'", "''")
        script = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
foreach ($v in $s.GetInstalledVoices()) {{
  if ($v.VoiceInfo.Culture.Name -like 'zh*') {{ $s.SelectVoice($v.VoiceInfo.Name); break }}
}}
$s.Rate = 0
$s.SetOutputToWaveFile('{escaped_path}')
$s.Speak('{escaped_text}')
$s.Dispose()
"""
        subprocess.run(["powershell", "-NoProfile", "-Command", script],
                       capture_output=True, text=True, timeout=30, check=True)
        paths.append(output)
    return paths


def _evaluate_model(model_name: str, audio_paths: list[Path]) -> dict:
    from faster_whisper import WhisperModel

    model_root = ROOT / "runtime" / "whisper_models"
    load_started = time.perf_counter()
    model = WhisperModel(model_name, device="cpu", compute_type="int8",
                         download_root=str(model_root), local_files_only=True)
    load_ms = (time.perf_counter() - load_started) * 1000
    results = []
    latencies = []
    for (case_id, expected, keywords), path in zip(CASES, audio_paths):
        started = time.perf_counter()
        segments, _info = model.transcribe(
            str(path), language="zh", vad_filter=False, beam_size=2,
            temperature=0.0, condition_on_previous_text=False,
            no_repeat_ngram_size=3, no_speech_threshold=0.6,
        )
        actual = "".join(segment.text for segment in segments).strip()
        elapsed_ms = (time.perf_counter() - started) * 1000
        latencies.append(elapsed_ms)
        results.append({
            "case_id": case_id,
            "expected": expected,
            "actual": actual,
            "normalized_actual": transcript_filter.normalize_domain_terms(
                _S2TW.convert(actual) if _S2TW else actual
            ),
            "character_error_rate": character_error_rate(expected, actual),
            "keyword_recall": keyword_recall(actual, keywords),
            "latency_ms": round(elapsed_ms, 1),
        })
    cer = [item["character_error_rate"] for item in results]
    recall = [item["keyword_recall"] for item in results]
    return {
        "model": model_name,
        "case_count": len(results),
        "load_ms": round(load_ms, 1),
        "mean_character_error_rate": round(statistics.mean(cer), 4),
        "mean_keyword_recall": round(statistics.mean(recall), 4),
        "latency": {
            "p50_ms": round(statistics.median(latencies), 1),
            "p95_ms": _percentile(latencies, 0.95),
            "max_ms": round(max(latencies), 1),
        },
        "cases": results,
    }


def run(models: list[str]) -> dict:
    with tempfile.TemporaryDirectory(prefix="xiaoyan-stt-baseline-") as temp:
        audio_paths = _generate_audio(Path(temp))
        results = []
        errors = []
        for model in models:
            try:
                results.append(_evaluate_model(model, audio_paths))
            except Exception as exc:  # noqa: BLE001
                errors.append({"model": model, "error": f"{type(exc).__name__}: {exc}"})
    ranked = sorted(results, key=lambda item: (
        -item["mean_keyword_recall"], item["mean_character_error_rate"],
        item["latency"]["p95_ms"],
    ))
    return {
        "ok": bool(results) and not errors,
        "models": results,
        "recommended_by_synthetic_baseline": ranked[0]["model"] if ranked else "",
        "errors": errors,
        "honesty": "synthetic_sapi_audio_not_physical_microphone_or_real_user_evidence",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default="base,small")
    parser.add_argument("--output", default="reports/stt-accuracy-baseline.json")
    args = parser.parse_args()
    report = run([item.strip() for item in args.models.split(",") if item.strip()])
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "models"},
                     ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
