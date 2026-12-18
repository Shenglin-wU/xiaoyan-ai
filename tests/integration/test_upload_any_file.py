"""小言要會用線上工具,就得能把影片、檔案交給網站。

browser_upload_image was the only way to put a file into a web page, and its source
boundary accepted images alone -- so an online editor asking for a video, a form
asking for a PDF, a transcriber asking for audio all got 「not_an_image」.

The upload itself was never image-specific underneath. What was missing was a name
the model would reach for, a boundary that allows media and documents while still
refusing secrets and arbitrary paths, and one real correctness fix: Playwright
ignores ``accept``, so on a page with an image picker before a video picker, the
video went into the image input, reported files=1, and the site would have done
nothing with it -- a verified upload of the wrong thing.

Driven through the registry/executor against a local fixture, the same way the image
upload is proven. Nothing leaves the machine.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app import paths
from app.agent import executor
from app.tools import manifest

FIXTURE = (Path(__file__).resolve().parents[1] / "fixtures" / "upload_any_page.html").as_uri()


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=True)


@pytest.fixture()
def a_video():
    paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
    video = paths.ARTIFACTS_PATH / "xiaoyan-upload-test.mp4"
    # Not a playable video and does not need to be: what is under test is which input
    # it lands in and whether that input really received it.
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    yield video
    video.unlink(missing_ok=True)


def _chosen(input_id: str) -> str:
    from app.browser import service as browser_service

    worker = browser_service._worker() if hasattr(browser_service, "_worker") else None
    page = getattr(worker, "_page", None) if worker else None
    if page is None:
        return ""
    return page.evaluate(
        "(id) => { const e = document.getElementById(id); "
        "return e && e.files && e.files[0] ? e.files[0].name : ''; }", input_id)


def test_a_video_goes_into_the_video_input_not_the_first_one(a_video):
    nav = _run("browser_navigate", {"url": FIXTURE})
    assert nav.success, f"navigate failed: {nav.error_type} {nav.error_message}"

    r = _run("browser_upload_file", {"local_path": str(a_video)})
    assert r.success and r.executed and r.verified, \
        f"upload not verified: {r.error_type} {r.summary}"
    assert "file_input_received" in r.verification_evidence
    assert "video" in str(r.data.get("input_accept") or ""), (
        f"it went into the input accepting {r.data.get('input_accept')!r}")


def test_a_subtitle_file_finds_the_input_that_names_its_extension():
    paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
    subs = paths.ARTIFACTS_PATH / "xiaoyan-upload-test.srt"
    subs.write_text("1\n00:00:00,000 --> 00:00:01,000\n小言\n", encoding="utf-8")
    try:
        _run("browser_navigate", {"url": FIXTURE})
        r = _run("browser_upload_file", {"local_path": str(subs)})
        assert r.success and r.verified, f"{r.error_type} {r.summary}"
        assert ".srt" in str(r.data.get("input_accept") or "")
    finally:
        subs.unlink(missing_ok=True)


def test_uploading_asks_first_because_it_sends_the_file_to_someone_else(a_video):
    _run("browser_navigate", {"url": FIXTURE})
    asked = executor.run_tool("browser_upload_file", {"local_path": str(a_video)},
                              confirmed=False)
    assert not asked.success
    assert asked.needs_confirmation, "a file leaving the machine must be agreed to"


def test_a_secret_is_refused_whatever_it_is_named(tmp_path):
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=x", encoding="utf-8")
    r = _run("browser_upload_file", {"local_path": str(env)})
    assert not r.success and r.error_type == "upload_source_not_allowed"


def test_a_file_outside_every_allowed_folder_is_refused(tmp_path):
    stray = tmp_path / "somewhere.mp4"
    stray.write_bytes(b"\x00" * 32)
    r = _run("browser_upload_file", {"local_path": str(stray)})
    assert not r.success and r.error_type == "upload_source_not_allowed"


def test_an_executable_is_not_something_it_uploads():
    paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
    exe = paths.ARTIFACTS_PATH / "xiaoyan-upload-test.exe"
    exe.write_bytes(b"MZ")
    try:
        r = _run("browser_upload_file", {"local_path": str(exe)})
        assert not r.success and r.error_type == "upload_source_not_allowed"
        assert "檔案類型" in r.error_message
    finally:
        exe.unlink(missing_ok=True)


def test_the_image_upload_still_behaves_exactly_as_before(a_video):
    """Sharing one implementation must not widen the image tool."""
    _run("browser_navigate", {"url": FIXTURE})
    r = _run("browser_upload_image", {"local_path": str(a_video)})
    assert not r.success and r.error_type == "upload_source_not_allowed"


def test_record_the_manifest(a_video):
    _run("browser_navigate", {"url": FIXTURE})
    r = _run("browser_upload_file", {"local_path": str(a_video)})
    assert r.success and r.verified
    manifest.record([{"tool_name": "browser_upload_file",
                      "test_name": "test_record_the_manifest", "passed": True}])
