"""Set up the ISOLATED wake-word engine (sherpa-onnx KWS) — wake-word block 1.

Creates `runtime/voice_engines/kws/.venv`, installs sherpa-onnx into it (NOT the
main `.venv` — keeps the heavy onnxruntime/native deps out, per CANONICAL_MODULES),
and optionally downloads the Chinese keyword-spotting model. The venv + model live
under the git-ignored `runtime/`, so THIS script is the reproducible artifact —
mirrors `setup_whisper_stt.py` exactly.

Usage:
    .venv\\Scripts\\python scripts\\setup_kws_wakeword.py            # install only
    .venv\\Scripts\\python scripts\\setup_kws_wakeword.py --model    # + download KWS model

If a user's antivirus MITM-intercepts TLS, install the OS trust-store support first.
The script does not weaken pip TLS by default. As a last-resort local workaround,
setting XIAOYAN_ALLOW_INSECURE_PIP_TRUSTED_HOST=1 adds pip --trusted-host flags.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402  (after sys.path so a packaged copy resolves)

# Install where the RUNTIME looks for it. `kws_bridge` resolves the engine from
# paths.DATA_ROOT; hardcoding ROOT/"runtime" only coincides with that in a dev tree.
# On an installed copy DATA_ROOT is under AppData, so the engine landed in one place
# and was looked for in another — wake-word could never become available.
ENGINE = paths.DATA_ROOT / "voice_engines" / "kws"
VENV = ENGINE / ".venv"
PY = VENV / "Scripts" / "python.exe"
MODELS = ENGINE / "models"
_TRUSTED_HOST_FLAGS = ["--trusted-host", "pypi.org", "--trusted-host", "files.pythonhosted.org",
                       "--trusted-host", "pypi.python.org"]


def _pip_security_flags() -> list[str]:
    if os.environ.get("XIAOYAN_ALLOW_INSECURE_PIP_TRUSTED_HOST", "").lower() in {
            "1", "true", "yes", "on"}:
        return list(_TRUSTED_HOST_FLAGS)
    return []

# Which model to fetch is decided by the wake word, and that decision has ONE
# owner (app/voice/wakeword/kws_models.py) shared with the runtime. It used to be
# written out here and again in kws_bridge, which is why a user who named their
# assistant FRIDAY was told the name was unusable: this copy only knew the
# Chinese model, so nothing could fetch the English one that exists upstream.
from app.voice.wakeword import kws_models  # noqa: E402
from app.voice import wake_names  # noqa: E402

MODEL = kws_models.for_wake_word(wake_names.configured_name())
MODEL_NAME = MODEL.name
MODEL_URL = MODEL.url


def _select(wake_word: str) -> None:
    """Point the installer at the model for a specific name.

    Without this the only way to fetch the other model was to change the
    user's configured assistant name first — a settings change as a side
    effect of an install.
    """
    global MODEL, MODEL_NAME, MODEL_URL
    MODEL = kws_models.for_wake_word(wake_word)
    MODEL_NAME = MODEL.name
    MODEL_URL = MODEL.url


def _run(cmd: list[str]) -> None:
    print("  $", " ".join(cmd))
    subprocess.run(cmd, check=True)


def _download_model() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    target = MODELS / MODEL_NAME
    if target.is_dir() and (target / "tokens.txt").is_file():
        print(f"model already present: {target}")
        return
    # Use the OS trust store so the GitHub download survives Avast TLS interception.
    try:
        import truststore  # noqa: PLC0415

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001 — best effort; truststore is in the main venv
        pass
    archive = MODELS / f"{MODEL_NAME}.tar.bz2"
    print(f"downloading KWS model:\n  {MODEL_URL}")
    urllib.request.urlretrieve(MODEL_URL, archive)  # noqa: S310 — pinned GitHub release
    print(f"extracting {archive.name} ...")
    with tarfile.open(archive, "r:bz2") as tf:
        tf.extractall(MODELS)  # noqa: S202 — trusted pinned archive
    archive.unlink(missing_ok=True)
    print("model ready:", target)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="store_true", help="download the KWS model")
    ap.add_argument("--wake-word", default="",
                    help="install the model for this name instead of the configured one")
    args = ap.parse_args()
    if args.wake_word:
        _select(args.wake_word)
        print(f"model for {args.wake_word!r}: {MODEL_NAME}")

    ENGINE.mkdir(parents=True, exist_ok=True)
    if not PY.is_file():
        print(f"creating venv: {VENV}")
        _run([sys.executable, "-m", "venv", str(VENV)])
    print("upgrading pip + installing sherpa-onnx + live-mode deps ...")
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(), "--upgrade", "pip"])
    # sherpa-onnx = the spotter; sounddevice = live mic capture; pypinyin + sentencepiece
    # = text2token tokenises the user's CHOSEN name (the wake word) to the model's pinyin
    # scheme at runtime — so live listening works for any assistant name, not a fixed 小言.
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(),
          "sherpa-onnx", "sounddevice", "pypinyin", "sentencepiece"])

    # verify imports (spotter + live mic + name→token tokeniser)
    _run([str(PY), "-c", "import sherpa_onnx, sounddevice, pypinyin, sentencepiece; "
          "print('sherpa-onnx', sherpa_onnx.__version__, 'OK'); "
          "assert hasattr(sherpa_onnx, 'KeywordSpotter'), 'no KeywordSpotter'; "
          "assert hasattr(sherpa_onnx, 'text2token'), 'no text2token'"])

    if args.model:
        _download_model()
    print("\nDONE. KWS wake-word engine ready at:", ENGINE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
