"""Voiceprint: is this the owner's voice?

「他會辨識環境音…只有使用者對他說話她才會辨識」 - calling the name filters most
room sound, but a TV or another person saying the name still got through. With a
voiceprint enrolled, an utterance whose voice is not the owner's is ignored.

* Engine: sherpa-onnx (Apache-2.0) speaker-embedding extractor, CPU only.
* Model: 3D-Speaker CAM++ zh-CN 16 kHz (~28 MB), downloaded on first use from the
  sherpa-onnx GitHub release into the data folder.
* What is kept: one averaged embedding (192 numbers) in the data folder - never
  audio, never uploaded. Delete it any time.
* Not a lock: a recording of the owner, or a very similar voice, can pass. It
  filters background voices; it is not authentication.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

MODEL_NAME = "campplus_zh_16k.onnx"
MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
             "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx")
MODEL_MIN_BYTES = 5_000_000
MODEL_SHA256 = "f682b514c05d947ee3fa91cd6ec6c5c7543479a128373fa29b1faedccd21fd11"
SAMPLE_RATE = 16000
ENROLL_CLIPS = 3
MIN_CLIP_S = 1.2
# Cosine similarity of the owner to their own enrolment is 0.6-0.9 close to the
# microphone. Across the room it fell to 0.15-0.40 on the owner's machine (peak
# 0.02-0.09 against 0.07-0.43 when enrolled) and one threshold rejected every
# sentence, while room sound scored -0.13-0.06. What the orb does with a score
# (app/orb/voice_native.py):
#   >= DEFAULT_THRESHOLD   the owner: no name needed
#   <  STRANGER_BELOW      not the owner: dropped before transcription
#   in between ("unsure"):
#     - the name was said and score >= NAME_SAID_ACCEPT_FROM: accepted as a command,
#       and a real command (not a scrap) is learned as another sample
#     - the name was said and score <  NAME_SAID_ACCEPT_FROM: dropped
#     - no name, score >= LEARN_FROM, inside the owner's own turn (a held first half,
#       or seconds after a sentence the voiceprint vouched for): accepted
#     - otherwise: dropped (the name is needed)
DEFAULT_THRESHOLD = 0.45
# 0.12 let 「FRIDAY 桃園市大溪區」 through at 0.13-0.16 - noise the recogniser had
# dressed up as a command. The owner, once the voiceprint has learned the room,
# scores 0.3 and more even from across it.
STRANGER_BELOW = 0.20
# Without the name, an unsure voice continues the owner's turn only from this score.
LEARN_FROM = 0.35
# With the name said, an unsure voice is accepted from this score. Measured on the
# owner's machine: the voices in the room that were NOT the owner (the television,
# a colleague) scored 0.20-0.24, and the owner across the room 0.15-0.40 (above). At
# 0.35 the owner's far sentences were dropped even with the name, and since learning
# had the same bar the profile could never learn the far voice. 0.28 sits above the
# highest non-owner voice measured, with the name still required.
NAME_SAID_ACCEPT_FROM = 0.28
MAX_LEARNED = 10
# The enrolment is half the profile, never a minority of it. With 25 samples against a
# weight of 3 the recorded voice was 3/28 of the mix: measured on the owner's machine,
# the profile had drifted to cosine 0.356 from the voice they recorded, so quiet noise
# scored 0.52 ("the owner") and 桃園市 / 健保費 arrived as commands during a volume change.
ENROLL_WEIGHT = MAX_LEARNED
# A profile that no longer resembles the recorded voice is not the owner's any more.
MIN_RESEMBLANCE = 0.70
# Every two enrolment clips must resemble each other at least this much. The
# enrolment used to accept any three clips of 1.2 s - a television, or someone else
# reading one of the lines, became part of "the owner". Measured: other voices in
# the room score 0.20-0.24 against the owner, the owner 0.45-0.60 even across the
# room (and 0.6-0.9 close to the microphone, where enrolment happens). 0.35 - the
# score from which an unsure voice is taken to resemble the owner - sits between.
ENROLL_MIN_AGREEMENT = 0.35

_LOCK = threading.Lock()
_EXTRACTOR = None


def _data_dir() -> Path:
    from app import paths

    folder = Path(paths.DATA_ROOT) / "voiceprint"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _model_dirs() -> list[Path]:
    from app import paths

    return [Path(paths.DATA_ROOT) / "voice_models",
            Path(paths.PROJECT_ROOT) / "runtime" / "voice_models"]


def model_path() -> Path | None:
    for folder in _model_dirs():
        candidate = folder / MODEL_NAME
        if candidate.is_file() and candidate.stat().st_size >= MODEL_MIN_BYTES:
            return candidate
    return None


def engine_available() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def download_model(progress=None) -> Path:
    """Fetch the model once (to the data folder). Raises on failure."""
    existing = model_path()
    if existing is not None:
        return existing
    from app.providers import http_client_factory

    target = _model_dirs()[0]
    target.mkdir(parents=True, exist_ok=True)
    part = target / (MODEL_NAME + ".part")
    with http_client_factory.make_httpx_client(timeout=120, follow_redirects=True) as client:
        with client.stream("GET", MODEL_URL) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length") or 0)
            got = 0
            with part.open("wb") as fh:
                for chunk in response.iter_bytes(1 << 16):
                    fh.write(chunk)
                    got += len(chunk)
                    if progress and total:
                        progress(got / total)
    import hashlib

    digest = hashlib.sha256(part.read_bytes()).hexdigest()
    if part.stat().st_size < MODEL_MIN_BYTES or digest != MODEL_SHA256:
        part.unlink(missing_ok=True)
        raise RuntimeError("voiceprint_model_not_verified")
    final = target / MODEL_NAME
    part.replace(final)
    return final


def _extractor():
    global _EXTRACTOR
    with _LOCK:
        if _EXTRACTOR is None:
            import sherpa_onnx

            path = model_path()
            if path is None:
                raise RuntimeError("voiceprint_model_missing")
            config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(path), num_threads=1, provider="cpu")
            _EXTRACTOR = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        return _EXTRACTOR


def embed(audio, sample_rate: int = SAMPLE_RATE):
    """One embedding for a mono clip (float samples -1..1)."""
    import numpy as np

    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    extractor = _extractor()
    stream = extractor.create_stream()
    stream.accept_waveform(sample_rate=sample_rate, waveform=samples)
    stream.input_finished()
    if not extractor.is_ready(stream):
        raise ValueError("clip_too_short")
    vec = np.asarray(extractor.compute(stream), dtype=np.float32)
    norm = float(np.linalg.norm(vec)) or 1.0
    return vec / norm


def cosine(a, b) -> float:
    import numpy as np

    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
    return float(np.dot(a, b) / denom)


# ── the owner's profile ──────────────────────────────────────────────────────

def _profile_file() -> Path:
    return _data_dir() / "owner.json"


def _write_profile(profile: dict) -> None:
    """Replace the profile in one step: the capture thread and the STT worker read it
    while enrolment or learning writes it, and a half-written file read as no profile
    (every sentence then needed the name) or as broken JSON."""
    target = _profile_file()
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(profile), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def load_profile() -> dict | None:
    try:
        data = json.loads(_profile_file().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict) or not data.get("embedding"):
        return None
    return data


def enrolled() -> bool:
    return load_profile() is not None


def enroll(clips, sample_rate: int = SAMPLE_RATE) -> dict:
    """Average the clips' embeddings into the owner's profile."""
    import numpy as np

    vectors = []
    for clip in clips:
        if len(clip) / float(sample_rate) < MIN_CLIP_S:
            continue
        vectors.append(embed(clip, sample_rate))
    if len(vectors) < 2:
        raise ValueError("not_enough_speech")
    # The clips must be one voice. Checked pairwise: against the mean, a stranger's
    # clip is pulled up by the owner's own clips it was averaged with.
    pairwise = min(cosine(a, b) for i, a in enumerate(vectors) for b in vectors[i + 1:])
    if pairwise < ENROLL_MIN_AGREEMENT:
        raise ValueError("clips_disagree")
    mean = np.mean(np.stack(vectors), axis=0)
    mean = mean / (float(np.linalg.norm(mean)) or 1.0)
    agreement = min(cosine(v, mean) for v in vectors)
    profile = {"embedding": [round(float(x), 6) for x in mean], "clips": len(vectors),
               "self_agreement": round(agreement, 3), "threshold": DEFAULT_THRESHOLD,
               "enabled": True, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    _write_profile(profile)
    return profile


def reset_learned() -> bool:
    """Back to the voice that was actually recorded, keeping the enrolment."""
    profile = load_profile()
    if profile is None:
        return False
    base = profile.get("enrolled") or profile.get("embedding")
    profile["embedding"] = list(base)
    profile.pop("learned", None)
    profile.pop("strangers", None)        # starting over forgets what it was told to refuse too
    profile["enrolled"] = list(base)
    _write_profile(profile)
    return True


def resemblance() -> float:
    """How close the profile in use still is to the recorded voiceprint (1.0 = same)."""
    profile = load_profile() or {}
    base, now = profile.get("enrolled"), profile.get("embedding")
    return round(cosine(base, now), 3) if base and now else 1.0


def forget() -> bool:
    try:
        _profile_file().unlink()
        return True
    except FileNotFoundError:
        return False


def active() -> bool:
    profile = load_profile()
    return bool(profile and profile.get("enabled", True)) and engine_available() \
        and model_path() is not None


# Voices that are clearly not the owner's - the television, a video, someone across
# the room - kept as numbers only (never audio), so a voice that resembles one of them
# more than the owner is not taken for the owner. One averaged profile could not tell
# a video at 0.29-0.41 from the owner speaking from across the room (2026-11-05: a
# video's 「幫我設定鬧鐘」 was dispatched; owner: 「聲紋這部分我希望更準確」).
MAX_STRANGERS = 40
# A sample this like the owner is never kept as a stranger, so the owner's own far
# voice cannot teach the profile to refuse the owner.
STRANGER_KEEP_BELOW = 0.22
# Unsure, and this much closer to a known stranger than to the owner: not the owner.
STRANGER_MARGIN = 0.05
MIN_STRANGERS = 5


def note_stranger(vec) -> bool:
    """Keep one voice that was clearly not the owner's. False when it was not kept."""
    import numpy as np

    profile = load_profile()
    if profile is None or vec is None:
        return False
    v = np.asarray(vec, dtype=np.float32)
    base = profile.get("enrolled") or profile.get("embedding")
    if base is None or cosine(v, base) >= STRANGER_KEEP_BELOW:
        return False
    strangers = [np.asarray(x, dtype=np.float32) for x in (profile.get("strangers") or [])]
    if any(cosine(v, x) > 0.97 for x in strangers):
        return False                          # the same voice again adds nothing
    strangers.append(v)
    profile["strangers"] = [[round(float(x), 5) for x in y] for y in strangers[-MAX_STRANGERS:]]
    _write_profile(profile)
    return True


