"""One job, one implementation (survey of duplicated code, 2026-11-11).

Each pair below did the same job twice and DISAGREED on a realistic input; the second
copy now asks the first."""
from __future__ import annotations

import pytest

from app.agent import confirmation_resolver, repetition, router
from app.agent.skills import flow_command
from app.browser import login_state, site_profiles, tab_matcher, tab_strip_reader, web_task_entry


def test_every_com_tw_site_is_its_own_site_wherever_it_is_asked():
    """tab_matcher kept the last two labels: www.books.com.tw and 591.com.tw were both
    「com.tw」 and a books tab scored as a tab of 591."""
    for url, name in [("https://www.591.com.tw/", "591.com.tw"), ("www.books.com.tw", "books.com.tw"),
                      ("m.youtube.com", "youtube.com"), ("bbc.co.uk", "bbc.co.uk")]:
        assert site_profiles.registrable(url) == name
        assert web_task_entry._registrable(url) == name
        assert tab_matcher._registrable(tab_matcher.domain_of(url) or url) == name
    assert tab_matcher._registrable("www.books.com.tw") != tab_matcher._registrable("www.591.com.tw")


def test_a_host_is_only_the_host():
    assert site_profiles.host_of("https://example.com#top") == "example.com"
    assert site_profiles.host_of("https://user:pw@example.com/x") == "example.com"
    assert site_profiles.host_of("https://www.Facebook.com/me?x=1") == "www.facebook.com"


def test_being_on_a_platform_is_about_the_host_not_the_whole_address():
    assert not login_state._on_platform("https://www.google.com/search?q=facebook.com", "facebook")
    assert not login_state._on_platform("https://notfacebook.com/", "facebook")
    assert login_state._on_platform("https://m.facebook.com/me", "facebook")
    assert login_state._on_platform("https://www.threads.com/@someone", "threads")
    assert login_state._on_platform("https://anything.example/", "")          # none asked for


@pytest.mark.parametrize("text,platform", [
    ("乾脆寫一篇貼文介紹新門市", ""), ("幫我寫一篇關於 config 的貼文", ""), ("幫我寫一篇 online 課程的貼文", ""),
    ("在粉專發一篇", "facebook"), ("幫我在脆發一篇", "threads"), ("發到 FB", "facebook"), ("幫我發 IG", "instagram"),
    ("貼到 x.com", "twitter"),
])
def test_the_platform_a_sentence_names_is_read_one_way(text, platform):
    assert router._detect_social_platform_safe(text) == platform


def test_what_was_said_in_simplified_keeps_its_words(monkeypatch):
    """The orb converted with a phrase table that rewrites vocabulary."""
    from app.orb import voice_native as V

    assert V._to_traditional("实价登录") == "實價登錄"
    assert V._to_traditional("视频通过审核了吗") == "視頻通過審核了嗎"
    assert V._to_traditional("我的台币存款") == "我的台幣存款"
    assert V._to_traditional("實價登錄，打開 YouTube") == "實價登錄，打開 YouTube"


def test_the_playing_mark_is_read_the_same_way_by_the_media_keys(monkeypatch):
    from app.agent import media_control
    from app.browser import runtime_router

    titles = ["如何在 Windows 播放音訊檔案 - YouTube"]
    monkeypatch.setattr(runtime_router, "execute",
                        lambda action, payload, timeout=10: {"tabs": [{"title": titles[0]}]})
    assert media_control.tab_says_playing() is False
    titles[0] = "周杰倫 稻香 - YouTube - 音訊播放中"
    assert media_control.tab_says_playing() is True
    assert tab_strip_reader.tab_notes(titles[0]).strip(" -") == "音訊播放中"


@pytest.mark.parametrize("text,kind", [
    ("好", "yes"), ("好喔", "yes"), ("可以", "yes"), ("OK", "yes"),
    ("取消", "no"), ("不要", "no"), ("算了", "no"), ("好，取消", "no"),
    ("這樣可以嗎", ""), ("幫我查天氣", ""), ("等一下", ""),
])
def test_a_short_answer_to_xiaoyans_own_question_is_read_one_way(text, kind):
    assert repetition.answer_to_offer(text) == kind
    assert flow_command._answer_to_draft(text) == kind
    assert confirmation_resolver.short_answer(text) == kind


def test_each_question_keeps_its_own_extra_words():
    # 「嗯」 keeps an offer or a draft; it is not a yes to an action that waits to be confirmed
    assert repetition.answer_to_offer("嗯") == "yes" and flow_command._answer_to_draft("嗯") == "yes"
    assert confirmation_resolver.short_answer("嗯") == ""
    assert flow_command._answer_to_draft("重來") == "no"          # a draft can be started over
    assert repetition.answer_to_offer("重來") == ""


