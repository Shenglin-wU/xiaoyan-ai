"""通用化 §三: the editable-field detector finds WHERE text goes — a single compose box
or a multi-field form (Gmail to/subject/body) — generically, driven by the profile's
field order. No selectors, no coordinates."""

from __future__ import annotations

from app.browser import candidate_classifier as cc
from app.browser import editable_field_detector as efd
from app.browser import site_profiles as sp


def test_single_field_compose_box():
    pool = [{"candidate_id": "box", "role": "textbox", "label": ""}]
    classified = cc.classify_pool(pool, profile=sp.FACEBOOK)
    det = efd.detect(classified, profile=sp.FACEBOOK)
    assert det["found"] is True
    assert det["multi_field"] is False
    assert det["primary"]["candidate_id"] == "box"


def test_gmail_multi_field_form_targets_body():
    pool = [
        {"candidate_id": "to", "role": "textbox", "label": "收件者"},
        {"candidate_id": "subj", "role": "textbox", "label": "主旨"},
        {"candidate_id": "body", "role": "textbox", "label": "內文"},
    ]
    classified = cc.classify_pool(pool, profile=sp.GMAIL)
    det = efd.detect(classified, profile=sp.GMAIL)
    assert det["multi_field"] is True
    assert [f["label"] for f in det["fields"]] == ["收件者", "主旨", "內文"]
    assert det["primary"]["candidate_id"] == "body"   # main content goes to the body


def test_no_editable_found():
    pool = [{"candidate_id": "x", "role": "link", "label": "首頁"}]
    classified = cc.classify_pool(pool, profile=sp.FACEBOOK)
    det = efd.detect(classified, profile=sp.FACEBOOK)
    assert det["found"] is False and det["primary"] is None
