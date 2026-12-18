"""The independent review before 0.1.94, of the jobs that go on behind the conversation
(a cut, a translation, a download): which sentences stop one, which change one, and what
is said when one ends. Every case here was reproduced by the reviewer against the code as
it stood; the fixes for the office-conversion and security reviews of the same day are
tested beside those features.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import background_jobs, cancellation, interrupt_controller as ic
from app.tools import results


def _job(tool: str, conv: str, *, behind: bool = True, request: str = "") -> background_jobs.Job:
    titles = {"video_translate": "翻譯影片「範例影片」", "video_download": "下載影片"}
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


TRANSLATING = "把這支影片翻成日文配音"


@pytest.mark.parametrize("said", [
    "聲音小一點", "聲音大一點", "把聲音關掉", "聲音太小了", "語音輸入關掉", "不要用語音回答我", "用中文回答就好",
    "改成用英文回答我", "換成台語跟我說話", "別說英文", "中文輸入法切換一下", "英文名字改成 Kevin", "日文歌換一首",
    "男生比較多還是女生比較多", "回覆他英文就好", "翻成英文的話怎麼說", "幫我關閉你的語音", "把麥克風聲音關掉",
    "關閉語音常駐", "聲音太大了，再調小一點好了", "幫我把聲音關掉太吵了", "幫我把這句話翻成英文", "字幕組是誰"])
def test_the_volume_and_xiaoyans_own_voice_are_not_changes_to_a_translation(jobs, said):
    """聲音 / 語音 / 語言 or a language anywhere in the sentence made it 「a change to the
    translation」: it was stopped and run again with the sentence joined on - 17 of the
    owner's own stored requests, every one about the volume or 小言's voice."""
    jobs("video_translate", "conv-t", behind=False, request=TRANSLATING)
    assert ic.film_change_base("conv-t", said) == ""
    assert ic.recut_with_change("conv-t", said) == ""


@pytest.mark.parametrize("said", ["中文", "用英文", "要中文", "日文"])
def test_a_bare_language_is_not_a_change_to_the_translation(jobs, said):
    """「用英文」 may be meant for the assistant's own replies."""
    jobs("video_translate", "conv-t", behind=False, request=TRANSLATING)
    assert ic.film_change_base("conv-t", said) == ""


@pytest.mark.parametrize("said", ["不要翻成日文，翻成英文", "配音改男聲", "不用配音，只要字幕", "字幕大一點",
                                  "改成韓文", "英文就好", "換成英文的", "翻成韓文"])
def test_a_change_that_names_the_translation_s_own_part_is_still_one(jobs, said):
    jobs("video_translate", "conv-t", behind=False, request=TRANSLATING)
    assert ic.film_change_base("conv-t", said) == TRANSLATING


@pytest.mark.parametrize("tool, said, kind", [
    ("video_edit", "幫我停止剪輯", "cut"), ("video_edit", "請不要剪了", "cut"), ("video_edit", "把剪輯取消", "cut"),
    ("video_edit", "剪輯先不要", "cut"), ("video_edit", "全部停掉", "cut"), ("video_edit", "都取消", "cut"),
    ("video_edit", "背景的停掉", "cut"),
    ("video_translate", "幫我取消翻譯", "translate"), ("video_translate", "請停止翻譯", "translate"),
    ("video_translate", "翻譯先不要", "translate"), ("video_translate", "那個翻譯不要了", "translate"),
    ("video_download", "幫我取消下載", "download"), ("video_download", "把下載取消", "download"),
    ("video_download", "下載先不要", "download"), ("video_download", "不要載了", "download"),
    ("video_download", "別載了", "download"), ("video_download", "麻煩先不要下載", "download")])
def test_the_ordinary_ways_of_saying_stop_are_stops(jobs, tool, said, kind):
    """Each of these sent the job on behind the conversation and the sentence to the model."""
    jobs(tool, "conv-s")
    assert ic._jobs_stopped_by("conv-s", said, task_running=False) == ("", {kind})


@pytest.mark.parametrize("said", [
    "影片不要停", "不要停止下載", "下載好了嗎", "幫我下載這個檔案", "翻到下一頁", "剪貼簿清空", "不用下載了直接開",
    "把下載資料夾打開", "停掉音樂", "取消明天的會議", "把鬧鐘取消", "全部刪掉", "都可以", "幫我取消訂單",
    "把背景音樂停掉", "先不要下載別的", "不要翻太快", "把提醒取消", "幫我取消明天的行程", "全部關掉"])
def test_other_sentences_with_those_words_stop_nothing(jobs, said):
    jobs("video_edit", "conv-n")
    jobs("video_download", "conv-n")
    jobs("video_translate", "conv-n")
    assert ic._jobs_stopped_by("conv-n", said, task_running=False) is None


