"""The default playback device's volume and mute, through Windows Core Audio.

Uses comtypes, already a dependency (UI Automation needs it). pycaw would do the
same and is not installed; the few interfaces needed are declared here. Methods
are listed in vtable order up to the last one called - the order is the contract.
comtypes pointers Release themselves when collected, so none is released by hand:
doing both released the endpoint twice and crashed the process on exit.
default_output only reads; set_output changes mute/volume and reads it back.
"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, HRESULT, Structure, c_float, c_ushort, c_void_p
from ctypes.wintypes import BOOL, DWORD, LPWSTR, UINT
from typing import Any

import comtypes
from comtypes import CLSCTX_ALL, COMMETHOD, GUID, IUnknown

_CLSID_ENUMERATOR = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_PKEY_FRIENDLY_NAME = (GUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14)
_VT_LPWSTR = 31
_E_NOTFOUND = -2147023728  # 0x80070490: no default endpoint


class PROPERTYKEY(Structure):
    _fields_ = [("fmtid", GUID), ("pid", DWORD)]


class PROPVARIANT(Structure):
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort),
                ("ptr", c_void_p), ("pad", c_void_p)]


class IAudioEndpointVolume(IUnknown):
    _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
    _methods_ = [
        COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], c_void_p, "p")),
        COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], c_void_p, "p")),
        COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(UINT), "n")),
        COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float, "db"), (["in"], POINTER(GUID), "ctx")),
        COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float, "lvl"), (["in"], POINTER(GUID), "ctx")),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float), "db")),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float), "lvl")),
        COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], UINT, "ch"), (["in"], c_float, "db"), (["in"], POINTER(GUID), "ctx")),
        COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], UINT, "ch"), (["in"], c_float, "lvl"), (["in"], POINTER(GUID), "ctx")),
        COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], UINT, "ch"), (["out"], POINTER(c_float), "db")),
        COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], UINT, "ch"), (["out"], POINTER(c_float), "lvl")),
        COMMETHOD([], HRESULT, "SetMute", (["in"], BOOL, "mute"), (["in"], POINTER(GUID), "ctx")),
        COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL), "mute")),
    ]


class IPropertyStore(IUnknown):
    _iid_ = GUID("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(DWORD), "n")),
        COMMETHOD([], HRESULT, "GetAt", (["in"], DWORD, "i"), (["out"], POINTER(PROPERTYKEY), "key")),
        COMMETHOD([], HRESULT, "GetValue", (["in"], POINTER(PROPERTYKEY), "key"), (["out"], POINTER(PROPVARIANT), "v")),
    ]


class IMMDevice(IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [
        COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], DWORD, "ctx"),
                  (["in"], c_void_p, "params"), (["out"], POINTER(c_void_p), "out")),
        COMMETHOD([], HRESULT, "OpenPropertyStore", (["in"], DWORD, "access"),
                  (["out"], POINTER(POINTER(IPropertyStore)), "store")),
        COMMETHOD([], HRESULT, "GetId", (["out"], POINTER(LPWSTR), "id")),
        COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(DWORD), "state")),
    ]


class IMMDeviceEnumerator(IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [
        COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], DWORD, "flow"), (["in"], DWORD, "mask"),
                  (["out"], POINTER(c_void_p), "coll")),
        COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], DWORD, "flow"), (["in"], DWORD, "role"),
                  (["out"], POINTER(POINTER(IMMDevice)), "dev")),
    ]


def _endpoint(flow: int, role: int):
    """(device, IAudioEndpointVolume) for a default device, or (None, None)."""
    try:
        comtypes.CoInitialize()
    except OSError:
        pass  # this thread is already initialised, in whichever apartment
    enumerator = comtypes.CoCreateInstance(_CLSID_ENUMERATOR, IMMDeviceEnumerator, CLSCTX_ALL)
    try:
        device = enumerator.GetDefaultAudioEndpoint(flow, role)
    except comtypes.COMError as exc:
        if exc.hresult == _E_NOTFOUND:
            return None, None
        raise
    raw = device.Activate(ctypes.byref(IAudioEndpointVolume._iid_), CLSCTX_ALL, None)
    return device, ctypes.cast(raw, POINTER(IAudioEndpointVolume))


def _device_name(device) -> str:
    store = device.OpenPropertyStore(0)  # STGM_READ
    value = store.GetValue(ctypes.byref(PROPERTYKEY(*_PKEY_FRIENDLY_NAME)))
    try:
        return ctypes.wstring_at(value.ptr) if value.vt == _VT_LPWSTR and value.ptr else ""
    finally:
        ctypes.oledll.ole32.PropVariantClear(ctypes.byref(value))


# (EDataFlow, ERole). 「麥克風沒聲音」 was answered by unmuting the speakers: only the
# playback device could be read, so the one reading there was taken for the answer.
_KINDS = {"speaker": (0, 1), "microphone": (1, 0)}  # eRender/eMultimedia, eCapture/eConsole


def _read(kind: str) -> dict[str, Any]:
    device, volume = _endpoint(*_KINDS[kind])
    if device is None:
        return {"available": True, "device": "", "volume_percent": None, "muted": None}
    level = volume.GetMasterVolumeLevelScalar()
    muted = bool(volume.GetMute())
    return {"available": True, "device": _device_name(device),
            "volume_percent": round(level * 100), "muted": muted}


def default_output() -> dict[str, Any]:
    """{available, device, volume_percent, muted} for the default playback device."""
    return _read("speaker")


def default_input() -> dict[str, Any]:
    """The same for the default recording device (the microphone)."""
    return _read("microphone")


def set_output(*, muted: bool | None = None, volume_percent: int | None = None,
               kind: str = "speaker") -> dict[str, Any]:
    """Change mute and/or volume on a default device, then read it back.

    The read-back is the result: 「unmuted」 is reported only when the device says so.
    """
    kind = kind if kind in _KINDS else "speaker"
    device, volume = _endpoint(*_KINDS[kind])
    if device is None:
        return {"ok": False, "reason": f"no_default_{kind}_device"}
    if volume_percent is not None:
        volume.SetMasterVolumeLevelScalar(max(0, min(100, int(volume_percent))) / 100.0, None)
    if muted is not None:
        volume.SetMute(bool(muted), None)
    after = _read(kind)
    matched = ((muted is None or after["muted"] == bool(muted))
               and (volume_percent is None
                    or abs((after["volume_percent"] or 0) - max(0, min(100, int(volume_percent)))) <= 1))
    return {"ok": matched, "after": after}
