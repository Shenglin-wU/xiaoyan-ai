"""Whisper STT worker — RUNS IN THE ISOLATED whisper venv, NOT the main app.

`runtime/voice_engines/whisper/.venv` has faster-whisper + its heavy deps
(ctranslate2 / onnxruntime / av); the main app's `LocalSTT` invokes THIS script via
subprocess so none of that ever enters the main `.venv` (CANONICAL_MODULES rule:
no heavy voice/GPU deps in the main env). It reads one audio file and prints a single
JSON line to stdout: {"ok": true, "text": "...", "language": "...", "duration": n}.
It NEVER fabricates output — any failure prints {"ok": false, "error": "..."} and
exits non-zero. Pure CLI; no app imports (so it stays runnable in the bare venv).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default="")
    ap.add_argument("--benchmark", action="store_true")
    ap.add_argument("--language", default="zh")
    ap.add_argument("--model", default="small")
    ap.add_argument("--hf-home", default="")
    ap.add_argument("--compute-type", default="int8")
    # Never inject command sentences or a vocabulary prompt. Whisper can echo
    # prompts into silence/noise and create words the user never said.
    ap.add_argument("--initial-prompt", default="")
    # Subtitles need WHEN each line was said, not only what.
    ap.add_argument("--segments", action="store_true")
    # Editing by what is said needs each word's own time (cuts between words).
    ap.add_argument("--words", action="store_true")
    args = ap.parse_args()

    if not args.benchmark and not os.path.isfile(args.audio):
        print(json.dumps({"ok": False, "error": f"audio_not_found: {args.audio}"},
                         ensure_ascii=False))
        return 1
    if args.hf_home:
        os.environ["HF_HOME"] = args.hf_home
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    # Use the OS trust store so a first-run model download survives the machine's
    # Avast TLS interception (same fix the main app uses). Best-effort.
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001
        pass

    try:
        from faster_whisper import WhisperModel

        lang = (args.language or "").lower()
        lang = "zh" if lang.startswith("zh") else (lang or None)
        peak_mb = 0.0
        stop_probe = threading.Event()

        def probe_memory() -> None:
            nonlocal peak_mb
            try:
                import psutil

                process = psutil.Process(os.getpid())
                while not stop_probe.wait(0.01):
                    peak_mb = max(peak_mb, process.memory_info().rss / (1024 * 1024))
            except Exception:  # noqa: BLE001
                return

        probe = threading.Thread(target=probe_memory, daemon=True)
        probe.start()
        init_started = time.perf_counter()
        model = WhisperModel(args.model, device="cpu", compute_type=args.compute_type,
                             download_root=args.hf_home or None)
        init_ms = (time.perf_counter() - init_started) * 1000.0
        if args.benchmark:
            import numpy as np

            duration_s = 2.0
            sample_rate = 16_000
            # Fixed deterministic low-amplitude waveform.  The text is irrelevant;
            # the benchmark measures the real encoder/decoder inference path.
            t = np.arange(int(duration_s * sample_rate), dtype=np.float32) / sample_rate
            audio = (0.015 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
            infer_started = time.perf_counter()
            segments, _info = model.transcribe(
                audio, language="zh", beam_size=1, vad_filter=False,
                condition_on_previous_text=False,
            )
            list(segments)
            inference_ms = (time.perf_counter() - infer_started) * 1000.0
            stop_probe.set()
            probe.join(timeout=0.2)
            print(json.dumps({
                "ok": True,
                "benchmark": "whisper_inference_v1",
                "model": args.model,
                "audio_duration_s": duration_s,
                "init_ms": round(init_ms, 1),
                "inference_ms": round(inference_ms, 1),
                "rtf": round((inference_ms / 1000.0) / duration_s, 4),
                "peak_memory_mb": round(peak_mb, 1),
            }, ensure_ascii=False))
            return 0
        segments, info = model.transcribe(
            args.audio, language=lang, beam_size=5,
            initial_prompt=args.initial_prompt or None, vad_filter=True,
            word_timestamps=bool(args.words))
        segments = list(segments)
        text = "".join(seg.text for seg in segments).strip()
        if args.segments or args.words:
            stop_probe.set()
            out = {"ok": True, "text": text, "language": info.language,
                   "duration": float(info.duration),
                   "segments": [[round(s.start, 2), round(s.end, 2), s.text.strip()]
                                for s in segments if s.text.strip()]}
            if args.words:
                out["words"] = [[round(w.start, 2), round(w.end, 2), w.word.strip()]
                                for s in segments for w in (s.words or []) if w.word.strip()]
            print(json.dumps(out, ensure_ascii=False))
            return 0
        stop_probe.set()
        print(json.dumps({"ok": True, "text": text, "language": info.language,
                          "duration": float(info.duration)}, ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001 — report honestly, never fake a transcript
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
