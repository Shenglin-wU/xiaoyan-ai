"""KWS wake-word worker — RUNS IN THE ISOLATED kws venv, NOT the main app.

`runtime/voice_engines/kws/.venv` has sherpa-onnx (+ sounddevice/pypinyin/sentencepiece
for live mode); the main app's bridge invokes THIS script via subprocess so none of
that ever enters the main `.venv` (CANONICAL_MODULES rule: no heavy voice deps in the
main env). The wake word is the user's CHOSEN assistant name — never a hard-coded
「小言」; `--wake-word` is tokenised to the model's pinyin scheme at runtime, so renaming
the assistant re-tokenises the keyword.

Two modes:

* file  (``--audio FILE``)  — detect the keyword in one wav, print ONE JSON line:
      {"ok": true, "detected": true, "keywords": ["小言"], "sample_rate": 22050}
* live  (``--listen``)      — open the microphone and STREAM one JSON line per event:
      {"event": "ready",     "wake_word": "小言", "tokens": "x iǎo y án"}
      {"event": "listening", "wake_word": "小言"}
      {"event": "wake",      "keyword": "小言", "time": 12.34}
      {"event": "error",     "error": "..."}

It NEVER fabricates a hit — "detected"/"wake" only when the spotter actually fired.
Pure CLI; no app imports (so it stays runnable in the bare venv). ``--self-test`` builds
the spotter from ``--wake-word`` and exits without opening the mic (offline-testable).
"""

from __future__ import annotations

import argparse
import array
import json
import os
import sys
import time
import wave
from pathlib import Path


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _pick(model_dir: Path, prefix: str) -> str:
    """Pick an onnx file by prefix, preferring the smaller int8 quantized variant."""
    cands = sorted(model_dir.glob(f"{prefix}-*.onnx"))
    int8 = [p for p in cands if p.name.endswith(".int8.onnx")]
    chosen = (int8 or cands)
    if not chosen:
        raise FileNotFoundError(f"no {prefix}*.onnx in {model_dir}")
    return str(chosen[0])


def _read_wav(path: str) -> tuple[int, "list[float]"]:
    """Read a mono/stereo 16-bit PCM wav → (sample_rate, float32 samples in [-1,1]).
    Stereo is downmixed to mono. sherpa-onnx resamples to 16k internally."""
    with wave.open(path, "rb") as w:
        ch, width, rate, n = (w.getnchannels(), w.getsampwidth(),
                              w.getframerate(), w.getnframes())
        raw = w.readframes(n)
    if width != 2:
        raise ValueError(f"unsupported sample width {width} (need 16-bit PCM)")
    pcm = array.array("h")
    pcm.frombytes(raw)
    if ch > 1:  # downmix interleaved channels to mono
        pcm = array.array("h", (sum(pcm[i:i + ch]) // ch
                                for i in range(0, len(pcm), ch)))
    samples = [s / 32768.0 for s in pcm]
    return rate, samples


def _tokeniser_for(model_dir: Path) -> tuple[str, str]:
    """(tokens_type, bpe_model path) for the model that is actually installed.

    Read from disk rather than from the configured name, so a leftover model
    from a previous name is tokenised the way IT needs, not the way the new
    name would suggest.
    """
    bpe = model_dir / "bpe.model"
    if bpe.is_file():
        return "bpe", str(bpe)
    return "ppinyin", ""


def _keywords_line(name: str, tokens_path: str, *, boost: float) -> tuple[str, str]:
    """Tokenise the wake word (the user's name) to the model's pinyin tokens and build a
    keywords line ``<tokens> :<boost> @<name>``. Returns (line, tokens_str). Raises if
    the name cannot be tokenised — never silently degrades to a wrong keyword."""
    import sherpa_onnx

    # The tokeniser must match the model: pinyin for the Mandarin model, BPE for the
    # English one. This was pinned to "ppinyin", so an English name could not be
    # tokenised no matter which model was installed - the product effectively refused
    # any assistant name that was not Chinese.
    kind, bpe = _tokeniser_for(Path(tokens_path).parent)
    extra = {"bpe_model": bpe} if bpe else {}
    toks = sherpa_onnx.text2token([name], tokens=tokens_path, tokens_type=kind, **extra)[0]
    if not toks:
        raise ValueError(f"cannot_tokenize_wake_word:{name}")
    tokens_str = " ".join(toks)
    return f"{tokens_str} :{boost:g} @{name}", tokens_str