# ---------------------------------------------------------------------------------
# Second round (2026-11-12): the copies the first round listed as 「left」.
# ---------------------------------------------------------------------------------
def test_the_called_name_comes_off_one_way():
    from app.orb import app as orb_app
    from app.orb import voice_native as V
    from app.voice import wake_names

    names = ["小言"]
    assert wake_names.strip_called_name("小言，幫我查一下小燕子這部劇的演員", names) == "幫我查一下小燕子這部劇的演員"
    assert wake_names.strip_called_name("嘿 小言 幫我查天氣", names) == "幫我查天氣"
    assert wake_names.strip_called_name("幫我查天氣，小言", names) == "幫我查天氣"
    assert wake_names.strip_called_name("幫我查曉言的資料", names) == "幫我查曉言的資料"      # inside: left alone
    assert wake_names.strip_called_name("Fridays are good", ["Friday"]) == "Fridays are good"
    # the orb's listener and the orb's own small replies ask the same function
    assert V._strip_wake_name("小燕 幫我截圖", "小言") == "幫我截圖"
    assert orb_app._strip_local_wake_name("小言，待機", "小言") == "待機"
    assert orb_app._strip_local_wake_name("Fridays are good", "Friday") == "Fridays are good"


def test_typed_text_needs_a_pause_after_the_name_and_keeps_its_lines():
    from app.voice import wake_names

    names = ["小言"]
    typed = lambda text: wake_names.strip_called_name(text, names, need_separator=True)   # noqa: E731
    assert typed("小顏，明天台北天氣怎樣") == "明天台北天氣怎樣"
    assert typed("小顏台北") == "小顏台北"
    assert typed("小言幫我查天氣") == "小言幫我查天氣"
    assert typed("小言") == "小言"
    # nobody was called: the message comes back as it was, blank lines and all
    assert typed("第一篇貼文\n\n第二篇貼文") == "第一篇貼文\n\n第二篇貼文"
    assert typed("小言，第一篇\n\n第二篇") == "第一篇\n\n第二篇"


def test_a_path_in_a_sentence_is_read_one_way(tmp_path):
    from app.agent import habits, voice_response_planner
    from app.files import browse, path_text

    assert path_text.find("打開 C:/Users/example/Desktop/報價單.xlsx") == ["C:/Users/example/Desktop/報價單.xlsx"]
    with_brackets = "存在 C:\\Users\\example\\Desktop\\剪影片(最終版)\\a.mp4。"
    assert path_text.find(with_brackets) == ["C:\\Users\\example\\Desktop\\剪影片(最終版)\\a.mp4"]
    assert path_text.find("（檔案在 C:\\x\\y.txt）") == ["C:\\x\\y.txt"]
    assert path_text.find("檔案在（C:\\Users\\example\\Downloads）裡。") == ["C:\\Users\\example\\Downloads"]
    assert path_text.find("**C:\\x\\合併.xlsx** 已完成") == ["C:\\x\\合併.xlsx"]
    assert path_text.find("看 https://example.com/a 這個") == []
    assert browse.resolve_location("「C:\\Users\\example\\Downloads」裡面有什麼") == "C:\\Users\\example\\Downloads"
    # spoken: a path with forward slashes is read as the file it names
    assert voice_response_planner.to_speakable("已存到 C:/Users/example/Downloads/合併.xlsx，共 3 列。") \
        .startswith("已存到 合併.xlsx")
    assert "下載資料夾" in voice_response_planner.to_speakable("檔案在（C:\\Users\\example\\Downloads）裡。")
    # a folder whose name holds brackets is found again when it is really there
    folder = tmp_path / "剪影片(最終版)"
    folder.mkdir()
    assert path_text.existing(f"剛剛存到「{folder}」了。") == [folder]
    # what says WHERE is taken out of a request the same way by the two habit readers
    assert habits._PATH_RE is path_text.PATH_OR_LINK_RE


def test_a_document_path_runs_to_its_extension():
    from app.agent.skills import contract_watch, read_document

    said = "幫我讀 C:\\Users\\example\\Desktop\\我的 合約 2026.docx 的重點"
    assert read_document._PATH_RE.search(said).group(1).endswith("我的 合約 2026.docx")
    assert contract_watch._PATH_RE.search(said).group(1).endswith("我的 合約 2026.docx")


def test_a_platform_is_called_the_same_thing_everywhere():
    from app.agent import loop, response_composer, site_catalog, upload_task
    from app.social import schedule

    table = site_catalog.PLATFORM_NAMES
    assert loop._PLATFORM_NAMES is table and response_composer._PLATFORM_NAME is table
    assert router._PLATFORM_LABEL is table and upload_task._NAMES is table
    assert schedule.PLATFORM_WORDS == {k: table[k] for k in ("facebook", "threads", "instagram")}
    assert site_catalog.platform_name("Twitter") == site_catalog.platform_name("x") == "X（推特）"
    assert site_catalog.platform_name("mastodon") == "mastodon"


