"""How loud the speakers are right now (Windows Core Audio peak meter, ctypes only).

小言's voice is played by a separate process, so the orb had no way to know how
loud it was and drew speech as a fixed pulse. The default output endpoint's
IAudioMeterInformation reports the real peak of whatever is being played, which
while 小言 speaks is 小言's voice; when 小言 is silent, sound is music or a video,
which the microphone hears too. Sampled on its own thread (COM is initialised
there and nowhere else): ~30 Hz while speaking, ~7 Hz otherwise. Anything missing -> level 0.0 and
``available`` False; the caller keeps a gentle animation, never a fake level.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
import uuid
from ctypes import wintypes

_CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
_IID_METER = "{C02216F6-8C67-4B5B-9D00-D008E73E0064}"
_CLSCTX_ALL = 0x17
_E_RENDER, _E_MULTIMEDIA = 0, 1
_REFRESH_S = 5.0          # re-bind the default device (headphones plugged in, etc.)
_SAMPLE_S = 0.03


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text: str) -> "_GUID":
        u = uuid.UUID(text)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        for i, b in enumerate(u.bytes[8:]):
            g.Data4[i] = b
        return g


def _method(ptr: ctypes.c_void_p, index: int, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])


def _release(ptr) -> None:
    if ptr:
        try:
            _method(ptr, 2)(ptr)
        except Exception:  # noqa: BLE001
            pass


class _Meter:
    """COM objects for one thread. Methods return None on any failure."""

    def __init__(self):
        self._device = None
        self._meter = None
        self._bound_at = 0.0

    def _bind(self) -> bool:
        self.close()
        ole = ctypes.windll.ole32
        enum = ctypes.c_void_p()
        hr = ole.CoCreateInstance(ctypes.byref(_GUID.of(_CLSID_ENUMERATOR)), None, _CLSCTX_ALL,
                                  ctypes.byref(_GUID.of(_IID_ENUMERATOR)), ctypes.byref(enum))
        if hr != 0 or not enum:
            return False
        try:
            device = ctypes.c_void_p()
            get_default = _method(enum, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
            if get_default(enum, _E_RENDER, _E_MULTIMEDIA, ctypes.byref(device)) != 0 or not device:
                return False
            meter = ctypes.c_void_p()
            activate = _method(device, 3, ctypes.POINTER(_GUID), wintypes.DWORD, ctypes.c_void_p,
                               ctypes.POINTER(ctypes.c_void_p))
            if activate(device, ctypes.byref(_GUID.of(_IID_METER)), _CLSCTX_ALL, None,
                        ctypes.byref(meter)) != 0 or not meter:
                _release(device)
                return False
            self._device, self._meter = device, meter
            self._bound_at = time.monotonic()
            return True
        finally:
            _release(enum)

    def peak(self) -> float | None:
        if self._meter is None or time.monotonic() - self._bound_at > _REFRESH_S:
            if not self._bind():
                return None
        value = ctypes.c_float()
        get_peak = _method(self._meter, 3, ctypes.POINTER(ctypes.c_float))
        if get_peak(self._meter, ctypes.byref(value)) != 0:
            self.close()
            return None
        return max(0.0, min(1.0, float(value.value)))

    def close(self) -> None:
        _release(self._meter)
        _release(self._device)
        self._meter = self._device = None


def to_level(peak: float) -> float:
    """Speech peaks sit around 0.1-0.5 at normal volume; spread them over 0..1."""
    if peak <= 0.005:
        return 0.0
    return max(0.0, min(1.0, (peak ** 0.6) * 1.6))


EXTERNAL_LOUD = 0.04          # peak above this, while 小言 is silent = someone else's sound
_IDLE_SAMPLE_S = 0.15


class OutputLevel:
    """Background sampler.

    ``watch(own_voice)`` gives it a predicate that is true while the sound coming
    out is 小言's own voice. Then ``level`` follows that voice at ~30 Hz, and when
    小言 is silent the speakers are still sampled slowly: sound then is music or a
    video, and ``external_sound_recent()`` says so (the microphone hears it too).
    """

    def __init__(self):
        self.level = 0.0
        self.available = sys.platform == "win32"
        self._wanted = lambda: False
        self.last_external_sound = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def watch(self, wanted) -> None:
        self._wanted = wanted
        if self.available and self._thread is None:
            self._thread = threading.Thread(target=self._run, name="orb-output-level", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def external_sound_recent(self, within_s: float = 2.0) -> bool:
        return self.available and time.monotonic() - self.last_external_sound <= within_s

    def _run(self) -> None:
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0)   # COINIT_MULTITHREADED
        except Exception:  # noqa: BLE001
            self.available = False
            return
        meter = _Meter()
        failures = 0
        try:
            while not self._stop.is_set():
                own_voice = bool(self._wanted())
                try:
                    peak = meter.peak()
                except Exception:  # noqa: BLE001
                    peak = None
                if peak is None:
                    failures += 1
                    self.level = 0.0
                    if failures >= 5:
                        self.available = False
                        return
                    self._stop.wait(1.0)
                    continue
                failures = 0
                if own_voice:
                    self.level = to_level(peak)
                    self._stop.wait(_SAMPLE_S)
                    continue
                self.level = 0.0
                if peak >= EXTERNAL_LOUD:
                    self.last_external_sound = time.monotonic()
                self._stop.wait(_IDLE_SAMPLE_S)
        finally:
            meter.close()
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
