"""語音收音可靠度:自適應門檻 + 信心門檻(strong 放寬)——解決『時靈時不靈』的兩個根因。"""
from __future__ import annotations

import numpy as np

from app.orb import voice_native as V


def test_adaptive_threshold_tracks_noise():
    # 安靜環境 → 門檻落到下限(聽得到你正常講話)
    assert V._thresh_for_noise(0.001) == 0.005
    # 中等噪音 → 依底噪加上 SNR 邊界
    assert abs(V._thresh_for_noise(0.01) - 0.019) < 1e-6
    # 很吵 → 封頂 0.04(不會高到聽不見對麥克風說話)
    assert V._thresh_for_noise(0.1) == 0.04


def test_threshold_monotonic_and_bounded():
    prev = 0.0
    for nz in (0.0, 0.002, 0.005, 0.01, 0.02, 0.05, 0.2):
        t = V._thresh_for_noise(nz)
        assert 0.005 <= t <= 0.04
        assert t >= prev
        prev = t


def test_weak_laptop_speech_has_sustained_onset_band():
    threshold = V._thresh_for_noise(0.003)
    weak = V._weak_speech_threshold(0.003, threshold)

    assert 0.003 < weak < threshold
    assert V.VOICE_WEAK_ONSET_S >= V.BLOCK_S
    assert V._speech_start_detected(
        rms=weak + 0.0002,
        noise=0.003,
        threshold=threshold,
        weak_onset_s=V.BLOCK_S,
    ) is False
    assert V._speech_start_detected(
        rms=weak + 0.0002,
        noise=0.003,
        threshold=threshold,
        weak_onset_s=V.VOICE_WEAK_ONSET_S,
    ) is True


def test_noise_floor_uses_quiet_quartile_and_rises_slowly():
    quiet_with_fan_pulses = [0.003] * 30 + [0.02] * 70
    assert V._robust_noise_floor(quiet_with_fan_pulses, 0.004) < 0.004

    raised = V._robust_noise_floor([0.012] * 80, 0.003)
    assert raised < 0.0032


def test_low_level_laptop_capture_is_normalized_before_stt():
    audio = np.array([-0.02, 0.0, 0.02], dtype=np.float32)
    normalized = V._normalize_capture_level(audio, peak=0.02)

    assert normalized.dtype == audio.dtype
    assert np.max(np.abs(normalized)) > np.max(np.abs(audio))
    assert np.max(np.abs(normalized)) <= 1.0


def test_normal_capture_is_not_rewritten():
    audio = np.array([-0.08, 0.0, 0.08], dtype=np.float32)
    assert V._normalize_capture_level(audio, peak=0.08) is audio


def test_laptop_mic_profile_ends_speech_sooner():
    assert V._speech_end_ratio(noise=0.014, peak=0.04) == 0.84
    assert V._max_utter_for(noise=0.014, peak=0.04) <= 5.8
    assert V._speech_end_ratio(noise=0.002, peak=0.12) == 0.65
    assert V._max_utter_for(noise=0.002, peak=0.12) == V.MAX_UTTER_S


def test_strong_context_keeps_valid_short_command():
    decision = V.acceptance.decide(
        "查天氣", wake_name="Friday", active_conversation=True,
        wake_matched=False, avg_logprob=-1.2, no_speech_prob=0.5,
    )
    assert decision.status == "accepted"


def test_blank_is_rejected_without_reintroducing_phrase_blacklists():
    blank = V.acceptance.decide(
        "", wake_name="Friday", active_conversation=False,
        wake_matched=False, avg_logprob=-0.1, no_speech_prob=0.1,
    )
    assert blank.status == "rejected"


def test_audio_quality_gate_owns_garbage_confidence_rejection():
    from app.voice import transcript_filter

    gate = transcript_filter.assess_stt_quality(
        "嗯嗯嗯嗯",
        avg_logprob=-2.4,
        no_speech_prob=0.95,
        strong_signal=True,
        wake_name="Friday",
    )
    assert gate["ok"] is False
    decision = V.acceptance.decide(
        "正常可理解內容", wake_name="Friday", active_conversation=True,
        wake_matched=False, avg_logprob=-2.4, no_speech_prob=0.95,
        candidate_gate=gate,
    )
    assert decision.status == "needs_confirmation"


def test_strong_valid_transcript_is_not_rejected_only_for_low_logprob():
    decision = V.acceptance.decide(
        "Friday 幫我查天氣", wake_name="Friday", active_conversation=True,
        wake_matched=True, avg_logprob=-2.6, no_speech_prob=0.2,
    )
    assert decision.status == "accepted"


def test_cold_accepts_clear_speech():
    # 冷場但清楚的話(高信心)→ 收(讓喊名字那句本身進得來給 _woke 判斷)
    decision = V.acceptance.decide(
        "Friday 幫我查天氣", wake_name="Friday", active_conversation=False,
        wake_matched=True, avg_logprob=-0.4, no_speech_prob=0.2,
    )
    assert decision.status == "accepted"


def test_eating_noise_wake_name_hallucination_is_rejected():
    assert V._looks_non_speech_hallucination(
        "曉妍 小炎 曉仁 小炈 曅仁 曹仁曉雲 小炭 曰仁曉子 小炬 曬仁曬雲曬霍曬曬曬",
        avg_lp=-0.72, no_sp=0.72, name="Friday") is True
    assert V._looks_non_speech_hallucination(
        "曉妍 小炎 小研 曉仁 小炈 曈仁小炎",
        avg_lp=-0.88, no_sp=0.80, name="Friday") is True


def test_real_wake_command_is_not_noise_hallucination():
    assert V._looks_non_speech_hallucination(
        "Fly Day 幫我查天氣", avg_lp=-0.5, no_sp=0.05, name="Friday") is False
    assert V._looks_non_speech_hallucination(
        "小言早安", avg_lp=-0.5, no_sp=0.05, name="小言") is False


def test_clear_question_is_not_rejected_by_second_no_speech_gate():
    assert V._looks_non_speech_hallucination(
        "Friday 你有聽到我說話嗎",
        avg_lp=-1.5,
        no_sp=0.97,
        name="Friday",
    ) is False