def test_the_other_questions_take_the_shared_yes_and_no():
    from app.agent import direct_local_tasks, editor_project_ask

    assert direct_local_tasks._line_answer("送出") == "yes" and direct_local_tasks._line_answer("好喔") == "yes"
    assert direct_local_tasks._line_answer("別傳") == "no"
    assert direct_local_tasks._line_answer("不用了") == "no"            # was neither: the question was dropped
    assert direct_local_tasks._line_answer("好，取消") == "no"
    assert direct_local_tasks._line_answer("嗯") == ""                  # not a yes to sending a message
    assert direct_local_tasks._line_answer("幫我查天氣") == ""
    assert editor_project_ask.choice_for_call(None, "好喔") is True
    assert editor_project_ask.choice_for_call(None, "取消") is False
    assert editor_project_ask.choice_for_call(None, "幫我剪成 30 秒") is None


def test_a_small_state_file_is_swapped_in_even_when_something_holds_it(tmp_path, monkeypatch):
    """A scanner holding the target refuses the swap for a moment: the artifact index
    retried, the other writers did not (and three used ONE fixed temporary name)."""
    import os

    from app.files import atomic

    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    real, refused = os.replace, []

    def held(src, dst):
        if len(refused) < 2:
            refused.append(1)
            raise PermissionError("held by another program")
        return real(src, dst)

    monkeypatch.setattr(atomic.os, "replace", held)
    monkeypatch.setattr(atomic.time, "sleep", lambda s: None)

    atomic.write_text(target, "new")

    assert target.read_text(encoding="utf-8") == "new" and len(refused) == 2
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]        # no temporary file left


def test_the_writers_that_rolled_their_own_use_it(tmp_path, monkeypatch):
    from app.files import atomic
    from app.routines import calendar_events
    from app.runtime import problem_reporting

    written = []
    real = atomic.write_text
    monkeypatch.setattr(atomic, "write_text", lambda path, content, **kw: written.append(str(path)) or real(path, content, **kw))
    monkeypatch.setattr(calendar_events, "_file", lambda: tmp_path / "calendar.json")

    calendar_events._save([{"title": "牙醫"}])
    problem_reporting._atomic_write(tmp_path / "report.json", "{}")

    assert [os_name.rsplit("\\", 1)[-1] for os_name in written] == ["calendar.json", "report.json"]
    assert calendar_events._load() == [{"title": "牙醫"}]


def test_twins_that_agreed_are_one_function_now():
    from app import clock
    from app.browser import bounds, external_commit_executor, perception_hub, web_composer_agent
    from app.media import ai_cutout, stock_footage
    from app.product import store as product_store
    from app.routines import store as routine_store
    from app.runtime import numbers, quality_metrics
    from app.system import android
    from app.tools import image_read, media
    from app.voice import latency_metrics, transcript_filter, worker_process
    from app.voice.stt import whisper_bridge
    from app.voice.tts import melo_bridge, sherpa_melo
    from app.voice.wakeword import kws_bridge
    from app.orb import voice_native as V

    assert external_commit_executor._center is perception_hub._center is web_composer_agent._center is bounds.center
    assert bounds.center([10, 20, 30, 60]) == [20, 40] and bounds.center([5, 5, 5, 9]) is None
    assert product_store._aware_utc is routine_store._aware_utc is clock.aware_utc
    assert media._resolve_within_allowed is image_read._resolve_within_allowed
    assert quality_metrics._number is latency_metrics._safe_number is numbers.non_negative
    assert quality_metrics._percentile is latency_metrics._percentile is numbers.percentile
    assert numbers.percentile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.0 and numbers.non_negative(-1) is None
    assert whisper_bridge._default_runner is kws_bridge._default_runner is melo_bridge._default_runner is worker_process.run
    assert whisper_bridge._parse_output is kws_bridge._parse_output is worker_process.last_json
    assert worker_process.last_json('warning\n{"ok": true, "text": "好"}')["text"] == "好"
    assert V._CONFIRM_HINTS is transcript_filter._CONFIRM_CUES
    for module in (ai_cutout, sherpa_melo, android, stock_footage):
        assert "download.to_file" in __import__("inspect").getsource(module._download)


def test_one_download_loop_reports_how_far_it_is(tmp_path, monkeypatch):
    import io

    from app.files import download

    class Served(io.BytesIO):
        headers = {"Content-Length": "5"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    asked = []
    monkeypatch.setattr(download.urllib.request, "urlopen",
                        lambda request, timeout, context: asked.append(request) or Served(b"hello"))
    seen = []

    size = download.to_file("https://example.invalid/model.bin", tmp_path / "m.bin",
                            lambda done, total: seen.append((done, total)))

    assert size == 5 and (tmp_path / "m.bin").read_bytes() == b"hello"
    assert seen == [(5, 5)] and asked == ["https://example.invalid/model.bin"]