def _build_spotter(model_dir: Path, keywords_file: str, *, threshold: float,
                   score: float, num_threads: int):
    import sherpa_onnx

    return sherpa_onnx.KeywordSpotter(
        tokens=str(model_dir / "tokens.txt"),
        encoder=_pick(model_dir, "encoder"),
        decoder=_pick(model_dir, "decoder"),
        joiner=_pick(model_dir, "joiner"),
        keywords_file=keywords_file,
        num_threads=num_threads,
        keywords_threshold=threshold,
        keywords_score=score,
        provider="cpu",
    )


def _resolve_keywords(model_dir: Path, args) -> str:  # noqa: ANN001
    """Return a keywords-file path for this run. If --wake-word is given, generate one
    from the name (next to the model); else require --keywords-file."""
    if args.wake_word:
        line, _ = _keywords_line(args.wake_word.strip(), str(model_dir / "tokens.txt"),
                                 boost=args.score)
        out = str(model_dir / "_xiaoyan_wake.txt")
        with open(out, "w", encoding="utf-8") as f:
            f.write(line + "\n")
        return out
    if not args.keywords_file or not os.path.isfile(args.keywords_file):
        raise FileNotFoundError(f"keywords_not_found: {args.keywords_file}")
    return args.keywords_file


def _run_file(model_dir: Path, args) -> int:  # noqa: ANN001
    """File mode: detect the keyword in one wav, print ONE JSON line."""
    if not os.path.isfile(args.audio):
        print(json.dumps({"ok": False, "error": f"audio_not_found: {args.audio}"},
                         ensure_ascii=False))
        return 1
    try:
        kwfile = _resolve_keywords(model_dir, args)
        spotter = _build_spotter(model_dir, kwfile, threshold=args.threshold,
                                 score=args.score, num_threads=args.num_threads)
        rate, samples = _read_wav(args.audio)
        stream = spotter.create_stream()
        stream.accept_waveform(rate, samples)
        stream.accept_waveform(rate, [0.0] * int(rate * 0.5))  # tail padding
        stream.input_finished()
        hits: list[str] = []
        while spotter.is_ready(stream):
            spotter.decode_stream(stream)
            r = spotter.get_result(stream)
            if r:
                hits.append(r)
                spotter.reset_stream(stream)
        print(json.dumps({"ok": True, "detected": bool(hits), "keywords": hits,
                          "sample_rate": rate}, ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001 — report honestly, never fake a detection
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        return 1


_cmd_seq = 0


def _capture_command(q, sample_rate: int, out_dir: str, *, max_sec: float = 8.0,
                     silence_sec: float = 1.0, start_timeout: float = 3.0,
                     energy_threshold: float = 0.012) -> "dict | None":
    """After a wake, record the user's command utterance from the SAME mic queue and save
    it as a 16k mono 16-bit wav (what whisper reads). Energy-VAD: wait up to start_timeout
    for speech, then record until silence_sec of trailing quiet OR max_sec. Returns
    {path, duration} or None if no speech was captured. No numpy (stdlib array/wave)."""
    global _cmd_seq
    block_sec = 0.1
    collected = array.array("f")
    started = False
    silence_run = 0.0
    waited = 0.0
    while True:
        try:
            buf = q.get(timeout=max_sec + 3)
        except Exception:  # noqa: BLE001 — queue Empty → stop
            break
        samples = array.array("f", buf)
        rms = (sum(s * s for s in samples) / len(samples)) ** 0.5 if samples else 0.0
        if not started:
            waited += block_sec
            if rms >= energy_threshold:
                started = True
                collected.extend(samples)
            elif waited >= start_timeout:
                return None                      # no speech after wake → honest no-command
            continue
        collected.extend(samples)
        if rms < energy_threshold:
            silence_run += block_sec
            if silence_run >= silence_sec:
                break
        else:
            silence_run = 0.0
        if len(collected) >= int(max_sec * sample_rate):
            break
    if len(collected) < int(0.3 * sample_rate):  # too short → nothing usable
        return None
    os.makedirs(out_dir, exist_ok=True)
    _cmd_seq += 1
    path = os.path.join(out_dir, f"cmd_{int(time.monotonic() * 1000)}_{_cmd_seq}.wav")
    pcm = array.array("h", (max(-32768, min(32767, int(s * 32767))) for s in collected))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return {"path": path, "duration": round(len(collected) / sample_rate, 2)}


def _run_live(model_dir: Path, args) -> int:  # noqa: ANN001
    """Live mode: open the mic and stream JSON wake events until killed."""
    name = (args.wake_word or "").strip()
    if not name:
        _emit({"event": "error", "error": "live_mode_needs_wake_word"})
        return 1
    try:
        line, tokens_str = _keywords_line(name, str(model_dir / "tokens.txt"), boost=args.score)
        kwfile = str(model_dir / "_xiaoyan_wake.txt")
        with open(kwfile, "w", encoding="utf-8") as f:
            f.write(line + "\n")
        spotter = _build_spotter(model_dir, kwfile, threshold=args.threshold,
                                 score=args.score, num_threads=args.num_threads)
    except Exception as e:  # noqa: BLE001
        _emit({"event": "error", "error": f"spotter_init_failed:{type(e).__name__}:{e}"})
        return 1

    _emit({"event": "ready", "wake_word": name, "tokens": tokens_str})
    if args.self_test:
        return 0

    try:
        import queue

        import sounddevice as sd
    except Exception as e:  # noqa: BLE001
        _emit({"event": "error", "error": f"audio_import_failed:{type(e).__name__}:{e}"})
        return 1

    sample_rate = 16000
    block = int(0.1 * sample_rate)  # 100 ms
    q: "queue.Queue" = queue.Queue()

    def _cb(indata, frames, time_info, status):  # noqa: ANN001
        if status:
            sys.stderr.write(f"audio_status:{status}\n")
        q.put(bytes(indata))

    stream = spotter.create_stream()
    try:
        with sd.RawInputStream(samplerate=sample_rate, blocksize=block, dtype="float32",
                               channels=1, callback=_cb):
            _emit({"event": "listening", "wake_word": name})
            while True:
                # RawInputStream(dtype="float32") → raw little-endian float32 bytes;
                # decode with stdlib array (no numpy dep) → accept_waveform takes a list.
                samples = array.array("f", q.get()).tolist()
                stream.accept_waveform(sample_rate, samples)
                while spotter.is_ready(stream):
                    spotter.decode_stream(stream)
                hit = spotter.get_result(stream)
                if hit:
                    spotter.reset_stream(stream)
                    _emit({"event": "wake", "keyword": hit, "time": round(time.monotonic(), 3)})
                    if args.capture_command:
                        # Record the command that follows the wake → wav for whisper (Stage 2).
                        with q.mutex:                # drop wake-word audio still queued
                            q.queue.clear()
                        cap = _capture_command(q, sample_rate, args.audio_out_dir or ".")
                        if cap:
                            _emit({"event": "command_audio", "path": cap["path"],
                                   "duration": cap["duration"]})
                        else:
                            _emit({"event": "no_command"})   # honest: woke but heard nothing
                        stream = spotter.create_stream()     # fresh stream, resume listening
    except KeyboardInterrupt:
        return 0
    except Exception as e:  # noqa: BLE001
        _emit({"event": "error", "error": f"mic_loop_failed:{type(e).__name__}:{e}"})
        return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--audio", default="", help="file mode: wav to scan for the wake word")
    ap.add_argument("--listen", action="store_true", help="live mode: open the microphone")
    ap.add_argument("--wake-word", default="", help="使用者為小言取的名字（喚醒詞，動態 tokenise）")
    ap.add_argument("--keywords-file", default="", help="file mode: pre-built keywords file")
    ap.add_argument("--self-test", action="store_true", help="建好 spotter 後結束，不開麥克風")
    ap.add_argument("--capture-command", action="store_true",
                    help="live: 喚醒後錄下接著說的指令存成 wav（Stage 2，供 whisper 轉文字）")
    ap.add_argument("--audio-out-dir", default="", help="capture-command 的 wav 輸出資料夾")
    ap.add_argument("--threshold", type=float, default=0.25)
    # 2.0 boosts a SHORT 2-syllable keyword enough to fire while a sentence with no wake
    # word stays silent — first-pass value, NOT false-trigger tuned (later calibration).
    ap.add_argument("--score", type=float, default=2.0)
    ap.add_argument("--num-threads", type=int, default=1)
    args = ap.parse_args()

    model_dir = Path(args.model_dir)
    if not (model_dir / "tokens.txt").is_file():
        msg = {"event": "error", "error": f"model_not_found:{model_dir}"} if args.listen \
            else {"ok": False, "error": f"model_not_found:{model_dir}"}
        print(json.dumps(msg, ensure_ascii=False))
        return 1

    if args.listen or args.self_test:
        return _run_live(model_dir, args)
    if not args.audio:
        print(json.dumps({"ok": False, "error": "no_mode: pass --audio or --listen"},
                         ensure_ascii=False))
        return 1
    return _run_file(model_dir, args)


if __name__ == "__main__":
    sys.exit(main())
