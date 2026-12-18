"""Set up the ISOLATED local-STT engine (faster-whisper) — voice step 1.

Creates `runtime/voice_engines/whisper/.venv`, installs faster-whisper + truststore
into it (NOT the main `.venv` — keeps heavy ML deps out per CANONICAL_MODULES), and
optionally pre-downloads a model. The venv + model cache live under the git-ignored
`runtime/`, so THIS script is the reproducible artifact.

Usage:
    .venv\\Scripts\\python scripts\\setup_whisper_stt.py            # install only
    .venv\\Scripts\\python scripts\\setup_whisper_stt.py --model small   # + predownload

If a user's antivirus MITM-intercepts TLS, install the OS trust-store support first.
The script does not weaken pip TLS by default. As a last-resort local workaround,
setting XIAOYAN_ALLOW_INSECURE_PIP_TRUSTED_HOST=1 adds pip --trusted-host flags.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402  (after sys.path for a packaged copy)
# Install where the RUNTIME looks for it (the bridge resolves paths.DATA_ROOT).
# Hardcoding ROOT/"runtime" coincides with that only in a dev tree; on an installed
# copy DATA_ROOT is under AppData, so the engine landed somewhere the app never reads.
ENGINE = paths.DATA_ROOT / "voice_engines" / "whisper"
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


def _run(cmd: list[str]) -> None:
    print("  $", " ".join(cmd))
    subprocess.run(cmd, check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="", help="predownload a model (e.g. small/base)")
    args = ap.parse_args()

    ENGINE.mkdir(parents=True, exist_ok=True)
    if not PY.is_file():
        print(f"creating venv: {VENV}")
        _run([sys.executable, "-m", "venv", str(VENV)])
    print("upgrading pip + installing faster-whisper + truststore ...")
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(), "--upgrade", "pip"])
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(),
          "faster-whisper", "truststore", "psutil"])

    # verify import
    _run([str(PY), "-c", "import faster_whisper, ctranslate2; "
          "print('faster-whisper', faster_whisper.__version__, 'OK')"])

    if args.model:
        print(f"pre-downloading model '{args.model}' into {MODELS} ...")
        code = (
            "import os; os.environ['HF_HOME']=r'%s';"
            "import truststore; truststore.inject_into_ssl();"
            "from faster_whisper import WhisperModel;"
            "WhisperModel(r'%s', device='cpu', compute_type='int8');"
            "print('model ready')" % (str(MODELS), args.model)
        )
        _run([str(PY), "-c", code])
    print("\nDONE. Local STT engine ready at:", ENGINE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
