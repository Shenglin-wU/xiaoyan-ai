"""Set up the ISOLATED neural-TTS engine (MeloTTS) — voice stage 2 (speak).

Creates `runtime/voice_engines/melotts/.venv`, installs MeloTTS (+ a CPU torch) into
it (NOT the main `.venv` — keeps heavy torch/transformers out, per CANONICAL_MODULES),
and optionally pre-downloads the Chinese model. The venv + model live under the
git-ignored `runtime/`, so THIS script is the reproducible artifact — mirrors
setup_whisper_stt.py / setup_kws_wakeword.py.

Usage:
    .venv\\Scripts\\python scripts\\setup_melotts.py            # install only
    .venv\\Scripts\\python scripts\\setup_melotts.py --model    # + download ZH model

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

from app import paths  # noqa: E402  (after sys.path for a packaged copy)
# Install where the RUNTIME looks for it (the bridge resolves paths.DATA_ROOT).
# Hardcoding ROOT/"runtime" coincides with that only in a dev tree; on an installed
# copy DATA_ROOT is under AppData, so the engine landed somewhere the app never reads.
ENGINE = paths.DATA_ROOT / "voice_engines" / "melotts"
VENV = ENGINE / ".venv"
PY = VENV / "Scripts" / "python.exe"
MODELS = ENGINE / "models"
SRC = ENGINE / "src"
_TRUSTED_HOST_FLAGS = ["--trusted-host", "pypi.org", "--trusted-host", "files.pythonhosted.org",
                       "--trusted-host", "pypi.python.org", "--trusted-host",
                       "download.pytorch.org"]


def _pip_security_flags() -> list[str]:
    if os.environ.get("XIAOYAN_ALLOW_INSECURE_PIP_TRUSTED_HOST", "").lower() in {
            "1", "true", "yes", "on"}:
        return list(_TRUSTED_HOST_FLAGS)
    return []

# MeloTTS is only properly installable from source — the PyPI `melotts` 0.1.1 sdist
# is broken (its setup.py reads a requirements.txt that isn't shipped). We fetch the
# GitHub source tarball over the OS trust store (Avast TLS) and pip-install that dir.
MELO_SRC_URL = "https://github.com/myshell-ai/MeloTTS/archive/refs/heads/main.tar.gz"


def _run(cmd: list[str]) -> None:
    print("  $", " ".join(cmd))
    subprocess.run(cmd, check=True)


def _fetch_source() -> Path:
    """Download + extract the MeloTTS source tree; return the extracted package dir."""
    pkg = SRC / "MeloTTS-main"
    if (pkg / "setup.py").is_file():
        print(f"source already present: {pkg}")
        return pkg
    SRC.mkdir(parents=True, exist_ok=True)
    try:
        import truststore  # noqa: PLC0415 — present in the MAIN venv that runs this

        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001
        pass
    archive = SRC / "melotts-main.tar.gz"
    print(f"downloading MeloTTS source:\n  {MELO_SRC_URL}")
    urllib.request.urlretrieve(MELO_SRC_URL, archive)  # noqa: S310 — pinned GitHub URL
    print(f"extracting {archive.name} ...")
    with tarfile.open(archive, "r:gz") as tf:
        tf.extractall(SRC)  # noqa: S202 — trusted source archive
    archive.unlink(missing_ok=True)
    if not (pkg / "setup.py").is_file():
        raise FileNotFoundError(f"MeloTTS setup.py not found under {pkg}")
    return pkg


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", action="store_true", help="pre-download the ZH model")
    args = ap.parse_args()

    ENGINE.mkdir(parents=True, exist_ok=True)
    if not PY.is_file():
        print(f"creating venv: {VENV}")
        _run([sys.executable, "-m", "venv", str(VENV)])
    print("upgrading pip ...")
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(), "--upgrade", "pip"])
    # CPU torch first so MeloTTS doesn't pull a CUDA build (this box has no GPU need).
    print("installing CPU torch ...")
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(), "torch", "torchaudio"])
    print("installing melotts (from source) + truststore ...")
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(), "truststore"])
    pkg = _fetch_source()
    _run([str(PY), "-m", "pip", "install", *_pip_security_flags(), str(pkg)])
    # MeloTTS pulls full `unidic` (MeCab dict, ~1 GB, downloaded separately) AND the
    # bundled `unidic-lite`. We only need MeCab to init (Japanese G2P; Chinese uses
    # pypinyin/jieba), so drop full unidic → MeCab falls back to the OFFLINE
    # unidic-lite. Keeps the engine fully offline-installable, no 1 GB dict download.
    print("dropping heavy unidic (keep offline unidic-lite) ...")
    subprocess.run([str(PY), "-m", "pip", "uninstall", "-y", "unidic"], check=False)

    # verify import (the real package exposes melo.api.TTS). truststore lets the
    # first-run BERT-tokenizer downloads survive the box's Avast TLS interception.
    _run([str(PY), "-c",
          "import os; os.environ.setdefault('HF_HOME', r'%s');"
          "os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING','1');"
          "import truststore; truststore.inject_into_ssl();"
          "import melo, melo.api;"
          "print('melotts import OK');"
          "assert hasattr(melo.api, 'TTS'), 'no melo.api.TTS'" % str(MODELS)])

    if args.model:
        MODELS.mkdir(parents=True, exist_ok=True)
        print(f"pre-downloading the ZH model into {MODELS} ...")
        code = (
            "import os; os.environ['HF_HOME']=r'%s';"
            "os.environ['HF_HUB_DISABLE_SYMLINKS_WARNING']='1';"
            "import truststore; truststore.inject_into_ssl();"
            "from melo.api import TTS;"
            "TTS(language='ZH', device='cpu');"
            "print('ZH model ready')" % str(MODELS)
        )
        _run([str(PY), "-c", code])
    print("\nDONE. MeloTTS engine ready at:", ENGINE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