def test_a_stop_followed_by_something_else_is_not_left_to_nobody(jobs):
    """「翻譯取消，把字幕檔存到桌面」: the first reader stood aside for 「a change to the
    translation」, the second did not take it, and the translation went on behind."""
    jobs("video_translate", "conv-l", behind=False, request=TRANSLATING)
    assert ic._jobs_stopped_by("conv-l", "翻譯取消，把字幕檔存到桌面") == ("把字幕檔存到桌面", {"translate"})
    assert ic._jobs_stopped_by("conv-l", "不要翻了，幫我播放日文歌") == ("幫我播放日文歌", {"translate"})
    assert ic._jobs_stopped_by("conv-l", "不要翻了，聲音關掉") == ("聲音關掉", {"translate"})
    # A real change to it is still the change's to take.
    assert ic._jobs_stopped_by("conv-l", "翻譯取消，改成只要字幕") is None
    assert ic.film_change_base("conv-l", "翻譯取消，改成只要字幕") == TRANSLATING


@pytest.mark.parametrize("said", ["停，不要剪了", "算了，不要剪了", "等一下，不要剪了"])
def test_a_stop_word_first_does_not_hide_the_job_named_after_it(jobs, said):
    """Other work in front, the cut behind: the function returned at the bare 停 and the
    cut kept running."""
    jobs("video_edit", "conv-p", behind=True)
    assert ic._jobs_stopped_by("conv-p", said, task_running=True) == ("", {"cut"})


@pytest.mark.parametrize("said", ["翻譯是不是快好了", "是不是還在剪", "下載是不是卡住了", "不是說要剪嗎",
                                  "下載不用了", "下載不要了", "音樂不要了", "配音算了"])
def test_a_question_or_a_stop_for_something_else_leaves_the_cut_in_front_alone(jobs, said):
    """是不是 holds 「不是…是」 and read as a correction: the cut was stopped and the reply was
    「我先停掉原本那條線」. 「下載不用了」 is a stop by the classifier's lists and killed a cut."""
    job = jobs("video_edit", "conv-q", behind=False, request="幫我把尾牙影片剪成30秒精華")
    cancellation.start("conv-q")
    out = ic.handle("conv-q", said)
    assert out.get("type") == ic.NEW_TASK and not job.stop_requested
    assert "放到背景繼續做" in out["reply"]


def test_let_running_work_go_on_lets_a_question_go_on(jobs, monkeypatch):
    jobs("video_edit", "conv-g", behind=False)
    let_go = []
    monkeypatch.setattr(ic, "_goes_on_behind", lambda conv: let_go.append(conv) or "剪影片「尾牙」")
    assert ic.let_running_work_go_on("conv-g", "是不是還在剪") == "剪影片「尾牙」"
    assert ic.let_running_work_go_on("conv-g", "停") == "" and let_go == ["conv-g"]


def test_a_stop_for_another_kind_does_not_stop_what_is_behind(jobs):
    job = jobs("video_edit", "conv-b", behind=True)
    for said in ("下載不用了", "音樂不要了"):
        ic.handle("conv-b", said)
        assert not job.stop_requested
    out = ic.handle("conv-b", "停")
    assert job.stop_requested and "停掉了" in out["reply"]


def test_wait_says_the_film_cannot_be_picked_up_again(jobs):
    """「好的，先暫停，我停在目前這一步等你」 was said of a cut that had been thrown away."""
    jobs("video_edit", "conv-w", behind=False)
    cancellation.start("conv-w")
    out = ic.handle("conv-w", "等一下")
    assert out["type"] == ic.PAUSE and "重新做一次" in out["reply"] and "停在目前這一步" not in out["reply"]


def test_a_change_to_the_film_in_front_leaves_the_one_behind_alone(jobs):
    """It also stopped a cut of another film going on behind, which was then announced as
    stopped 「照你說的」 - a film nobody had mentioned."""
    behind = jobs("video_edit", "conv-2", behind=True, request="幫我剪另一支")
    front = jobs("video_edit", "conv-2", behind=False, request="幫我把尾牙影片剪成30秒精華")
    assert ic.recut_with_change("conv-2", "字幕大一點") == "幫我把尾牙影片剪成30秒精華，字幕大一點"
    assert front.stop_requested and not behind.stop_requested


# -- what is said when a job ends ----------------------------------------------------------

def _ended(tool, result, *, request="", state=background_jobs.FAILED if hasattr(background_jobs, "FAILED") else "failed"):
    job = background_jobs.Job(tool, "下載影片" if tool == "video_download" else "翻譯影片「範例影片」", "conv-e")
    job.request, job.state = request, state
    return job, result


