"""Text insertion verifier (本輪 §六) — filling a composer is NOT done until the text
is verified IN the editable area. Read it back and require >=80% match; build the
verification_evidence the loop reports. Never claims published.
"""

from __future__ import annotations

import re
from typing import Any

MATCH_THRESHOLD = 0.80


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", (s or "")).strip()


def match_ratio(expected: str, actual: str) -> float:
    """Character-overlap ratio of actual vs expected (whitespace-insensitive). 1.0 when
    actual contains all of expected; robust to trailing UI text around the paste."""
    e, a = _norm(expected), _norm(actual)
    if not e:
        return 0.0
    if e in a:
        return 1.0
    # longest-common-substring-ish: fraction of expected chars present in order-window
    from difflib import SequenceMatcher
    return SequenceMatcher(None, e, a).ratio()


def verify(*, expected_text: str, readback_text: str = "", editable_focused: bool = False,
           paste_executed: bool = False, composer_dialog_visible: bool = False,
           publish_button_visible: bool = False, ocr_text: str = "") -> dict[str, Any]:
    """Return {success, evidence, match_ratio, readback_via_ocr}. success requires the
    text really be in the editor (readback or OCR match) PLUS >=2 evidence items; a
    visible-but-unclicked publish button is recorded (never pressed)."""
    evidence: list[str] = []
    if editable_focused:
        evidence.append("editable_focused")
    if paste_executed:
        evidence.append("paste_executed")
    if composer_dialog_visible:
        evidence.append("composer_dialog_visible")

    ratio = match_ratio(expected_text, readback_text)
    readback_matched = ratio >= MATCH_THRESHOLD
    readback_via_ocr = False
    if not readback_matched and ocr_text:
        ocr_ratio = match_ratio(expected_text, ocr_text)
        if ocr_ratio >= MATCH_THRESHOLD:
            readback_via_ocr = True
            ratio = ocr_ratio
    if readback_matched:
        evidence.append("readback_text_matched")
    elif readback_via_ocr:
        evidence.append("readback_via_ocr")
    if publish_button_visible:
        evidence.append("publish_button_visible_but_not_clicked")

    text_present = readback_matched or readback_via_ocr
    success = bool(editable_focused and paste_executed and text_present and len(evidence) >= 2)
    return {"success": success, "evidence": evidence, "match_ratio": round(ratio, 3),
            "readback_via_ocr": readback_via_ocr, "text_present": text_present}