def closest_stranger(vec, profile: dict | None = None) -> float | None:
    profile = profile if profile is not None else load_profile()
    strangers = (profile or {}).get("strangers") or []
    if len(strangers) < MIN_STRANGERS or vec is None:
        return None
    return max(cosine(vec, x) for x in strangers)


def check(audio, sample_rate: int = SAMPLE_RATE) -> dict:
    """{owner: bool|None, score}. owner=None when it cannot tell (short clip, no
    profile, engine missing) - the caller must then not drop the utterance."""
    profile = load_profile()
    if not profile or not profile.get("enabled", True):
        return {"owner": None, "score": None, "reason": "not_enrolled"}
    try:
        vec = embed(audio, sample_rate)
    except Exception as exc:  # noqa: BLE001
        return {"owner": None, "score": None, "reason": type(exc).__name__}
    score = cosine(vec, profile["embedding"])
    threshold = float(profile.get("threshold") or DEFAULT_THRESHOLD)
    floor = min(float(profile.get("stranger_below") or STRANGER_BELOW), threshold)
    owner = True if score >= threshold else (False if score < floor else None)
    out = {"owner": owner, "score": round(score, 3), "threshold": threshold, "vector": vec}
    if owner is None:
        near = closest_stranger(vec, profile)
        if near is not None and near >= score + STRANGER_MARGIN:
            out.update(owner=False, reason="closer_to_a_known_stranger", stranger=round(near, 3))
            return out
        out["reason"] = "unsure"
    return out


def learn(vec) -> bool:
    """Add one more sample of the owner (an unsure sentence that called the name)."""
    import numpy as np

    profile = load_profile()
    if profile is None:
        return False
    base = np.asarray(profile.get("enrolled") or profile["embedding"], dtype=np.float32)
    learned = [np.asarray(v, dtype=np.float32) for v in (profile.get("learned") or [])]
    learned.append(np.asarray(vec, dtype=np.float32))
    learned = learned[-MAX_LEARNED:]
    mean = (base * ENROLL_WEIGHT + np.sum(np.stack(learned), axis=0)) / (ENROLL_WEIGHT + len(learned))
    mean = mean / (float(np.linalg.norm(mean)) or 1.0)
    if cosine(mean, base) < MIN_RESEMBLANCE:
        return False              # this sample would pull the profile off the owner
    profile["enrolled"] = [round(float(x), 6) for x in base]
    profile["learned"] = [[round(float(x), 6) for x in v] for v in learned]
    profile["embedding"] = [round(float(x), 6) for x in mean]
    _write_profile(profile)
    return True


def env_disabled() -> bool:
    return os.environ.get("XIAOYAN_VOICEPRINT", "").strip().lower() in {"0", "off", "false"}
