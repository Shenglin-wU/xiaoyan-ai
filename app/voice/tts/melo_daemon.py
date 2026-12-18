"""Persistent MeloTTS daemon — RUNS IN THE ISOLATED melotts venv, NOT the main app.

Why a daemon: loading the MeloTTS model costs ~8 s. A subprocess-per-clause makes every
spoken reply wait that long. This long-lived process loads the ZH model ONCE, then serves
many synthesis requests over stdin/stdout (one JSON line each) so the second reply onward
is just inference (~realtime on CPU). The main app talks to it via `melo_daemon_client`.

Protocol (one JSON object per line):
  startup  -> {"ready": true}                       (or {"ready": false, "error": ...})
  request  <- {"id": 1, "text": "...", "out": "C:/.../a.wav", "speed": 1.0}
  response -> {"id": 1, "ok": true, "out": "...", "bytes": 390816}
                                                     (or {"id": 1, "ok": false, "error": ...})

ONLY these JSON lines go to the real stdout; MeloTTS' own chatter is redirected to stderr,
so the client's stdout stream is clean. No app imports (runs in the bare venv). It never
fabricates audio — a failed synth answers ok=false and keeps serving.
"""

from __future__ import annotations

import json
import os
import sys

# Keep a handle to the REAL stdout, then route every later print (incl. MeloTTS' progress
# lines and tqdm) to stderr so the client's stdout carries ONLY our JSON protocol lines.
_REAL_STDOUT = sys.stdout
sys.stdout = sys.stderr


def _emit(obj: dict) -> None:
    _REAL_STDOUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    _REAL_STDOUT.flush()


def _load_model(language: str):
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001
        pass
    from melo.api import TTS

    return TTS(language=language, device="cpu")


def main() -> int:
    language = os.environ.get("XIAOYAN_MELO_LANG", "ZH")
    try:
        model = _load_model(language)
        spk = model.hps.data.spk2id
        default_sid = list(spk.values())[0]
    except Exception as e:  # noqa: BLE001 — report load failure honestly, then exit
        _emit({"ready": False, "error": f"{type(e).__name__}: {e}"})
        return 1
    _emit({"ready": True, "language": language})

    for line in sys.stdin:                       # blocks until the client sends a request
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:  # noqa: BLE001
            _emit({"ok": False, "error": "bad_request_json"})
            continue
        rid = req.get("id")
        text = (req.get("text") or "").strip()
        out = req.get("out") or ""
        speed = float(req.get("speed") or 1.0)
        if not text or not out:
            _emit({"id": rid, "ok": False, "error": "empty_text_or_out"})
            continue
        try:
            sid = default_sid
            spk_name = req.get("speaker")
            if spk_name and spk_name in spk:
                sid = spk[spk_name]
            os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
            model.tts_to_file(text, sid, out, speed=speed)
            size = os.path.getsize(out) if os.path.isfile(out) else 0
            if size <= 0:
                _emit({"id": rid, "ok": False, "error": "no_audio_written"})
            else:
                _emit({"id": rid, "ok": True, "out": out, "bytes": size})
        except Exception as e:  # noqa: BLE001 — keep serving; never fake audio
            _emit({"id": rid, "ok": False, "error": f"{type(e).__name__}: {e}"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
