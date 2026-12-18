"""Wake-word block 1 — REAL sherpa-onnx KWS detection on local fixtures (offline).

Drives the spotter end-to-end (main app → subprocess → isolated kws venv → detection)
against two committed SAPI-generated WAVs: one says 「小言」(must fire) and one does not
(must stay silent). No network once the model is downloaded; the test skips when the
isolated engine isn't installed (so CI without it stays green). This proves the engine
honestly recognises 小言 offline — the one core ability of this first block.

NOT covered here (later blocks, honestly deferred): always-on listening, wiring into the
Agent Core / standby session, and false-trigger threshold calibration.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from app.voice.wakeword import kws_bridge, kws_models

# conftest redirects XIAOYAN_DATA_ROOT to a temp dir, so point the bridge at the REAL
# installed engine (env overrides win over DATA_ROOT). It used to look only under the
# project's runtime/, which is where the installer wrote before it was corrected — so
# once the engine moved to the real data root this test could never run again.
def _real_engine() -> Path:
    candidates = []
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        candidates.append(Path(local) / "XiaoyanAI" / "data")
    candidates.append(Path(__file__).resolve().parents[2] / "runtime")
    # Requiring the Mandarin model, not just a python: the fixture audio is 「小言」,
    # so an engine that has only the English model installed would be selected and
    # then skip the whole module — losing the real-machine coverage this restores.
    for base in candidates:
        engine = base / "voice_engines" / "kws"
        has_python = (engine / ".venv" / "Scripts" / "python.exe").is_file()
        has_model = (engine / "models" / kws_models.MANDARIN.name / "tokens.txt").is_file()
        if has_python and has_model:
            return engine
    return candidates[0] / "voice_engines" / "kws"


_REAL_ENGINE = _real_engine()
os.environ.setdefault("XIAOYAN_KWS_PYTHON",
                      str(_REAL_ENGINE / ".venv" / "Scripts" / "python.exe"))
# The fixture audio is 「小言」, so this test needs the Mandarin model by name — not
# whatever model the machine's current wake word would pick.
os.environ.setdefault("XIAOYAN_KWS_MODEL_DIR",
                      str(_REAL_ENGINE / "models" / kws_models.MANDARIN.name))

pytestmark = pytest.mark.skipif(
    not kws_bridge.engine_available(),
    reason="isolated kws engine not installed (runtime/voice_engines/kws)")

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
POSITIVE = FIXTURES / "kws_xiaoyan.wav"     # 「小言，幫我查一下天氣」
NEGATIVE = FIXTURES / "kws_negative.wav"    # 「今天天氣很好…」(no wake word)


def test_detects_xiaoyan_in_positive_clip():
    assert POSITIVE.is_file(), "missing kws_xiaoyan.wav fixture"
    res = kws_bridge.detect_file(str(POSITIVE))
    assert res["ok"] is True, res
    assert res["detected"] is True, res
    assert "小言" in res["keywords"], res


def test_does_not_trigger_on_negative_clip():
    assert NEGATIVE.is_file(), "missing kws_negative.wav fixture"
    res = kws_bridge.detect_file(str(NEGATIVE))
    assert res["ok"] is True, res
    assert res["detected"] is False, res
    assert res["keywords"] == [], res


# ── live mode: the wake word is the user's CHOSEN name, tokenised at runtime ──
def _self_test_ready(name: str) -> dict:
    """Run the worker's --self-test (builds the spotter from --wake-word, emits a
    'ready' event with the tokenised wake word, then exits WITHOUT opening the mic)."""
    cmd = [str(kws_bridge.kws_python()), str(kws_bridge.worker_script()),
           "--model-dir", str(kws_bridge.model_dir()),
           "--self-test", "--wake-word", name]
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, timeout=120)
    ready = {}
    for ln in (proc.stdout or "").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            ev = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        if ev.get("event") == "ready":
            ready = ev
    assert ready, f"no ready event; stdout={proc.stdout!r} stderr={proc.stderr!r}"
    return ready


def test_self_test_tokenises_a_custom_name_not_hardcoded_xiaoyan():
    """The core risk of this block: the worker must tokenise the user's CHOSEN name to
    the model's pinyin scheme — never fall back to a hard-coded 「小言」."""
    ready = _self_test_ready("小美")
    assert ready["wake_word"] == "小美"
    assert ready["tokens"] == "x iǎo m ěi"     # 小美's real pinyin tokens, not 小言's


def test_self_test_different_names_yield_different_tokens():
    a = _self_test_ready("小言")
    b = _self_test_ready("阿福")
    assert a["tokens"] == "x iǎo y án"
    assert b["tokens"] == "ā f ú"
    assert a["tokens"] != b["tokens"]          # renaming really re-tokenises the wake word
