import numpy as np

from app.voice.audio_frontend import prepare_for_stt


def test_quiet_laptop_capture_gets_bounded_gain():
    audio = np.array([-0.02, 0.0, 0.02], dtype=np.float32)
    result = prepare_for_stt(audio, peak=0.02)

    assert result.changed is True
    assert 1.0 < result.gain <= 4.0
    assert result.output_peak <= 1.0
    assert result.audio.dtype == audio.dtype


def test_dc_offset_is_removed_before_transcription():
    audio = np.array([0.01, 0.03, 0.01, -0.01], dtype=np.float32)
    result = prepare_for_stt(audio, peak=0.03)

    assert result.changed is True
    assert abs(float(result.audio.mean())) < 1e-6


def test_normal_capture_keeps_identity_when_no_preprocessing_needed():
    audio = np.array([-0.08, 0.0, 0.08], dtype=np.float32)
    result = prepare_for_stt(audio, peak=0.08)

    assert result.audio is audio
    assert result.changed is False


def test_non_array_input_is_returned_honestly():
    audio = b"not-a-float-array"
    result = prepare_for_stt(audio, peak=0.02)

    assert result.audio is audio
    assert result.changed is False
