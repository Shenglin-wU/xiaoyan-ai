"""「他會有表情符號 這很好 但是語音不用唸出來」."""
from app.orb import voice_out


def test_emoji_are_dropped_from_speech_only():
    said = voice_out._prepare_speech_text("有任何需要再隨時吩咐！😎 我在的，BOSS 🙂👍🏻 ✅")
    assert said == "有任何需要再隨時吩咐！ 我在的，BOSS"
    assert voice_out._prepare_speech_text("溫度 26.9 度，楊梅區") == "溫度 26.9 度，楊梅區"
