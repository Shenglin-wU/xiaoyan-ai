"""After 0.1.93 (owner, 2026-11-12: 「先不換，可以優化其他地方」).

From the installed copy's own records: 9 % of real turns spent a model round asking for
tools, nearly all of them a short sentence in the middle of a page job; and only a film
being cut went on behind the conversation.
"""
from __future__ import annotations

import pytest

from app.agent import background_jobs, interrupt_controller, tool_selection
from app.tools import results
from app.tools import video


# -- a short sentence in the middle of a job keeps the job's tools -------------------------
@pytest.mark.parametrize("said", ["對，我確定", "下一步", "永久刪除", "往下滑", "回上一頁", "選房地產經紀人",
                                  "把這一頁關掉", "你沒辦法幫我刪除嗎"])
def test_the_next_short_sentence_of_a_page_job_keeps_the_page_tools(said):
    """Each of these arrived with no browser tools and the model spent a round asking for
    them. Naming every such word never ends; what they share is when they are said and
    how short they are."""
    tool_selection.remember_used("conv-page", ["browser_snapshot", "browser_click"])
    assert "browser" in tool_selection.select_families(said, {}, "conv-page")
    assert "browser" not in tool_selection.select_families(said, {}, "another-conversation")


@pytest.mark.parametrize("said", ["今天天氣如何", "現在幾點", "三乘以四"])
def test_a_question_a_fixed_route_answers_brings_nothing_along(said):
    tool_selection.remember_used("conv-film", ["video_find", "video_edit"])
    assert "video" not in tool_selection.select_families(said, {}, "conv-film")


def test_a_long_sentence_and_a_late_one_stand_on_their_own_words(monkeypatch):
    tool_selection.remember_used("conv-late", ["browser_snapshot"])
    long_one = "幫我整理一下上個月所有客戶的聯絡方式然後做成一份清單給我看"
    assert "browser" not in tool_selection.select_families(long_one, {}, "conv-late")
    real = tool_selection.time.time
    monkeypatch.setattr(tool_selection.time, "time", lambda: real() + tool_selection._GOES_ON_WITHIN_S + 5)
    assert "browser" not in tool_selection.select_families("下一步", {}, "conv-late")
    # A plain yes still reaches further back (the rule that was there before).
    assert "browser" in tool_selection.select_families("好", {}, "conv-late")


def test_a_page_job_is_not_remembered_as_mail_and_social_work():
    """The social and mail families are the browser family plus five tools each: every
    click on a page was remembered as all three, and each follow-up carried the Gmail and
    social tools along."""
    assert tool_selection._used_families(["browser_snapshot", "browser_click"]) == {"browser"}
    assert tool_selection._used_families(["browser_click", "gmail_list"]) == {"browser", "mail"}
    assert tool_selection._used_families(["social_inbox"]) == {"social"}
    assert tool_selection._used_families(["video_edit", "file_list"]) == {"video", "files"}
    assert tool_selection._used_families(["browser_open_prefilled"]) == {"browser", "prefilled"}
    tool_selection.remember_used("conv-narrow", ["browser_snapshot", "browser_type"])
    assert tool_selection.select_families("下一步", {}, "conv-narrow") >= {"browser"}
    assert not tool_selection.select_families("下一步", {}, "conv-narrow") & {"mail", "social"}


def test_running_an_account_has_the_tools_that_press_a_page():
    """The social family holds the page tools itself (a post, a comment, a page are
    pressed there): 「social brings browser」 was a line that added nothing."""
    from app.agent.tool_selection import FAMILIES

    assert set(FAMILIES["browser"]) <= set(FAMILIES["social"])
    assert "social" in tool_selection.select_families("你幫我建立粉專吧", {}, "conv-new")


def test_a_click_inside_a_mail_job_keeps_the_mail_tools():
    """Turn 1 lists the mail, turn 2 clicks on the Gmail page, turn 3 says 「封存它」: the
    click was remembered as browser work alone and the mail tools were gone."""
    conv = "conv-mail-job"
    tool_selection.remember_used(conv, ["gmail_list"])
    tool_selection.remember_used(conv, ["browser_click", "browser_snapshot"])
    assert {"mail", "browser"} <= tool_selection.select_families("封存它", {}, conv)
    tool_selection.remember_used("conv-social-job", ["social_inbox"])
    tool_selection.remember_used("conv-social-job", ["browser_type"])
    assert "social" in tool_selection.select_families("下一則也回", {}, "conv-social-job")


