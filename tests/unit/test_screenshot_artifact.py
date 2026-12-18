"""A screenshot the user was told about must be one they can open.

The workers returned the FILENAME as artifact_id — an id the artifact store had
never issued. The tracker takes an artifact_id as proof registration already
happened, so it skipped it, and the envelope then dropped an id nothing could
resolve: 「已經幫您截好圖了！」 with no picture behind it.
"""

from __future__ import annotations

from pathlib import Path


def test_the_workers_do_not_invent_an_artifact_id():
    for name in ("app/desktop/worker.py", "app/desktop/macos_worker.py"):
        source = Path(name).read_text(encoding="utf-8")
        assert '"artifact_id": out.name' not in source, name
        assert '"local_path": str(out)' in source, name
    browser = Path("app/browser/worker.py").read_text(encoding="utf-8")
    assert '"artifact_id": artifact_id' not in browser


def test_the_tools_pass_the_path_and_let_the_store_assign_the_id():
    for name in ("app/tools/desktop.py", "app/tools/browser.py"):
        source = Path(name).read_text(encoding="utf-8")
        assert '"artifact_id": r.get("artifact_id")' not in source, name


def test_the_tracker_still_honours_a_real_artifact_id():
    """A tool that genuinely registered its own artifact (make_table) must not be
    re-registered — that behaviour is what the fake id was abusing."""
    from app.agent import loop

    import inspect
    source = inspect.getsource(loop._track_artifacts)
    assert 'aid = data.get("artifact_id")' in source