def test_a_job_that_failed_behind_says_why(monkeypatch):
    """A failure carries its reason in error_message; only the summary was read, and every
    failure was 「中途出了問題」."""
    from app.tools import video

    job, res = _ended("video_download", results.fail("download_failed", "這是一個播放清單，請給我其中一支影片的網址。"))
    assert "播放清單" in background_jobs._say(job, res)
    # The sign-in refusal ends with what the MODEL should do next: not read to the owner.
    job, res = _ended("video_download", results.fail("login_required", video._SIGNED_IN_ONLY.format(url="https://x")))
    said = background_jobs._say(job, res)
    assert "要登入才看得到" in said and "browser_" not in said and "給小言" not in said and "video_edit" not in said


def test_a_download_that_was_the_first_step_says_the_rest_was_not_done(monkeypatch):
    from app.agent import memory_digest

    monkeypatch.setattr(memory_digest, "_ask", lambda prompt: "")
    ok = results.ok("影片下載好了：尾牙.mp4。", {"local_path": "C:/Videos/尾牙.mp4"}, executed=True, verified=True)
    job = background_jobs.Job("video_download", "下載影片", "conv-e")
    job.request, job.state = "把這支 YouTube 剪成 30 秒短影音 https://youtu.be/x", background_jobs.DONE
    assert "只下載好" in background_jobs._say(job, ok)
    job.request = "幫我下載這支影片 https://youtu.be/x"
    assert "只下載好" not in background_jobs._say(job, ok)


def test_a_stopped_download_leaves_nothing_in_the_video_folder(tmp_path):
    """The stop is an exception raised inside the downloader's progress report, with the
    half-written file still open; the traceback kept it open and Windows would not remove
    it: 「picture.mp4.part」 stayed in the owner's video folder."""
    from app.agent import progress_bus
    from app.media import video_download

    class Ydl:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=False):
            return {"title": "尾牙", "duration": 30, "extractor_key": "Test",
                    "formats": [{"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a",
                                 "height": 360, "url": "https://x/v.mp4", "protocol": "https"}]}

        def download(self, urls):
            part = Path(self.opts["outtmpl"].replace("%(ext)s", "mp4") + ".part")
            stream = open(part, "wb")                       # noqa: SIM115 - held open, as the downloader holds it
            stream.write(b"half")
            for hook in self.opts["progress_hooks"]:
                hook({"status": "downloading", "downloaded_bytes": 4})   # no total size announced
            stream.close()

    said = []

    def progress(line):
        said.append(line)
        raise progress_bus.Stopped()

    with pytest.raises(progress_bus.Stopped):
        video_download.fetch("https://www.youtube.com/watch?v=abc", tmp_path, progress=progress, ydl_factory=Ydl)
    assert said and "MB" in said[0]                         # reported without a total too
    assert list(tmp_path.iterdir()) == []


# -- the review of these fixes ---------------------------------------------------------------

def _cancelled(conv: str) -> bool:
    return cancellation.status(conv).get("state") in (cancellation.CANCELLING, cancellation.CANCELLED)


@pytest.mark.parametrize("said", ["全部停止", "全部取消", "都停掉", "通通取消", "停，不要剪了", "停止，全部取消",
                                  "等等，全部停掉"])
def test_stop_everything_stops_what_is_in_front_too(jobs, said):
    """Other work in front, a film behind: only the film was stopped and the page job went
    on - the first version of the fix above took the sentence before the stop reached it."""
    film = jobs("video_edit", "conv-all", behind=True)
    cancellation.start("conv-all")
    out = ic.handle("conv-all", said)
    assert out["type"] == ic.CANCEL and film.stop_requested
    assert _cancelled("conv-all")


def test_stopping_only_what_is_behind_leaves_the_front_alone(jobs):
    film = jobs("video_edit", "conv-bg", behind=True)
    cancellation.start("conv-bg")
    for said in ("背景的停掉", "影片不要剪了"):
        film.stop_requested = False
        ic.handle("conv-bg", said)
        assert film.stop_requested and not _cancelled("conv-bg")


@pytest.mark.parametrize("said", ["不是楊梅，是中壢好嗎", "不是台北，是楊梅啦怎麼會這樣", "不要開瀏覽器可以嗎",
                                  "換官方資料好嗎"])
def test_a_correction_of_other_work_is_still_a_correction_with_a_film_behind(jobs, said):
    jobs("video_edit", "conv-pg", behind=True)
    cancellation.start("conv-pg")
    out = ic.handle("conv-pg", said)
    assert out["type"] in (ic.CORRECT, ic.CONSTRAIN, ic.REDIRECT)


@pytest.mark.parametrize("tool, said", [("video_edit", "不是橫式，是直式好嗎"), ("video_translate", "不是日文，是韓文好嗎")])
def test_a_polite_correction_of_the_job_in_front_is_applied(jobs, tool, said):
    """A tag question at the end made it 「a question about the job」: the wrong film went
    on behind and was announced."""
    jobs(tool, "conv-pc", behind=False, request="幫我處理這支影片")
    cancellation.start("conv-pc")
    out = ic.handle("conv-pc", said)
    assert out["type"] == ic.CORRECT and _cancelled("conv-pc")