def test_another_kind_of_work_ends_the_mail_job():
    conv = "conv-mail-then-film"
    tool_selection.remember_used(conv, ["gmail_list"])
    tool_selection.remember_used(conv, ["video_edit"])
    assert "mail" not in tool_selection.select_families("下一步", {}, conv)
    # ...and a page job that never touched mail does not become one
    tool_selection.remember_used("conv-page-only", ["browser_click"])
    tool_selection.remember_used("conv-page-only", ["browser_type"])
    assert not tool_selection.select_families("下一步", {}, "conv-page-only") & {"mail", "social"}


def test_what_ran_after_a_yes_is_remembered_too():
    """A page job that asked once: the tools after the yes were never recorded."""
    import inspect

    from app.agent import loop

    source = inspect.getsource(loop.resume_with_confirmation)
    assert "tool_selection.remember_used(" in source


# -- translating and downloading go on behind the conversation too ---------------------------
def test_translate_and_download_are_run_as_jobs():
    from app.tools import registry

    registry.ensure_loaded()
    assert registry.get("video_translate").handler is video._video_translate_job
    assert registry.get("video_download").handler is video._video_download_job
    for name in ("video_translate", "video_download"):
        assert "background" in registry.get(name).parameters_schema["properties"]


def test_with_no_turn_around_it_the_work_simply_runs(monkeypatch):
    seen = {}

    def translate(payload):
        seen.update(payload)
        return results.ok("翻好了", {"local_path": "C:/x/片_英文.mp4"}, executed=True, verified=True)

    monkeypatch.setattr(video, "_video_translate", translate)
    done = video._video_translate_job({"path": "C:/x/片.mp4", "language": "英文", "background": True})
    assert done.success and "background" not in seen and seen["language"] == "英文"


def _job(tool: str, conv: str, *, behind: bool = True, request: str = "") -> background_jobs.Job:
    titles = {"video_translate": "翻譯影片「訪談」", "video_download": "下載影片"}
    job = background_jobs.Job(tool, titles.get(tool, "剪影片「尾牙」"), conv)
    job.detached, job.request = behind, request
    with background_jobs._LOCK:
        background_jobs._JOBS[job.id] = job
    return job


@pytest.fixture()
def jobs():
    made = []

    def make(tool, conv, **kw):
        made.append(_job(tool, conv, **kw))
        return made[-1]

    yield make
    with background_jobs._LOCK:
        for job in made:
            background_jobs._JOBS.pop(job.id, None)


def _stops(conv, said):
    return interrupt_controller._means_stop_the_film(conv, said, task_running=False)


@pytest.mark.parametrize("said", ["不要翻了", "先不要翻譯", "翻譯先停", "背景的翻譯停掉", "不翻了", "影片先停"])
def test_words_that_stop_a_translation_stop_it(jobs, said):
    jobs("video_translate", "conv-tr")
    assert _stops("conv-tr", said)


@pytest.mark.parametrize("said", ["翻譯好了嗎", "幫我翻譯這句話", "不要翻成日文，翻成英文", "下載 LINE",
                                  "別配音了", "不要配音", "不用下載", "不要剪了", "配音不要用男聲"])
def test_other_words_do_not_stop_a_translation(jobs, said):
    """配音 is a part of the translation, and 下載 / 剪 name another kind of job."""
    jobs("video_translate", "conv-tr")
    assert not _stops("conv-tr", said)


@pytest.mark.parametrize("said", ["先不要下載", "下載取消", "不要下載了", "背景的下載取消"])
def test_words_that_stop_a_download_stop_it(jobs, said):
    jobs("video_download", "conv-dl")
    assert _stops("conv-dl", said)
    assert not _stops("conv-dl", "不要翻了") and not _stops("conv-dl", "不要剪了")
    assert not _stops("conv-dl", "把背景的下載取消掉然後關機")


@pytest.mark.parametrize("behind", [True, False])
@pytest.mark.parametrize("said", [
    "不要下載", "不用下載", "取消下載", "先不要下載", "下載不用了", "下載取消", "背景的下載取消", "那個不用下載",
    "不用翻譯", "不要翻譯", "這個不用翻譯", "翻譯不用了", "不要配音", "不用配音", "影片不要配音", "它不用配音",
    "配音算了", "不配", "不載", "不翻", "不要翻", "不要配"])
