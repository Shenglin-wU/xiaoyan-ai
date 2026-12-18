"""The one UI Automation read the P0f live session needs, and nothing else (repair, 2026-12-02).

The guard (sitecustomize.py) calls `restrict_comtypes` right after comtypes and comtypes.client
are imported. From then on:

  * the only object that can be created is CUIAutomation as IUIAutomation, on this computer, with
    no events and no dynamic dispatch - through comtypes.client.CreateObject or
    comtypes.CoCreateInstance alike; it comes back WRAPPED;
  * the wrapper (ReadOnlyAutomation) offers GetFocusedElement only. Before it asks, the window
    in front must belong to a process the session named as a target at that moment (the test
    Notepad); after, the element's own process id (read on the real element, a read) must too;
  * the element (ReadOnlyElement) offers GetCurrentPropertyValue for IsPassword only, and can be
    tested for being there (`element and ...`);
  * comtypes.client.GetModule gives the already generated UIAutomationClient wrapper only; it never
    generates or removes wrapper files (an ImportError stops the process instead of letting
    windows_uia_bridge clear and rebuild comtypes' cache);
  * any other attribute, method, interface or object stops the process.

The real COM pointers live only in closures here. Nothing in this file talks to Windows itself:
what it needs (the targets, the window in front, the stop) is handed in, so every rule is tested
offline with fake objects.
"""

from __future__ import annotations

import importlib
from typing import Any, Callable

import p0f_guard_rules as rules


def ReadOnlyAutomation(real: Any, *, stop: Callable[[str], None], targets: Callable[[], Any],
                       foreground_pid: Callable[[], int]) -> Any:
    """IUIAutomation, reduced to GetFocusedElement."""

    def get_focused_element():
        # The window in front first: no UI Automation call at all unless it is a target's.
        t = targets()
        if t is None:
            stop("uia:no_targets")
        if not t["input_pids"]:
            stop("uia:no_input_target")
        if int(foreground_pid() or 0) not in t["input_pids"]:
            stop("uia:uia_foreground_outside_the_targets")
        element = real.GetFocusedElement()
        if not element:
            return _empty()
        try:
            element_pid = int(element.GetCurrentPropertyValue(rules.UIA_PROCESSID) or 0)
        except Exception:  # noqa: BLE001 - a process that cannot be read is not a target's
            element_pid = 0
        why = rules.uia_focus_allowed(foreground_pid(), element_pid, targets())
        if why:
            stop("uia:" + why)
        return ReadOnlyElement(element, stop=stop)

    return _Reduced("IUIAutomation", {"GetFocusedElement": get_focused_element}, stop, present=bool(real))


def ReadOnlyElement(real: Any, *, stop: Callable[[str], None]) -> Any:
    """IUIAutomationElement, reduced to the IsPassword property."""

    def get_property(property_id, *rest):
        if rest or int(property_id) not in rules.UIA_PROPERTIES_ALLOWED:
            stop(f"uia:property_not_allowed:{property_id}")
        return real.GetCurrentPropertyValue(int(property_id))

    return _Reduced("IUIAutomationElement", {"GetCurrentPropertyValue": get_property}, stop, present=bool(real))


def _empty() -> Any:
    return None


class _Reduced:
    """Only the methods it was given; truthiness of the real object; anything else stops."""

    __slots__ = ("_kind", "_methods", "_stop", "_present")

    def __init__(self, kind: str, methods: dict, stop: Callable[[str], None], *, present: bool):
        object.__setattr__(self, "_kind", kind)
        object.__setattr__(self, "_methods", dict(methods))
        object.__setattr__(self, "_stop", stop)
        object.__setattr__(self, "_present", bool(present))

    def __getattr__(self, name: str):
        methods = object.__getattribute__(self, "_methods")
        if name in methods:
            return methods[name]
        object.__getattribute__(self, "_stop")(f"uia:{object.__getattribute__(self, '_kind')}.{name}")
        raise AttributeError(name)

    def __setattr__(self, name, value):
        object.__getattribute__(self, "_stop")(f"uia:set:{name}")

    def __bool__(self) -> bool:
        return object.__getattribute__(self, "_present")

    def __repr__(self) -> str:
        return f"<read-only {object.__getattribute__(self, '_kind')}>"


