"""網路工具做完的東西,小言沒辦法拿回來。

A person uses an online editor, presses 下載, and goes to their Downloads folder.
小言 had nothing for the second half: whatever a web tool cut, converted or exported
was saved by the browser to a folder the agent never looked in, so the result of the
whole task could not be handed back.

Runs against the REAL Downloads folder on this machine -- resolved through Windows'
known-folder API, because people move it -- writing and removing only uniquely named
files of its own. The browser's own write pattern is reproduced exactly: a
``.crdownload`` that grows and is then renamed, which is the moment a file becomes
real and the moment a careless check hands over half of it.
"""

from __future__ import annotations

import threading
from pathlib import Path
import time
import uuid

import pytest

from app.agent import executor
from app.tools import files as file_tools
from app.tools import manifest


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=False)


@pytest.fixture()
def downloads():
    folder = file_tools.downloads_folder()
    if not folder.is_dir():
        pytest.skip("this machine has no Downloads folder")
    made = []
    yield folder, made
    for path in made:
        for candidate in (path, path.with_name(path.name + ".crdownload")):
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass


def _browser_saves(folder, name: str, chunks: int = 4, delay: float = 0.4):
    """Write the way Chrome does: grow a .crdownload, then rename it into place."""
    partial = folder / (name + ".crdownload")
    with open(partial, "wb") as handle:
        for _ in range(chunks):
            handle.write(b"\x00" * 64 * 1024)
            handle.flush()
            time.sleep(delay)
    partial.rename(folder / name)


def test_it_waits_for_the_download_to_finish_and_hands_over_the_whole_file(downloads):
    folder, made = downloads
    name = f"xiaoyan-cut-{uuid.uuid4().hex[:8]}.mp4"
    made.append(folder / name)
    writer = threading.Thread(target=_browser_saves, args=(folder, name), daemon=True)
    writer.start()

    got = _run("file_wait_for_download", {"name_contains": name, "timeout_seconds": 30})
    writer.join(timeout=10)
    assert got.success and got.verified, got.data
    assert got.data["name"] == name, "it handed over the partial file"
    assert got.data["size_bytes"] == 4 * 64 * 1024, "it handed over a file still growing"
    assert got.data["artifact_type"] == "video"
    assert "not_a_partial_download" in got.verification_evidence


def test_the_downloaded_file_comes_back_to_the_user_as_an_artifact(downloads):
    """The point of picking it up: the user gets the thing the web tool made.

    This test runs on a fresh data root with NO registered folders -- which is also
    every install where the user never pressed 「加入常用資料夾」. The first version
    left indexing to the loop, which refused the Downloads folder as outside the
    allowed roots, logged a warning, and handed the user nothing. The file is now
    copied into 小言's own store when it cannot be indexed where it lies.
    """
    from app import paths
    from app.artifacts import store

    folder, made = downloads
    name = f"xiaoyan-export-{uuid.uuid4().hex[:8]}.pdf"
    target = folder / name
    made.append(target)
    body = b"%PDF-1.4\n" + b"0" * 2048
    target.write_bytes(body)

    got = _run("file_wait_for_download", {"name_contains": name, "timeout_seconds": 10})
    assert got.success and got.verified, got.summary
    assert got.data["delivered"] is True
    artifact = store.get(got.data["artifact_id"])
    assert artifact is not None, "no artifact behind the id it reported"
    assert artifact.size == len(body)

    delivered = Path(got.data["local_path"])
    assert delivered.read_bytes() == body, "what is handed over is not what was downloaded"
    assert str(delivered.resolve()).startswith(str(paths.ARTIFACTS_PATH.resolve())), (
        "on a machine with no registered folders the download must be copied into "
        "小言's own store, not indexed where it lies")
    assert "copied_to_store" in got.verification_evidence
    assert target.read_bytes() == body, "the user's own download must be left untouched"

    ctx: dict = {}
    from app.agent import loop

    loop._track_artifacts(ctx, "download-test", "file_wait_for_download", got)
    assert ctx.get("artifacts") == [got.data["artifact_id"]]


def test_nothing_arriving_is_an_answer_not_a_success(downloads):
    got = _run("file_wait_for_download",
               {"name_contains": f"never-{uuid.uuid4().hex}", "timeout_seconds": 2})
    assert got.success               # the waiting ran fine
    assert got.verified is False      # and nothing came
    assert got.data["found"] is False
    assert got.data["still_downloading"] is False
    assert "沒有出現新的檔案" in got.summary


def test_a_download_still_in_progress_says_so(downloads):
    """Two different timeouts: 「wait longer」 and 「it never started」."""
    folder, made = downloads
    name = f"xiaoyan-slow-{uuid.uuid4().hex[:8]}.mp4"
    made.append(folder / name)
    (folder / (name + ".crdownload")).write_bytes(b"\x00" * 1024)

    got = _run("file_wait_for_download", {"timeout_seconds": 2, "since_seconds": 30,
                                          "name_contains": f"no-match-{uuid.uuid4().hex}"})
    assert got.verified is False
    # name_contains excludes the finished-file search, not the in-progress probe: a
    # half-written file anywhere recent is still worth reporting as 「still going」.
    assert got.data["still_downloading"] is True
    assert "還在下載" in got.summary


def test_it_only_takes_the_types_asked_for(downloads):
    folder, made = downloads
    tag = uuid.uuid4().hex[:8]
    wrong = folder / f"xiaoyan-{tag}-notes.txt"
    right = folder / f"xiaoyan-{tag}-final.mp4"
    made += [wrong, right]
    wrong.write_text("x", encoding="utf-8")
    time.sleep(0.05)
    right.write_bytes(b"\x00" * 4096)
    wrong.touch()                     # the newest file is the WRONG type

    got = _run("file_wait_for_download", {"name_contains": tag, "extensions": ["mp4"],
                                          "timeout_seconds": 10})
    assert got.success and got.verified
    assert got.data["name"].endswith(".mp4")


def test_record_the_manifest(downloads):
    folder, made = downloads
    name = f"xiaoyan-manifest-{uuid.uuid4().hex[:8]}.mp4"
    made.append(folder / name)
    threading.Thread(target=_browser_saves, args=(folder, name, 2, 0.2), daemon=True).start()
    got = _run("file_wait_for_download", {"name_contains": name, "timeout_seconds": 20})
    assert got.success and got.verified
    manifest.record([{"tool_name": "file_wait_for_download",
                      "test_name": "test_record_the_manifest", "passed": True}])
