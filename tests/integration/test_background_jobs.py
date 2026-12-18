"""A real film cut behind the conversation, and background_work through the real executor.

Owner, 2026-11-12: 「背景子任務」. The footage is made here with PyAV; the cut is the real
video_edit tool. A new request arrives while it renders: the cut goes on, its end is told
once, the file is really there. Then one is stopped by the tool.
"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

import av
import numpy as np
import pytest
from PIL import Image

from app import paths
from app.agent import background_jobs, cancellation, executor, interrupt_controller, turn_context
from app.db import database
from app.tools import manifest

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")


def _clip(path: Path, seconds: float, color, size=(640, 360), fps=25) -> Path:
    box = av.open(str(path), "w")
    video = box.add_stream("libx264", rate=fps)
    video.width, video.height = size
    video.pix_fmt = "yuv420p"
    rng = np.random.default_rng(7)
    for i in range(int(seconds * fps)):
        picture = np.full((size[1], size[0], 3), color, dtype=np.uint8)
        picture[:, (i * 4) % size[0]:(i * 4) % size[0] + 40] = rng.integers(0, 255, 3)   # something moves
        frame = av.VideoFrame.from_image(Image.fromarray(picture)).reformat(format="yuv420p")
        frame.pts = i
        for packet in video.encode(frame):
            box.mux(packet)
    for packet in video.encode():
        box.mux(packet)
    box.close()
    return path


@pytest.fixture()
def footage():
    folder = paths.UPLOADS_PATH / "background_test"
    folder.mkdir(parents=True, exist_ok=True)
    return [_clip(folder / f"clip{n}.mp4", 12, color) for n, color in enumerate([(200, 40, 40), (40, 40, 200)])]


class Turn:
    def __init__(self, conv: str, tool: str, args: dict):
        self.conv, self.result = conv, None
        cancellation.start(conv)
        self.generation = cancellation.generation(conv)
        self.thread = threading.Thread(target=self._run, args=(tool, args), daemon=True)
        self.thread.start()

    def _run(self, tool, args):
        cancellation.set_active(self.conv)
        turn_context.set_owner_text("幫我把這兩支影片接起來")
        try:
            self.result = executor.run_tool(tool, args, confirmed=False, task_id=self.conv)
        finally:
            cancellation.finish(self.conv, generation=self.generation)
            cancellation.set_active(None)

    def join(self, timeout=120.0):
        self.thread.join(timeout)
        assert not self.thread.is_alive()
        return self.result


def _wait(condition, timeout=120.0):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _told(conv: str) -> list[str]:
    return [m["content"] for m in database.recent_messages(conv, limit=10) if m["role"] == "assistant"]


def _ask(conv: str, args: dict):
    cancellation.set_active(conv)
    try:
        return executor.run_tool("background_work", args, confirmed=False, task_id=conv)
    finally:
        cancellation.set_active(None)


def test_a_real_cut_goes_on_behind_a_new_request_and_is_told_when_done(footage, monkeypatch):
    monkeypatch.setattr(background_jobs, "_say", lambda job, result: (
        f"背景的「{job.title}」做好了，檔案是「{Path(result.data['local_path']).name}」。"
        if result.success else f"背景的「{job.title}」沒有完成：{result.summary}"))
    conv = "bg-film-" + uuid.uuid4().hex[:8]
    name = "背景測試_" + uuid.uuid4().hex[:6]
    turn = Turn(conv, "video_edit", {"clips": [{"path": str(p)} for p in footage], "edit_style": "clean",
                                     "name": name})
    assert _wait(lambda: background_jobs.running(conv), 30)

    moved = interrupt_controller.let_running_work_go_on(conv, "幫我查明天台北的天氣")
    cancellation.start(conv)                                   # the new request's turn registers
    let_go = turn.join()

    assert moved.startswith("剪影片") and let_go.success and let_go.data.get("background_job"), let_go
    job = next(j for j in background_jobs._JOBS.values() if j.id == let_go.data["background_job"])

    listed = _ask(conv, {"action": "list"})
    assert listed.success and listed.verified
    assert any(j["title"] == job.title for j in listed.data["running"] + listed.data["ended"])

    assert _wait(lambda: _told(conv)), "the film's end was never told"
    assert job.state == background_jobs.DONE, job.result
    film = Path(job.result.data["local_path"])
    assert film.exists() and film.stat().st_size > 20_000 and name in film.name
    with av.open(str(film)) as box:
        assert 23.0 <= float(box.duration) / 1_000_000 <= 25.0          # both clips, whole
    assert film.name in _told(conv)[0] and len(_told(conv)) == 1
    film.unlink()

    manifest.record([{"tool_name": "background_work",
                      "test_name": "test_a_real_cut_goes_on_behind_a_new_request_and_is_told_when_done",
                      "passed": True}])


def test_a_cut_asked_for_in_the_background_is_stopped_by_the_tool(footage, monkeypatch):
    monkeypatch.setattr(background_jobs, "STARTS_WITHIN_S", 0.5)
    conv = "bg-stop-" + uuid.uuid4().hex[:8]
    clips = [{"path": str(p)} for p in footage] * 4                       # long enough to be caught mid-cut
    name = "背景停止測試_" + uuid.uuid4().hex[:6]
    started = Turn(conv, "video_edit", {"clips": clips, "edit_style": "clean", "background": True,
                                        "name": name}).join()
    assert started.success and started.data.get("background_job"), started
    assert "不要說已經完成" in started.summary
    job = background_jobs.running(conv, background_only=True)[0]

    stopped = _ask(conv, {"action": "cancel"})

    assert stopped.success and stopped.verified, stopped
    assert job.state == background_jobs.CANCELLED
    # Really stopped: the cut did not go on to its end and leave a film (it did - the film
    # tools read no stop signal, and 「停下來了」 was said over a finished file).
    assert not job.result.success and job.result.error_type == "cancelled"
    from app import media as video_tool

    time.sleep(1.0)
    assert not [f for f in Path(video_tool.video_home()).rglob("*.mp4") if name in f.name]
    assert _wait(lambda: _told(conv), 20) and "停下來" in _told(conv)[0]
    assert _ask(conv, {"action": "cancel"}).error_type == "nothing_running"
