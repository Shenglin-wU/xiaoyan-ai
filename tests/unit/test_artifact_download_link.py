"""The download-link contract: a make_table artifact must reach the chat envelope
with a clickable download URL (token-signed), so the frontend can render a download
card. This locks the BACKEND half (the JS rendering is verified on the real machine).

Regression for the bug where make_table produced a CSV/XLSX artifact but the reply
showed only plain text — the frontend only rendered images, and here we ensure the
envelope at least carries the download_url the card needs.
"""

from __future__ import annotations

from app.agent import executor, router
from app.artifacts import model


def _make_table_artifact_id():
    r = executor.run_tool("make_table",
                          {"headers": ["名稱", "數量"], "rows": [["蘋果", 12]],
                           "format": "xlsx", "title": "庫存"}, confirmed=False)
    assert r.success and r.data.get("artifact_id")
    return r.data["artifact_id"], r.data["artifact_type"]


def test_make_table_artifact_reaches_envelope_with_download_url():
    aid, atype = _make_table_artifact_id()
    assert atype == model.XLSX
    env = {"status": "已完成", "friendly_message": "做好了",
           "context_update": {"artifacts": [aid]}}
    router._attach_artifacts(env, "c1")
    arts = env.get("artifacts")
    assert arts and arts[0]["artifact_id"] == aid
    # the card needs a clickable, token-signed download URL — not just metadata
    url = arts[0].get("download_url")
    assert url and url.startswith(f"/api/artifacts/{aid}/download?token=")
    # type is carried so the frontend labels it (Excel/CSV…), and no local path leaks
    assert arts[0]["type"] == model.XLSX
    assert "local_path" not in arts[0]


def test_csv_artifact_also_carries_download_url():
    r = executor.run_tool("make_table",
                          {"rows": [["a", "b"], ["1", "2"]], "format": "csv"}, confirmed=False)
    env = {"status": "已完成", "context_update": {"artifacts": [r.data["artifact_id"]]}}
    router._attach_artifacts(env, "c1")
    assert env["artifacts"][0]["download_url"]
    assert env["artifacts"][0]["type"] == model.CSV
