"""Processes and ports on this computer, through the Windows API directly.

Used to find 小言's own processes (to stop them before an update, or to clear an old
service that holds the port) without starting PowerShell or WMI. Standard library only:
the installer copies this file out and runs it with the Python an older install already
has, before any of the new files are in place.
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

_WIN = sys.platform == "win32"

if _WIN:
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _iphlp = ctypes.WinDLL("iphlpapi")

    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.TerminateProcess.restype = wintypes.BOOL
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    _ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    _iphlp.GetExtendedTcpTable.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG,
        ctypes.c_int, wintypes.ULONG]
    _iphlp.GetExtendedTcpTable.restype = wintypes.DWORD

_TH32CS_SNAPPROCESS = 0x2
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED = 0x1000
_SYNCHRONIZE = 0x00100000
_ProcessCommandLineInformation = 60
_TCP_TABLE_OWNER_PID_LISTENER = 3
_AF_INET = 2


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
    ]


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT),
                ("Buffer", ctypes.c_void_p)]


def snapshot() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, executable name) for every process this user can see."""
    if not _WIN:
        return {}
    snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE:
        return {}
    out: dict[int, tuple[int, str]] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        first = _k32.Process32FirstW
        nxt = _k32.Process32NextW
        first.argtypes = nxt.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        first.restype = nxt.restype = wintypes.BOOL
        ok = first(snap, ctypes.byref(entry))
        while ok:
            out[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile)
            ok = nxt(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return out


def command_line(pid: int) -> str:
    """The command line a process was started with ('' when it cannot be read)."""
    if not _WIN or pid <= 0:
        return ""
    handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.ULONG(0)
        _ntdll.NtQueryInformationProcess(handle, _ProcessCommandLineInformation, None, 0, ctypes.byref(size))
        if not size.value:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        status = _ntdll.NtQueryInformationProcess(
            handle, _ProcessCommandLineInformation, buf, size.value, ctypes.byref(size))
        if status != 0:
            return ""
        us = _UNICODE_STRING.from_buffer(buf)
        if not us.Buffer or not us.Length:
            return ""
        return ctypes.wstring_at(us.Buffer, us.Length // 2)
    finally:
        _k32.CloseHandle(handle)


def creation_time(pid: int) -> float:
    """When a process started, as seconds since the epoch (0.0 when it cannot be read).
    With the pid it names one process: a pid can be reused, a start time cannot."""
    if not _WIN or pid <= 0:
        return 0.0
    handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return 0.0
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        fn = _k32.GetProcessTimes
        fn.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        fn.restype = wintypes.BOOL
        if not fn(handle, *(ctypes.byref(t) for t in times)):
            return 0.0
        ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return ticks / 1e7 - 11644473600.0 if ticks else 0.0
    finally:
        _k32.CloseHandle(handle)


def image_path(pid: int) -> str:
    """The full path of a process's program ('' when it cannot be read)."""
    if not _WIN or pid <= 0:
        return ""
    handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        fn = _k32.QueryFullProcessImageNameW
        fn.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        fn.restype = wintypes.BOOL
        return buf.value if fn(handle, 0, buf, ctypes.byref(size)) else ""
    finally:
        _k32.CloseHandle(handle)


def listening_pid(port: int) -> int:
    """The process listening on a local TCP port (IPv4), or 0."""
    if not _WIN:
        return 0
    size = wintypes.DWORD(0)
    _iphlp.GetExtendedTcpTable(None, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_LISTENER, 0)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value + 512)
        size = wintypes.DWORD(len(buf))
        if _iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, _AF_INET,
                                      _TCP_TABLE_OWNER_PID_LISTENER, 0) == 0:
            break
    else:
        return 0
    count = ctypes.c_uint32.from_buffer(buf).value
    row = ctypes.c_uint32 * 6          # state, local addr, local port, remote addr, remote port, pid
    for i in range(count):
        r = row.from_buffer(buf, 4 + i * ctypes.sizeof(row))
        local_port = ((r[2] & 0xFF) << 8) | ((r[2] >> 8) & 0xFF)
        if local_port == port:
            return int(r[5])
    return 0


def descendants(pid: int, table: dict[int, tuple[int, str]] | None = None) -> list[int]:
    table = snapshot() if table is None else table
    kids: dict[int, list[int]] = {}
    for child, (parent, _name) in table.items():
        if child != parent:
            kids.setdefault(parent, []).append(child)
    out, todo = [], [pid]
    while todo:
        cur = todo.pop()
        for child in kids.get(cur, []):
            if child not in out and child != pid:
                out.append(child)
                todo.append(child)
    return out


def terminate(pid: int, wait_ms: int = 3000) -> bool:
    if not _WIN or pid <= 0 or pid == os.getpid():
        return False
    handle = _k32.OpenProcess(_PROCESS_TERMINATE | _SYNCHRONIZE, False, pid)
    if not handle:
        return False
    try:
        ok = bool(_k32.TerminateProcess(handle, 1))
        if ok and wait_ms:
            _k32.WaitForSingleObject(handle, wait_ms)
        return ok
    finally:
        _k32.CloseHandle(handle)


def terminate_tree(pid: int) -> list[int]:
    """End a process and everything it started, children first."""
    table = snapshot()
    ended = []
    for child in reversed(descendants(pid, table)):
        if terminate(child, 1500):
            ended.append(child)
    if terminate(pid):
        ended.append(pid)
    return ended
