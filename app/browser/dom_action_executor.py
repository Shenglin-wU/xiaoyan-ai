"""DOM action executor (通用 Agent 核心 §三) — act on the real DOM over CDP: click / fill /
select / focus / press / read-selected-text, addressing elements by the per-read
`data-xiaoyan-dom` token (set by dom_reader). Site-agnostic; no fixed selectors. Every
action returns {success, reason} and never raises; the caller pairs it with verification.
"""

from __future__ import annotations

from typing import Any

from app.browser import cdp_connector


def _parse(ref: str):
    """ref 'dom:<frame>:<i>' (or legacy 'dom:<i>') -> (frame_index, css_selector)."""
    parts = (ref or "").split(":")
    if len(parts) >= 3:
        frame_i, local = int(parts[1]), parts[2]
    else:
        frame_i, local = 0, parts[-1]
    return frame_i, f'[data-xiaoyan-dom="{local}"]'


def _frame(p, frame_i: int):
    frames = p.frames
    return frames[frame_i] if 0 <= frame_i < len(frames) else p.main_frame


def _wrap(r: dict, ok_value: Any = True) -> dict[str, Any]:
    if not r.get("available"):
        return {"success": False, "reason": r.get("reason", "no_cdp")}
    return {"success": True, "result": r.get("result", ok_value)}


def click(ref: str, *, timeout: int = 3000) -> dict[str, Any]:
    fi, sel = _parse(ref)
    return _wrap(cdp_connector.with_page(
        lambda p: (_frame(p, fi).click(sel, timeout=timeout) or True)))


def fill(ref: str, text: str, *, timeout: int = 3000) -> dict[str, Any]:
    fi, sel = _parse(ref)
    return _wrap(cdp_connector.with_page(
        lambda p: (_frame(p, fi).fill(sel, text, timeout=timeout) or True)))


def type_text(ref: str, text: str, *, timeout: int = 3000) -> dict[str, Any]:
    fi, sel = _parse(ref)
    def _do(p):
        f = _frame(p, fi)
        f.focus(sel, timeout=timeout)
        f.type(sel, text, timeout=timeout)
        return True
    return _wrap(cdp_connector.with_page(_do))


def select_option(ref: str, value: str, *, timeout: int = 3000) -> dict[str, Any]:
    fi, sel = _parse(ref)
    def _do(p):
        f = _frame(p, fi)
        try:
            f.select_option(sel, label=value, timeout=timeout)
        except Exception:  # noqa: BLE001
            f.select_option(sel, value=value, timeout=timeout)
        return True
    return _wrap(cdp_connector.with_page(_do))


def focus(ref: str, *, timeout: int = 3000) -> dict[str, Any]:
    fi, sel = _parse(ref)
    return _wrap(cdp_connector.with_page(lambda p: (_frame(p, fi).focus(sel, timeout=timeout) or True)))


def press(ref: str, key: str, *, timeout: int = 3000) -> dict[str, Any]:
    fi, sel = _parse(ref)
    return _wrap(cdp_connector.with_page(lambda p: (_frame(p, fi).press(sel, key, timeout=timeout) or True)))


def get_selected_text() -> dict[str, Any]:
    return _wrap(cdp_connector.with_page(
        lambda p: p.evaluate("() => (window.getSelection && window.getSelection().toString()) || ''")))


def read_value(ref: str) -> dict[str, Any]:
    """Read the current text/value of an element (for paste readback verification)."""
    fi, sel = _parse(ref)
    js = ("(s) => { const e = document.querySelector(s); if (!e) return ''; "
          "return (e.value !== undefined && e.value !== null) ? e.value : (e.innerText || ''); }")
    return _wrap(cdp_connector.with_page(lambda p: _frame(p, fi).evaluate(js, sel)))
