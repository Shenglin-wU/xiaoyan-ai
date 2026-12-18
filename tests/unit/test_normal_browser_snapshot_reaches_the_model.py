"""The owner's normal browser answers a snapshot already grouped, with no flat list.

The snapshot tool regrouped the missing list and handed the model an empty page:
YouTube Studio's 101 controls arrived as {} and the upload stopped at 「no upload
button」. The groups the runtime found are what the model must see.
"""

from __future__ import annotations

from app.tools import browser


def test_grouped_runtime_snapshot_is_passed_on(monkeypatch):
    groups = {"primary_actions": [{"ref": "page:0:24", "role": "button", "name": "建立"},
                                  {"ref": "page:0:90", "role": "button", "name": "上傳影片"}],
              "result_links": [{"ref": "link:0:2", "role": "link", "name": "建立貼文"}]}
    monkeypatch.setattr(browser.runtime_router, "execute",
                        lambda action, payload, timeout=30: {
                            "success": True, "action": "snapshot", "source": "uia",
                            "groups": groups, "relevant_elements_count": 3, "revision": 4})
    r = browser._snapshot({})
    assert r.success
    names = [e["name"] for e in r.data["groups"]["primary_actions"]]
    assert names == ["建立", "上傳影片"]
    assert r.data["relevant_elements_count"] == 3
    assert browser._TARGET_LABELS.get("page:0:90") == "上傳影片"


def test_vision_targets_are_passed_on_too(monkeypatch):
    monkeypatch.setattr(browser.runtime_router, "execute",
                        lambda action, payload, timeout=30: {
                            "success": True, "source": "vision", "revision": 2,
                            "clickable_targets": [{"id": "v1", "label": "上傳", "role": "button"}]})
    r = browser._snapshot({})
    assert r.data["groups"]["visual_targets"][0]["label"] == "上傳"
