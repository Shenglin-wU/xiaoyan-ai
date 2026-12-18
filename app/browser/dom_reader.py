"""DOM reader (通用 Agent 核心 §二/§三) — read the web page's DOM SKELETON (url / title /
input / select / option / textarea / button / contenteditable / role=textbox / aria-label
/ placeholder) over CDP via the cdp_connector. This is the FIRST perception layer for
in-page tasks, above UIA/Vision, so 小言 reads the page structure, not just the screen.

Honest: when no debuggable Chrome / Playwright is available it returns
{available: False, reason: "no_cdp"|...} and perception falls through to UIA → Vision.
No fabricated elements. Site-agnostic — it returns generic operable elements, not a
per-site selector.
"""

from __future__ import annotations

from typing import Any

# JS evaluated in the page: tag each operable element + return the skeleton.
DOM_SKELETON_JS = r"""
() => {
  const sel = 'input,select,textarea,button,a[href],[role=textbox],[role=button],'
    + '[role=combobox],[role=listbox],[contenteditable=true],[aria-label],label';
  const nodes = Array.from(document.querySelectorAll(sel)).slice(0, 600);
  const out = []; let i = 0;
  for (const e of nodes) {
    const r = e.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    e.setAttribute('data-xiaoyan-dom', String(i));
    const tag = e.tagName.toLowerCase();
    const txt = (e.getAttribute('aria-label') || e.placeholder
      || e.getAttribute('title') || (tag === 'select' ? '' : (e.value || ''))
      || e.innerText || '').trim();
    out.push({
      ref: 'dom:' + i, tag: tag,
      role: (e.getAttribute('role') || tag),
      type: (e.getAttribute('type') || ''),
      label: txt.slice(0, 140),
      contenteditable: e.getAttribute('contenteditable') === 'true',
      bounds: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)]
    });
    i++;
  }
  const s = (window.getSelection && window.getSelection().toString()) || '';
  return { url: location.href, title: document.title, elements: out, selected_text_length: s.length };
}
"""


def available() -> bool:
    from app.browser import cdp_connector
    return cdp_connector.available()


def _read_all_frames(page) -> dict[str, Any]:
    """Read the skeleton from EVERY frame (many sites — 實價登錄, banking, gov — put the
    real form in an iframe). Tokens are frame-qualified (dom:<frame>:<i>) so actions
    address the right frame."""
    elements: list[dict] = []
    for fi, frame in enumerate(page.frames):
        try:
            data = frame.evaluate(DOM_SKELETON_JS)
        except Exception:  # noqa: BLE001 — cross-origin / detached frame
            continue
        for e in data.get("elements", []) or []:
            local = (e.get("ref") or "dom:0").split(":")[-1]
            e["ref"] = f"dom:{fi}:{local}"
            e["frame"] = fi
            elements.append(e)
    try:
        sel_len = len((page.evaluate(
            "() => (window.getSelection && window.getSelection().toString()) || ''")) or "")
    except Exception:  # noqa: BLE001
        sel_len = 0
    return {"url": page.url, "title": _safe_title(page), "elements": elements,
            "selected_text_length": sel_len}


def _safe_title(page) -> str:
    try:
        return page.title()
    except Exception:  # noqa: BLE001
        return ""


def read(handle: str = "", *, goal: str = "") -> dict[str, Any]:
    """Return {available, source, elements, url, title, selected_text_length, reason}."""
    from app.browser import cdp_connector
    r = cdp_connector.with_page(_read_all_frames)
    if not r["available"]:
        return {"available": False, "source": "dom", "elements": [],
                "reason": r.get("reason", "no_cdp")}
    data = r.get("result") or {}
    out = []
    for e in data.get("elements", []) or []:
        b = e.get("bounds")
        out.append({"ref": e.get("ref"), "role": e.get("role", ""),
                    "label": e.get("label", ""), "tag": e.get("tag", ""),
                    "type": e.get("type", ""), "contenteditable": bool(e.get("contenteditable")),
                    "frame": e.get("frame", 0),
                    # DOM bounds are viewport coordinates, not absolute screen pixels.
                    # Never hand them to the mouse layer as-is; DOM refs are actionable
                    # via dom_action_executor, while UIA/Vision supply screen points.
                    "bounds": b, "clickable_point": None,
                    "coordinate_space": "viewport", "source": "dom"})
    return {"available": bool(out), "source": "dom", "elements": out,
            "url": data.get("url", ""), "title": data.get("title", ""),
            "selected_text_length": int(data.get("selected_text_length", 0) or 0),
            "reason": "" if out else "dom_empty"}