def _check_create(clsid, interface, *, machine=None, pserverinfo=None, dynamic=False, stop) -> None:
    if machine is not None or pserverinfo is not None:
        stop("uia:remote_object")
    if dynamic:
        stop("uia:dynamic_dispatch")
    if not rules.clsid_allowed(clsid):
        stop(f"uia:class_not_allowed:{rules.guid_text(clsid) or '?'}")
    iid = rules.guid_text(getattr(interface, "_iid_", "")) if interface is not None else ""
    if iid != rules.IID_IUIAUTOMATION:
        stop(f"uia:interface_not_allowed:{iid or 'none'}")


def restrict_comtypes(comtypes_mod: Any, client_mod: Any = None, *, stop: Callable[[str], None],
                      targets: Callable[[], Any], foreground_pid: Callable[[], int]) -> None:
    """Patch comtypes (and comtypes.client once given) so only the one read is possible."""
    real_co_create = getattr(comtypes_mod, "_p0f_real_CoCreateInstance", None) or comtypes_mod.CoCreateInstance
    comtypes_mod._p0f_real_CoCreateInstance = real_co_create

    def wrap(obj):
        return ReadOnlyAutomation(obj, stop=stop, targets=targets, foreground_pid=foreground_pid)

    def co_create_instance(clsid, interface=None, clsctx=None, punkouter=None):
        _check_create(clsid, interface, stop=stop)
        if punkouter is not None:
            stop("uia:aggregation")
        return wrap(real_co_create(clsid, interface=interface, clsctx=clsctx))

    def refused(name):
        def f(*_a, **_k):
            stop(f"uia:comtypes.{name}")
        f.__name__ = f"refused_{name}"
        return f

    comtypes_mod.CoCreateInstance = co_create_instance
    for name in ("CoCreateInstanceEx", "CoGetClassObject", "CoGetObject"):
        if hasattr(comtypes_mod, name):
            setattr(comtypes_mod, name, refused(name))
    if client_mod is None:
        return

    def create_object(progid, clsctx=None, machine=None, interface=None, dynamic=False, pServerInfo=None):
        clsid = getattr(progid, "_reg_clsid_", progid)
        _check_create(clsid, interface, machine=machine, pserverinfo=pServerInfo, dynamic=dynamic, stop=stop)
        return wrap(real_co_create(clsid, interface=interface, clsctx=clsctx))

    def get_module(tlib, *_a, **_k):
        name = str(getattr(tlib, "__name__", tlib) or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
        if name != "uiautomationcore.dll":
            stop(f"uia:GetModule:{name or '?'}")
        try:
            return importlib.import_module("comtypes.gen." + rules.UIA_WRAPPER_MODULE)
        except ImportError:
            stop("uia:wrapper_missing")   # never generated, never cleared here
            raise

    client_mod.CreateObject = create_object
    client_mod.GetModule = get_module
    for name in ("GetActiveObject", "CoGetObject", "GetEvents", "ShowEvents", "PumpEvents", "GetClassObject"):
        if hasattr(client_mod, name):
            setattr(client_mod, name, refused("client." + name))
    create_mod = getattr(client_mod, "_create", None)
    if create_mod is not None:
        create_mod.CreateObject = create_object
        for name in ("GetActiveObject", "CoGetObject"):
            if hasattr(create_mod, name):
                setattr(create_mod, name, refused("client._create." + name))
    generate = getattr(client_mod, "_generate", None)
    if generate is not None:
        for name in ("GetModule", "generate_module", "_create_module"):
            if hasattr(generate, name):
                setattr(generate, name, refused("client._generate." + name) if name != "GetModule" else get_module)
