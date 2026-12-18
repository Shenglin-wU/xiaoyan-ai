from app.orb.app import _is_voice_diagnostic_bundle_question


def test_voice_diagnostic_bundle_phrase_is_local_intent():
    assert _is_voice_diagnostic_bundle_question("建立語音診斷包")
    assert _is_voice_diagnostic_bundle_question("語音診斷輸出檔案")
    assert not _is_voice_diagnostic_bundle_question("語音診斷")
