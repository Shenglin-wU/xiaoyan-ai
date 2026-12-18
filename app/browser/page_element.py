"""One reading of a web-page control: what it is called, what kind it is, and which one it is.

Every place that asks 「is this the same control?」 reads an element through here.

The bridge reports a control's name as `name`; the perception hub passed it on as `label`
only. Four functions that decided whether an old ref still meant the same control read
`name`, got "" for every control, and so compared kind and place alone: a 「儲存」 replaced
in the same spot by a 「刪除」 was 「the same control」, and the ref meant for 儲存 was moved
onto 刪除 (UIA completeness audit, 2026-11-28). Their tests passed because the test
elements carried `name` and the real ones did not.

Identity, in order of strength:
  1. the UIA RuntimeId - the browser's own number for one accessibility node, kept while
     the node lives (measured in Chrome, 2026-11-28: the same through re-reads, it follows a
     node that moves, and a node put in another's place gets a new one);
  2. kind + name + AutomationId, all three the same.
A place on the screen is never an identity by itself: it may only confirm one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

SLACK_PX = 6


def name_of(element: dict) -> str:
    """The control's name, spaces collapsed. `name` (the bridge) or `label` (the hub)."""
    name = element.get("name")
    if name is None or (str(name) == "" and element.get("label")):
        name = element.get("label")
    return " ".join(str(name or "").split())


def role_of(element: dict) -> str:
    return str(element.get("role") or "").strip().lower()


def automation_id_of(element: dict) -> str:
    return str(element.get("automation_id") or "").strip()


def runtime_id_of(element: dict) -> str:
    return str(element.get("runtime_id") or "").strip()


def bounds_of(element: dict) -> Optional[tuple[int, int, int, int]]:
    b = element.get("bounds")
    if isinstance(b, (list, tuple)) and len(b) == 4:
        try:
            return tuple(int(v) for v in b)  # type: ignore[return-value]
        except (TypeError, ValueError):
            return None
    return None


@dataclass(frozen=True)
class Identity:
    role: str
    name: str
    automation_id: str
    runtime_id: str
    bounds: Optional[tuple[int, int, int, int]]

    @property
    def nameable(self) -> bool:
        """Something other than kind and place says which control this is."""
        return bool(self.runtime_id or self.name or self.automation_id)


def identity(element: dict) -> Identity:
    return Identity(role_of(element), name_of(element), automation_id_of(element),
                    runtime_id_of(element), bounds_of(element))


def near(a, b, slack: int = SLACK_PX) -> bool:
    if a is None or b is None:
        return False
    return all(abs(int(x) - int(y)) <= slack for x, y in zip(a, b))


def same_description(was: Identity, now: Identity) -> bool:
    return (was.role, was.name, was.automation_id) == (now.role, now.name, now.automation_id)


def same_control(was: Identity, now: Identity) -> bool:
    """Proven to be the same control: the same RuntimeId, and the same kind, name and
    AutomationId. Without a RuntimeId on both sides this cannot be proven here."""
    return bool(was.runtime_id and now.runtime_id and was.runtime_id == now.runtime_id
                and same_description(was, now))


def same_in_place(was: Identity, now: Identity) -> bool:
    """The same description in the same place (used only to compare whole pages)."""
    if not same_description(was, now):
        return False
    if was.runtime_id and now.runtime_id and was.runtime_id != now.runtime_id:
        return False
    if (was.bounds is None) != (now.bounds is None):
        return False
    return was.bounds is None or near(was.bounds, now.bounds)


def canonical(element: dict) -> dict[str, Any]:
    """The element with `name` and `label` both set to its name."""
    name = name_of(element)
    return {**element, "name": name, "label": name}
