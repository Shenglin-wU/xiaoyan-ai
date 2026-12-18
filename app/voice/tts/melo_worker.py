"""MeloTTS worker — RUNS IN THE ISOLATED melotts venv, NOT the main app.

`runtime/voice_engines/melotts/.venv` has MeloTTS + torch + transformers; the main
app's bridge invokes THIS script via subprocess so none of that heavy stack ever enters
the main `.venv` (CANONICAL_MODULES rule). It synthesizes ONE clause of Chinese (or other
MeloTTS language) text to a wav file and prints a single JSON line to stdout:

    {"ok": true, "out": "<path>", "bytes": 390816, "language": "ZH", "speed": 1.0}

It NEVER fabricates audio — any failure prints {"ok": false, "error": "..."} and exits
non-zero. Pure CLI; no app imports (so it stays runnable in the bare venv). truststore
is injected so a first-run model download survives the box's Avast TLS interception.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

# The MeloTTS object is process-global so repeated --text calls in one process reuse the
# loaded model (the bridge currently spawns one process per clause; a persistent daemon
# is a later optimisation — model load is ~8s, synth ~ realtime on CPU).
_MODEL = None


def _get_model(language: str):
    global _MODEL
    if _MODEL is None:
        from melo.api import TTS  # noqa: PLC0415 — heavy import, isolated venv only

        _MODEL = TTS(language=language, device="cpu")
    return _MODEL


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--language", default="ZH")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--hf-home", default="")
    ap.add_argument("--speaker", default="")
    args = ap.parse_args()

    if not (args.text or "").strip():
        print(json.dumps({"ok": False, "error": "empty_text"}, ensure_ascii=False))
        return 1
    if args.hf_home:
        os.environ["HF_HOME"] = args.hf_home
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    # OS trust store so a first-run model download survives Avast TLS interception.
    try:
        import truststore  # noqa: PLC0415

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001
        pass

    try:
        model = _get_model(args.language)
        spk = model.hps.data.spk2id
        if args.speaker and args.speaker in spk:
            sid = spk[args.speaker]
        else:
            sid = list(spk.values())[0]      # ZH model has a single speaker
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        model.tts_to_file(args.text, sid, args.out, speed=args.speed)
        size = os.path.getsize(args.out) if os.path.isfile(args.out) else 0
        if size <= 0:
            print(json.dumps({"ok": False, "error": "no_audio_written"}, ensure_ascii=False))
            return 1
        print(json.dumps({"ok": True, "out": args.out, "bytes": size,
                          "language": args.language, "speed": args.speed},
                         ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001 — report honestly, never fake audio
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
