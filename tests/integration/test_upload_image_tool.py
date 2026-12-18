"""browser_upload_image integration test (Module D).

Drives the tool through the registry/executor against a local fixture with a
(hidden) file input — the isolated/CDP set_input_files path — and records the
manifest so the tool is exposed to the LLM. Verifies a real DOM effect (the input
actually received the file), not just a button press."""

from pathlib import Path

import pytest

from app.agent import executor, image_assets
from app.tools import manifest

FIXTURE = (Path(__file__).resolve().parents[1] / "fixtures" / "upload_page.html").as_uri()


@pytest.fixture(scope="module", autouse=True)
def _png(tmp_path_factory):
    # A real PNG to upload (use the app's own draft renderer for a valid file).
    res = image_assets.create_social_image("upload-it-test", topic="房市趨勢")
    return res["local_path"]


def _run(name, args=None):
    return executor.run_tool(name, args or {}, confirmed=True)


def test_browser_upload_image_sets_file_and_manifest(_png):
    nav = _run("browser_navigate", {"url": FIXTURE})
    assert nav.success, f"navigate failed: {nav.error_type} {nav.error_message}"

    r = _run("browser_upload_image", {"local_path": _png})
    assert r.success and r.executed and r.verified, \
        f"upload not verified: {r.error_type} {r.summary}"
    assert "file_input_received" in r.verification_evidence

    manifest.record([{"tool_name": "browser_upload_image",
                      "test_name": "test_browser_upload_image_sets_file_and_manifest",
                      "passed": True}])


def test_browser_upload_image_missing_file_is_honest():
    _run("browser_navigate", {"url": FIXTURE})
    r = _run("browser_upload_image", {"local_path": "C:/no/such/image_xyz.png"})
    assert not r.success and r.error_type in ("file_not_found", "upload_failed")
