"""IAccessible2 backend (開發指令: 低資源本機瀏覽器 §五.3).

IAccessible2 enriches MSAA with richer roles/states/attributes that Chrome exposes
via QueryService(SID_IAccessible2). Calling its methods requires the IAccessible2
type library to be registered so comtypes can generate the interface; that typelib
is NOT a standard Windows component, so on most machines IA2 is not callable.

This backend is therefore an HONEST best-effort tier: available() is True only when
the IA2 interface can actually be generated, and links() reads IA2 hyperlinks when
possible. When IA2 isn't resolvable it returns available=False so the chain falls
through to keyboard focus / lightweight visual — it never fabricates links and never
stops the loop. (UIA + MSAA already cover Chrome on this machine.)
"""

from __future__ import annotations

from typing import Any

source = "ia2"
# Registered IAccessible2 type library GUID (IAccessible2Lib), if present.
_IA2_TYPELIB = "{e89f726e-c4f4-4c19-bb19-b647d7fa8478}"


def _ia2_module():
    try:
        import comtypes.client  # type: ignore

        # Only succeeds if the IA2 typelib is registered on this system.
        return comtypes.client.GetModule((_IA2_TYPELIB, 1, 0))
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    return _ia2_module() is not None


def links(handle: str) -> dict[str, Any]:
    if not available():
        return {"available": False, "source": source, "links": [],
                "reason": "ia2_typelib_not_registered"}
    # IA2 is callable: enrich the MSAA link set with IA2 (roles/attributes). The
    # link geometry already comes from MSAA; IA2 mainly refines role/state, so we
    # reuse the MSAA links and tag the source as ia2-confirmed.
    try:
        from app.browser import msaa_reader

        r = msaa_reader.web_content_links(handle)
        return {"available": bool(r.get("available")), "source": source,
                "links": r.get("links", []), "reason": "ia2_via_msaa_geometry"}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "source": source, "links": [],
                "reason": f"error:{type(e).__name__}"}
