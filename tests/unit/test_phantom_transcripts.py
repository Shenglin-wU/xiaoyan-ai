"""「我沒說話 他也會亂打文字」: transcripts nobody said are not commands."""
from __future__ import annotations

import time

from app.orb import voice_native as V

EARLIER = "小言，幫我查一下新竹市中正路的實價登錄"


def test_a_long_sentence_from_a_second_of_audio_is_invented():
    assert V._phantom_reason(EARLIER, 1.2, "dedicated:gemini_cloud_stt") == "too_many_words_for_the_audio"
    assert V._phantom_reason(EARLIER, 2.6, "dedicated:gemini_cloud_stt", peak=0.2) == ""
    assert V._phantom_reason("Friday 早安", 0.8, "cloud:interactions") == ""


def test_a_quiet_word_for_word_replay_is_dropped():
    now = time.time()
    recent = [(now - 120, EARLIER)]
    assert V._phantom_reason(EARLIER, 3.0, "dedicated:gemini_cloud_stt", recent=recent,
                             peak=0.012, now=now) == "replay_of_an_earlier_request"


def test_a_real_repeat_is_kept():
    now = time.time()
    recent = [(now - 120, EARLIER)]
    # loud and heard the same by Whisper: the user really asked again
    assert V._phantom_reason(EARLIER, 3.0, "dedicated:gemini_cloud_stt", recent=recent,
                             local_text=EARLIER, peak=0.2, now=now) == ""
    # long ago: not a replay
    assert V._phantom_reason(EARLIER, 3.0, "dedicated:gemini_cloud_stt",
                             recent=[(now - 3600, EARLIER)], peak=0.012, now=now) == ""


def test_whisper_disagreeing_marks_a_cloud_replay():
    now = time.time()
    assert V._phantom_reason(EARLIER, 3.0, "dedicated:gemini_cloud_stt",
                             recent=[(now - 60, EARLIER)], local_text="嗯嗯",
                             peak=0.2, now=now) == "replay_of_an_earlier_request"


def test_short_fragments_while_xiaoyan_speaks_are_her_own_voice():
    assert V._phantom_reason("查的", 0.8, "local", speaking=True, wake_name="小言") == \
        "fragment_while_xiaoyan_speaks"
    assert V._phantom_reason("停", 0.4, "local", speaking=True, wake_name="小言") == \
        "fragment_while_xiaoyan_speaks"
    assert V._phantom_reason("小言停", 0.8, "local", speaking=True, wake_name="小言") == ""
    assert V._phantom_reason("查的", 0.8, "local", speaking=False, wake_name="小言") == ""


def test_a_name_from_a_quiet_burst_is_a_guess():
    assert V._phantom_reason("小言", 1.2, "dedicated:gemini_cloud_stt", peak=0.012,
                             wake_name="小言") == "name_guessed_from_noise"
    assert V._phantom_reason("小言", 1.2, "dedicated:gemini_cloud_stt", peak=0.06,
                             wake_name="小言") == ""
    # Whisper hearing something like the name is no proof: it hallucinates on noise.
    assert V._phantom_reason("小言", 1.2, "dedicated:gemini_cloud_stt", peak=0.012,
                             local_text="小顏", wake_name="小言") == "name_guessed_from_noise"
    # a sound-alike of the name from a quiet burst is the same guess
    assert V._phantom_reason("小燕", 1.2, "dedicated:gemini_cloud_stt", peak=0.019,
                             wake_name="小言", wake_aliases=("小言", "小燕", "小顏")) ==         "name_guessed_from_noise"
    # a real sentence that starts with the name, said at normal volume, is kept
    assert V._phantom_reason("小言幫我查天氣", 2.0, "dedicated:gemini_cloud_stt", peak=0.07,
                             wake_name="小言") == ""


def test_cloud_text_from_near_silence_is_dropped_but_whisper_is_left_alone():
    assert V._phantom_reason("幫我查天氣", 2.0, "dedicated:gemini_cloud_stt", peak=0.004) ==         "cloud_text_from_near_silence"
    assert V._phantom_reason("幫我查天氣", 2.0, "local", peak=0.004) == ""


def test_the_rate_uses_the_audio_length_not_the_loud_frames():
    audio = [0.0] * int(V.SR * 2.4)
    assert V._audio_seconds(audio) == 2.4
    assert V._phantom_reason("關閉你自己的聆聽功能好嗎", V._audio_seconds(audio),
                             "dedicated:gemini_cloud_stt", peak=0.08) == ""


def test_the_owners_own_quiet_name_and_command_is_not_a_guess():
    """Installed log, 2026-11-11 18:03: after 「快點待機」 was heard 「快點開機」 the owner cut the
    reply off and said the name and 待機 again, quietly (peak 0.019). The voiceprint knew the
    voice; the sentence was dropped as a name guessed from noise, and had to be said twice more."""
    said = "FRIDAY，待機"
    kw = dict(peak=0.0192, wake_name="FRIDAY", wake_aliases=("FRIDAY", "friday"))
    # the voiceprint vouches for it: whatever follows the name, it is the owner speaking
    assert V._phantom_reason(said, 1.32, "dedicated:gemini_cloud_stt", owner_voice=True, **kw) == ""
    assert V._phantom_reason("FRIDAY", 1.0, "dedicated:gemini_cloud_stt", owner_voice=True, **kw) == ""
    # no voiceprint to ask: the name and a word that rests it is a command, not a guess
    assert V._phantom_reason(said, 1.32, "dedicated:gemini_cloud_stt", **kw) == ""
    assert V._phantom_reason("小言休息", 1.2, "dedicated:gemini_cloud_stt", peak=0.02, wake_name="小言") == ""
    # the bare name from a quiet burst, and the name with anything else, are still guesses
    assert V._phantom_reason("FRIDAY", 1.0, "dedicated:gemini_cloud_stt", **kw) == "name_guessed_from_noise"
    assert V._phantom_reason("小言停", 1.0, "dedicated:gemini_cloud_stt", peak=0.012,
                             wake_name="小言") == "name_guessed_from_noise"
    assert V._phantom_reason("小言啊", 1.0, "dedicated:gemini_cloud_stt", peak=0.012,
                             wake_name="小言") == "name_guessed_from_noise"
