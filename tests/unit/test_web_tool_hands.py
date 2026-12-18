"""The pure parts of 「put a file into a web tool, take the result out」.

Offline. The real-machine halves are in tests/integration/test_upload_any_file.py
and test_wait_for_download.py.
"""

from __future__ import annotations

from app import paths
from app.agent import loop, safety
from app.browser import form_interaction


class TestWhichInputAFileBelongsIn:
    """Playwright ignores ``accept``. The first file input is not the right one."""

    def test_video_rules(self):
        assert form_interaction.accept_matches("video/*", "cut.mp4") is True
        assert form_interaction.accept_matches("image/*", "cut.mp4") is False
        assert form_interaction.accept_matches(".mkv,video/*", "cut.mkv") is True

    def test_extension_tokens(self):
        assert form_interaction.accept_matches(".srt,.vtt", "subs.srt") is True
        assert form_interaction.accept_matches(".srt,.vtt", "subs.txt") is False

    def test_exact_mime(self):
        assert form_interaction.accept_matches("application/pdf", "form.pdf") is True

    def test_no_accept_takes_anything_and_says_so(self):
        assert form_interaction.accept_matches("", "anything.bin") is None

    def test_ranking_puts_the_named_input_first_and_the_refusing_one_last(self):
        accepts = ["image/*", "", "video/*"]
        assert form_interaction.rank_file_inputs(accepts, "cut.mp4") == [2, 1, 0]

    def test_ranking_keeps_page_order_among_equals(self):
        assert form_interaction.rank_file_inputs(["", ""], "x.mp4") == [0, 1]


class TestWhatMayBeUploaded:
    def test_media_and_documents_from_an_allowed_folder(self):
        paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
        for name in ("a.mp4", "a.mov", "a.mp3", "a.pdf", "a.docx", "a.srt", "a.png"):
            target = paths.ARTIFACTS_PATH / name
            target.write_bytes(b"x")
            try:
                assert safety.upload_file_allowed(str(target)) == (True, "ok"), name
            finally:
                target.unlink(missing_ok=True)

    def test_not_archives_executables_or_scripts(self):
        paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
        for name in ("a.zip", "a.exe", "a.bat", "a.ps1", "a.py"):
            target = paths.ARTIFACTS_PATH / name
            target.write_bytes(b"x")
            try:
                ok, why = safety.upload_file_allowed(str(target))
                assert not ok and why == "file_type_not_uploadable", name
            finally:
                target.unlink(missing_ok=True)

    def test_a_database_is_stopped_before_its_type_is_even_asked(self):
        """A .db is a credential-class file: refused as forbidden, the stronger rule."""
        paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
        target = paths.ARTIFACTS_PATH / "a.db"
        target.write_bytes(b"x")
        try:
            assert safety.upload_file_allowed(str(target)) == (False, "forbidden_path")
        finally:
            target.unlink(missing_ok=True)

    def test_the_image_rule_is_unchanged_by_sharing_its_body(self):
        paths.ARTIFACTS_PATH.mkdir(parents=True, exist_ok=True)
        video = paths.ARTIFACTS_PATH / "clip.mp4"
        video.write_bytes(b"x")
        try:
            assert safety.upload_source_allowed(str(video))[1] == "not_an_image"
        finally:
            video.unlink(missing_ok=True)

    def test_secrets_are_refused_by_both(self, tmp_path):
        env = tmp_path / ".env"
        env.write_text("x", encoding="utf-8")
        assert safety.upload_file_allowed(str(env))[1] == "forbidden_path"


def test_the_prompt_tells_it_to_look_up_an_unfamiliar_tool_before_using_it():
    """The behaviour the owner described, stated where the model reads it."""
    prompt = loop.SYSTEM_PROMPT
    assert "browser_upload_file" in prompt
    assert "file_wait_for_download" in prompt
    assert "web_search" in prompt and "先上網查怎麼解決" in prompt
    # And the limits: signing up and paying stay the user's.
    assert "不要自己註冊或付款" in prompt


def test_waiting_for_a_download_is_a_read():
    assert safety._TOOL_ACTION["file_wait_for_download"] == "read"



class TestTheFileDialogIsFoundByWhatItIs:
    """A page title is not a dialog.

    On the user's normal browser, uploading means typing the path into Windows' file
    dialog. The dialog was found by title words -- 開啟 / Open / 上傳 -- and a browser
    window is titled by its page. On YouTube Studio's upload page the Chrome window
    itself matched, and the next step types a path into whatever matched and presses
    Enter.
    """

    def _router(self):
        from app.browser import runtime_router

        return runtime_router

    def test_the_browser_window_titled_upload_is_not_the_dialog(self):
        windows = [
            {"title": "上傳影片 - YouTube Studio - Google Chrome",
             "class_name": "Chrome_WidgetWin_1", "window_handle": "1"},
            {"title": "開啟", "class_name": "#32770", "window_handle": "2"},
        ]
        found = self._router()._find_file_dialog(windows)
        assert found and found["window_handle"] == "2"

    def test_no_dialog_at_all_is_none_even_with_matching_titles(self):
        windows = [
            {"title": "上傳影片 - YouTube Studio - Google Chrome",
             "class_name": "Chrome_WidgetWin_1", "window_handle": "1"},
            {"title": "Open house notes.docx - Word", "class_name": "OpusApp",
             "window_handle": "3"},
        ]
        assert self._router()._find_file_dialog(windows) is None

    def test_a_dialog_that_is_not_a_file_picker_is_not_used(self):
        windows = [{"title": "確認", "class_name": "#32770", "window_handle": "4"}]
        assert self._router()._find_file_dialog(windows) is None
