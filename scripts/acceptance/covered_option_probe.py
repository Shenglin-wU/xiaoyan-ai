"""Read-only reproduction of the round-2 covered-option miss (2026-12-08). Nothing is clicked,
typed, scrolled or pressed. LIVE: it opens one Chrome window of its own (its own profile inside
the round folder) on the local test page - run only after the owner approves it, ONCE:

  set XIAOYAN_ACCEPTANCE_ROUND=round4_20261209
  .venv/Scripts/python -X utf8 scripts/acceptance/covered_option_probe.py 1.0

Why the first run (round3, 17:24) proved nothing about the cover: it asked Chrome for 「西瓜」
by name ONCE, as the very first question to a freshly opened Chrome, and found nothing - Chrome
builds its accessibility tree only after it is first asked (the round-2 harness read the page
up to 20 times until every target was there; this probe asked once and went on). 「蘋果」, asked
seconds later, was there. The cover cannot hide 西瓜 from the tree: round 2 read it with the
cover on the page.

So this probe:
  1. waits until every target can be found by name, recording each attempt (bounded);
  2. keeps the page's accessibility tree (names, kinds, RuntimeIds, boxes - local test page only);
  3. holds the cover back, finds 西瓜 and hit-tests it (it must read 「clear」), then shows the
     cover and asks again with the SAME element (its RuntimeId) - it must read 「covered」;
  4. records every raw hit-test answer (RuntimeId, name, kind, box) so a cached first answer
     shows, and the 「廣告」 layer's own RuntimeId when the tree lists it;
  5. records the coordinates: window, client area and page origin on screen, the window's DPI,
     this process's DPI awareness, and the page's own CSS boxes with devicePixelRatio, so the
     page's layout can be mapped onto what accessibility reports;
  6. judges the result with `judge()` - anything not seen is 「not measured」 with why.

The window is NOT maximized (the product maximizes the window it works in - that is why round
2's boxes were 38 / 30 px from round 3's: the same screen coordinates of a window in another
place). Whole run bounded by TIME_LIMIT_S; the folder is claimed so it runs once.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.acceptance import common  # noqa: E402

OUT = common.RUN_DIR / "probe"
TIME_LIMIT_S = 26.0              # 30 s in all with the window closing after
READABLE_WITHIN_S = 8.0          # how long to wait for Chrome's tree to hold every target
ASKS = 4                         # raw hit-test answers kept per look (the first, then three)
TARGETS = ("西瓜", "蘋果")        # the covered option, and one that is never covered
COVER_NAME = "廣告"
PAGE_TOLERANCE_PX = 2            # page layout mapped onto the screen: how far off still agrees


# ---- pure helpers (tested offline) ------------------------------------------------------

def predicted_screen_box(doc_box, css_box, dpr: float) -> list[int] | None:
    """Where the page's own CSS box should be on screen: the page document's top-left on screen
    plus the CSS box scaled by devicePixelRatio. None when either side is missing."""
    if not doc_box or not css_box or len(doc_box) != 4 or len(css_box) != 4:
        return None
    left, top = doc_box[0], doc_box[1]
    return [round(left + css_box[0] * dpr), round(top + css_box[1] * dpr),
            round(left + css_box[2] * dpr), round(top + css_box[3] * dpr)]


def box_error(a, b) -> int | None:
    if not a or not b:
        return None
    return max(abs(int(x) - int(y)) for x, y in zip(a, b))


def first_answer_differs(asks: list[dict]) -> bool:
    """Did the first raw hit-test answer differ from what the later ones settled on?"""
    keys = [tuple((c.get("rid"), c.get("name")) for c in a.get("chain", [])[:1]) for a in asks]
    return len(keys) >= 3 and keys[0] != keys[-1] and keys[-1] == keys[-2]


def judge(rec: dict) -> dict:
    """pass / fail / not_measured:<why> for each thing the probe is for. Pure."""
    out: dict = {}
    ready = rec.get("readable") or {}
    out["page_readable"] = "pass" if ready.get("all_found") else "not_measured:targets_never_found"
    out["first_contact_missed_targets"] = bool(ready.get("first_attempt_missed"))
    before = (rec.get("without_cover") or {}).get("西瓜") or {}
    after = (rec.get("with_cover") or {}).get("西瓜") or {}
    apple = (rec.get("with_cover") or {}).get("蘋果") or {}

    def state(look):
        return ((look.get("what_is_on_top") or {}).get("state"))

    if not before.get("found"):
        out["before_cover_clear"] = "not_measured:" + str(before.get("why") or "not_reached")
    else:
        out["before_cover_clear"] = "pass" if state(before) == "clear" else f"fail:{state(before)}"
    if not after.get("found"):
        out["covered_detected"] = "not_measured:" + str(after.get("why") or "not_reached")
    elif not after.get("cover_shown"):
        out["covered_detected"] = "not_measured:cover_not_shown"
    else:
        s = state(after)
        out["covered_detected"] = ("pass" if s == "covered" else
                                   "refused_not_known" if s == "unknown" else f"fail:{s}")
        out["covered_by"] = ((after.get("what_is_on_top") or {}).get("by") or {})
        out["interaction_check_refused"] = not (after.get("interaction_check") or {}).get("ok", False)
    if before.get("found") and after.get("found"):
        out["same_identity_across_cover"] = before.get("rid") == after.get("rid")
    if not apple.get("found"):
        out["uncovered_still_clear"] = "not_measured:" + str(apple.get("why") or "not_reached")
    else:
        out["uncovered_still_clear"] = "pass" if state(apple) == "clear" else f"fail:{state(apple)}"
    cover_rids = set(rec.get("cover_rids") or [])
    chain_rids = {c.get("rid") for a in after.get("asks", []) for c in a.get("chain", [])}
    out["cover_in_hit_chain"] = bool(cover_rids & chain_rids) if cover_rids else "not_measured:cover_not_in_tree"
    out["first_answer_differed"] = any(first_answer_differs(x.get("asks", []))
                                       for side in ("without_cover", "with_cover")
                                       for x in (rec.get(side) or {}).values() if isinstance(x, dict))
    errs = [v.get("error_px") for v in (rec.get("coordinates") or {}).get("page_vs_screen", {}).values()
            if isinstance(v, dict) and v.get("error_px") is not None]
    out["page_layout_maps_onto_screen"] = ("not_measured:no_geometry" if not errs else
                                           "pass" if max(errs) <= PAGE_TOLERANCE_PX else f"fail:max_{max(errs)}px")
    if rec.get("stopped"):
        out["stopped"] = rec["stopped"]
    return out


def refuse_used_folder(folder: Path) -> None:
    """A probe folder that already holds a result is evidence: never run into it again (the
    first probe, 2026-12-08 17:24, wrote probe_1_0.json and claimed nothing)."""
    used = sorted(p.name for p in Path(folder).glob("probe_*.json"))
    if used:
        raise SystemExit(f"refused: {folder} already holds {used} - a new run needs a new round folder")


# ---- the live run --------------------------------------------------------------------------

def _rect(handle) -> list[int]:
    from ctypes import wintypes

    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(wintypes.HWND(int(handle)), ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


def _coordinates(handle, doc_box) -> dict:
    from ctypes import wintypes

    u = ctypes.windll.user32
    pt = wintypes.POINT(0, 0)
    u.ClientToScreen(wintypes.HWND(int(handle)), ctypes.byref(pt))
    out = {"window_rect": _rect(handle), "client_origin": [pt.x, pt.y], "page_document_box": doc_box,
           "window_maximized": bool(u.IsZoomed(wintypes.HWND(int(handle))))}
    try:
        u.GetDpiForWindow.restype = wintypes.UINT
        out["window_dpi"] = int(u.GetDpiForWindow(wintypes.HWND(int(handle))))
    except Exception:  # noqa: BLE001
        out["window_dpi"] = None
    try:
        u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        out["this_process_dpi_awareness"] = int(u.GetAwarenessFromDpiAwarenessContext(
            u.GetThreadDpiAwarenessContext()))           # 0 unaware, 1 system, 2 per-monitor
    except Exception:  # noqa: BLE001
        out["this_process_dpi_awareness"] = None
    return out


def main(scale: float) -> dict:
    t0 = time.monotonic()

    def left() -> float:
        return TIME_LIMIT_S - (time.monotonic() - t0)

    common.ensure_isolated(OUT)
    refuse_used_folder(OUT)
    common.claim_run(OUT)
    os.environ["XIAOYAN_DATA_ROOT"] = str(common.ensure_isolated(OUT / "data"))
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    common.block_outbound_network()
    from scripts.acceptance import p1_checked_click_live as p1
    from app.browser import windows_uia_bridge as b
    from app.desktop import input_controller
    from comtypes.gen.UIAutomationClient import TreeScope_Descendants, tagPOINT  # type: ignore

    rec: dict = {"started": common.now(), "scale": scale, "code": common.code_fingerprint()["commit"]}
    page = p1.Page()
    # Set before the page loads, without waiting for it (page.set waits for the page to say
    # it applied the state - 6 s spent for nothing before the window is even open).
    page.state = {**page.state, "accept": {}, "shift": False, "rename": False, "dialog": False,
                  "cover": False, "epoch": page.state["epoch"] + 1}
    profile = OUT / f"chrome_profile_{str(scale).replace('.', '_')}"
    opened = p1._open_window(profile, page.url, scale, (0, 0, 1920, 1080))
    rec["window"] = opened
    try:
        if not opened.get("ok"):
            rec["stopped"] = "window_did_not_open"
            return rec
        handle = int(opened["handle"])
        iuia = b._uia()
        root = iuia.ElementFromHandle(handle)

        def find(name):
            cond = iuia.CreatePropertyCondition(30005, name)       # NameProperty
            for doc in b._page_documents(iuia, root):
                f = doc.FindAll(TreeScope_Descendants, cond)
                if f.Length:
                    return f.GetElement(0), f.Length
            return None, 0

        def node(el) -> dict:
            try:
                r = el.CurrentBoundingRectangle
                return {"name": str(el.CurrentName or "")[:40], "role": b._role_of(el),
                        "rid": b._runtime_id_of(el), "bounds": [r.left, r.top, r.right, r.bottom]}
            except Exception as exc:  # noqa: BLE001 - an element gone is recorded as gone
                return {"gone": type(exc).__name__}

        def chain_at(x, y) -> list[dict]:
            el = iuia.ElementFromPoint(tagPOINT(int(x), int(y)))
            walker = iuia.ControlViewWalker
            out = []
            for _ in range(5):
                if el is None:
                    break
                out.append(node(el))
                el = walker.GetParentElement(el)
            return out

        # 1. until Chrome's tree holds every target (it is built only after the first question)
        attempts, all_found, began = [], False, time.monotonic()
        while time.monotonic() - began < READABLE_WITHIN_S:
            found = {n: find(n)[1] for n in TARGETS}
            attempts.append({"t": round(time.monotonic() - t0, 2), "documents": len(b._page_documents(iuia, root)),
                             "found": found})
            if all(found.values()):
                all_found = True
                break
            time.sleep(0.4)
        rec["readable"] = {"all_found": all_found, "attempts": attempts,
                           "first_attempt_missed": bool(attempts) and not all(attempts[0]["found"].values())}
        if not all_found:
            rec["stopped"] = "targets_never_found"
            return rec

        # 2. the page's accessibility tree (local test page only)
        docs = b._page_documents(iuia, root)
        doc_box = node(docs[0]).get("bounds") if docs else None
        tree, walker = [], iuia.RawViewWalker

        def walk(el, depth):
            c = walker.GetFirstChildElement(el)
            while c is not None and len(tree) < 150 and depth < 12:
                n = node(c)
                try:
                    n.update({"depth": depth, "offscreen": bool(c.CurrentIsOffscreen),
                              "control": bool(c.CurrentIsControlElement)})
                except Exception:  # noqa: BLE001
                    pass
                tree.append(n)
                walk(c, depth + 1)
                c = walker.GetNextSiblingElement(c)
        if docs:
            walk(docs[0], 0)
        rec["tree_without_cover"] = tree

        def look(name, element=None, check=False) -> dict:
            el, count = (element, 1) if element is not None else find(name)
            if el is None:
                return {"found": False, "why": "not_found_by_name"}
            info = node(el)
            if "gone" in info:
                return {"found": False, "why": "element_gone:" + info["gone"]}
            bx = info["bounds"]
            x, y = (bx[0] + bx[2]) // 2, (bx[1] + bx[3]) // 2
            asks = []
            for i in range(ASKS):
                if i:
                    time.sleep(0.25)
                asks.append({"t": round(time.monotonic() - t0, 2), "chain": chain_at(x, y)})
            return {"found": True, "count_by_name": count, **info, "point": [x, y],
                    "window_at_point_is_test_window": int(input_controller.window_at(x, y) or 0) == handle,
                    "asks": asks, "what_is_on_top": b.what_is_on_top(handle, bx, name, element=el),
                    **({"interaction_check": b.interaction_check(iuia, el, handle, name)} if check else {})}

        # 3. without the cover, then with it - the same element both times
        rec["geometry_without_cover"] = dict(page.geom)
        before, kept = {}, {}
        for n in TARGETS:
            if left() < 8:
                rec["stopped"] = "time_limit"
                return rec
            el, _ = find(n)
            kept[n] = el
            before[n] = look(n, el) if el is not None else {"found": False, "why": "not_found_by_name"}
        rec["without_cover"] = before
        applied = page.set(accept={}, shift=False, rename=False, dialog=False, cover=True)
        rec["cover_applied"] = applied
        rec["geometry_with_cover"] = dict(page.geom)
        # The layer's own word and the element holding it, when the tree lists them.
        rec["cover_rids"] = []
        cover_el, _ = find(COVER_NAME)
        if cover_el is not None:
            rec["cover_node"] = node(cover_el)
            parent = iuia.ControlViewWalker.GetParentElement(cover_el)
            rec["cover_parent"] = node(parent) if parent is not None else None
            rec["cover_rids"] = [r for r in (rec["cover_node"].get("rid"),
                                             (rec["cover_parent"] or {}).get("rid")) if r]
        after = {}
        for n in TARGETS:
            if left() < 3:
                rec["stopped"] = "time_limit"
                break
            a = look(n, kept.get(n), check=True) if kept.get(n) is not None else look(n, check=True)
            a["cover_shown"] = bool((page.geom.get("rects") or {}).get("cover"))
            again, count = find(n)
            a["found_again_by_name"] = count
            a["same_rid_as_found_again"] = (node(again).get("rid") == a.get("rid")) if again is not None else None
            after[n] = a
        rec["with_cover"] = after

        # 5. coordinates: the page's own CSS boxes mapped onto the screen vs accessibility's boxes
        coords = _coordinates(handle, doc_box)
        g = rec["geometry_with_cover"] or {}
        dpr = float(g.get("dpr") or 1.0)
        page_vs_screen = {}
        for n in TARGETS:
            ui = (after.get(n) or {}).get("bounds")
            pred = predicted_screen_box(doc_box, (g.get("rects") or {}).get(n), dpr)
            page_vs_screen[n] = {"uia_screen_box": ui, "page_css_box": (g.get("rects") or {}).get(n),
                                 "predicted_screen_box": pred, "error_px": box_error(ui, pred)}
        coords["page_vs_screen"] = page_vs_screen
        coords["device_pixel_ratio"] = dpr
        rec["coordinates"] = coords
    finally:
        rec["close"] = p1._close_window(profile, opened.get("handle", "0")) if opened.get("ok") else {}
        rec["seconds"] = round(time.monotonic() - t0, 1)
        rec["verdict"] = judge(rec)
        rec["ended"] = common.now()
        common.write_json(OUT / f"probe_{str(scale).replace('.', '_')}.json", rec)
    return rec


if __name__ == "__main__":
    print(json.dumps(main(float(sys.argv[1]) if len(sys.argv) > 1 else 1.0), ensure_ascii=False,
                     indent=1, default=str)[:4000])