def test_words_about_translating_or_downloading_leave_a_cut_alone(jobs, said, behind):
    """With only a film being cut these are answers about something else, or a detail of
    the film. For a day they stopped the cut (review, 2026-11-12)."""
    jobs("video_edit", "conv-cut", behind=behind)
    assert not _stops("conv-cut", said)
    for stop in ("不要剪了", "影片先停", "那支不要了"):
        assert _stops("conv-cut", stop)


def test_a_stop_is_for_the_job_it_names(jobs):
    cut = jobs("video_edit", "conv-two")
    translation = jobs("video_translate", "conv-two")
    assert interrupt_controller._jobs_stopped_by("conv-two", "不要翻了", task_running=False) == ("", {"translate"})
    titles, in_front = interrupt_controller._stop_the_film("conv-two", {"translate"})
    assert titles == ["翻譯影片「訪談」"] and not in_front
    assert translation.stop_requested and not cut.stop_requested
    assert interrupt_controller._jobs_stopped_by("conv-two", "影片先停", task_running=False)[1] == {"cut", "translate"}


def test_a_job_behind_is_stopped_without_cancelling_the_turn_in_front(jobs):
    """「影片不要剪了」 with the cut behind and other work in front: only the cut."""
    jobs("video_edit", "conv-behind", behind=True)
    titles, in_front = interrupt_controller._stop_the_film("conv-behind", {"cut"})
    assert titles and not in_front
    held = jobs("video_edit", "conv-held", behind=False)
    titles, in_front = interrupt_controller._stop_the_film("conv-held", {"cut"})
    assert titles and in_front and held.stop_requested


@pytest.mark.parametrize("said", ["不要翻成日文，翻成英文", "配音改男聲", "不用配音，只要字幕", "字幕大一點",
                                  "別配音了", "翻譯取消，改成只要字幕", "翻成英文就好"])
def test_a_change_to_the_translation_in_front_runs_it_again_with_the_change(jobs, said):
    """Left to go on behind, the translation the owner had just taken back ran to its end
    and was announced; 「不用配音，只要字幕」 stopped it and left 「只要字幕」 as the request."""
    job = jobs("video_translate", "conv-ch", behind=False, request="把這支影片翻成日文配音")
    assert not _stops("conv-ch", said)
    assert interrupt_controller.film_change_base("conv-ch", said) == "把這支影片翻成日文配音"
    merged = interrupt_controller.recut_with_change("conv-ch", said)
    assert merged.startswith("把這支影片翻成日文配音") and said in merged
    assert job.stop_requested


@pytest.mark.parametrize("said", ["現在幾點", "幫我查明天天氣", "翻譯好了嗎", "把這封信翻成英文", "播放音樂",
                                  "幫我把這句話翻成英文", "翻成英文：我明天請假", "「你好」翻成日文"])
def test_other_sentences_do_not_change_the_translation(jobs, said):
    jobs("video_translate", "conv-ch2", behind=False, request="把這支影片翻成日文配音")
    assert interrupt_controller.film_change_base("conv-ch2", said) == ""


def test_a_translation_behind_is_not_run_again(jobs):
    jobs("video_translate", "conv-ch3", behind=True, request="把這支影片翻成日文配音")
    assert interrupt_controller.film_change_base("conv-ch3", "配音改男聲") == ""


def test_the_end_of_a_download_is_told_without_the_notes_to_the_model(monkeypatch):
    from app.agent import memory_digest

    monkeypatch.setattr(memory_digest, "_ask", lambda prompt: None)     # no rewording this time
    job = background_jobs.Job("video_download", "下載影片", "conv-say")
    job.state = background_jobs.DONE
    summary = ("影片下載好了：房市分析.mp4（YouTube，3 分 20 秒，1080p），存在「D:\\影片」。"
               "接著直接用 video_info／video_edit 剪它（clips 放這個路徑）。回覆時提醒一句：只剪自己有權使用的影片。")
    said = background_jobs._say(job, results.ok(summary, {"local_path": "D:\\影片\\房市分析.mp4"},
                                               executed=True, verified=True))
    assert "房市分析.mp4" in said and "下載好了" in said
    assert "video_" not in said and "clips" not in said and "回覆時" not in said
    assert background_jobs._for_the_owner("已剪好。回覆時列出編號。存在桌面。") == "已剪好。"


def test_the_download_tells_the_model_what_comes_next_beside_the_summary():
    import inspect

    source = inspect.getsource(video._video_download)
    assert '"next":' in source
    assert "video_info" not in source.split("summary = ")[1].split("return results.ok")[0]
