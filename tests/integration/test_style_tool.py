"""learn_posting_style integration test — drives the tool through the registry/
executor and records the manifest so the tool is exposed to the LLM (Module C1)."""

from app.agent import executor, style_profile
from app.tools import manifest

_POSTS = [
    "今天又成交一間三房！😆 屋主超佛心，買方也很有緣分～ #房市 #成交 #台中",
    "週末帶看新案，景觀真的無敵！🏙️ 想看的朋友私訊我喔 #賞屋 #預售屋",
    "分享一個小撇步：看房一定要看採光跟通風 ✨ 這比裝潢重要太多了 #買房筆記",
    "恭喜屋主順利交屋！🎉 謝謝一路的信任～下一組客人我也會全力以赴 #感謝 #房仲日常",
    "最近房市買氣回溫，自住客可以開始看了 😊 有問題都可以問我 #房市分析",
]


def test_learn_posting_style_and_manifest():
    style_profile.clear_profile()
    r = executor.run_tool("learn_posting_style", {"posts": _POSTS}, confirmed=False)
    assert r.success and r.executed and r.verified
    assert "style_profile_saved" in r.verification_evidence
    prof = r.data["profile"]
    assert prof["sample_count"] == 5
    assert prof["emoji_per_post"] > 0          # these posts use emoji
    assert prof["uses_hashtags"] is True       # and hashtags

    # the profile is persisted and reloadable
    saved = style_profile.load_profile()
    assert saved and saved["sample_count"] == 5

    manifest.record([{"tool_name": "learn_posting_style",
                      "test_name": "test_learn_posting_style_and_manifest",
                      "passed": True}])
    style_profile.clear_profile()


def test_learn_posting_style_needs_enough_posts():
    r = executor.run_tool("learn_posting_style", {"posts": ["只有一篇"]}, confirmed=False)
    assert not r.success and r.error_type == "not_enough_posts"
