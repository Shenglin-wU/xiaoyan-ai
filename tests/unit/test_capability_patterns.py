from __future__ import annotations

from app.agent import ai_tool_router as R
from app.agent import capability_patterns as P


def test_capability_patterns_cover_router_capabilities():
    for cap in (R.IMAGE, R.MUSIC, R.VIDEO, R.SLIDES, R.PDF, R.DOCUMENT,
                R.CODE, R.DATA, R.SPEECH, R.TRANSLATE):
        assert cap in P.CAPABILITY_SIGNALS
        assert P.CAPABILITY_SIGNALS[cap]


def test_pdf_signals_are_shared_data():
    assert P.PDF_SIGNALS is P.CAPABILITY_SIGNALS[R.PDF]
    assert "存成 pdf" in P.PDF_SIGNALS
