"""What is playing, in which app - and switching the song there.

「我播放的 youtube 的音樂 但是他沒有切 youtube 的音樂…他應該要知道是 youtube 播音樂
還是本機播音樂 還是哪個軟體播音樂」. 「換一首」 pressed the Windows 「next track」
media key and said 「已經幫你切到下一首」, but the YouTube video in Chrome reported
next as unavailable, so nothing changed.

Windows keeps one media session per playing app (the panel beside the volume
flyout): which app, the title, whether it is playing, and whether it can skip.
This reads those sessions and skips inside the app that is actually playing,
then reads the title again - a song is only 「changed」 when the title changed.

The Windows Runtime API is reached through PowerShell (no extra Python package).
Everything here fails soft: None / {"sent": False} when it cannot tell.
"""
from __future__ import annotations

import json
import subprocess
import sys

_BROWSERS = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox",
             "brave.exe": "Brave", "opera.exe": "Opera", "vivaldi.exe": "Vivaldi"}
_APPS = (("spotify", "Spotify"), ("zunemusic", "媒體播放器"), ("windowsmediaplayer", "Windows Media Player"),
         ("vlc", "VLC"), ("kkbox", "KKBOX"), ("applemusic", "Apple Music"), ("itunes", "iTunes"),
         ("foobar", "foobar2000"), ("potplayer", "PotPlayer"), ("netease", "網易雲音樂"))

_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) {
  $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$props = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties]
function Describe($s) {
  $p = Await ($s.TryGetMediaPropertiesAsync()) $props
  $i = $s.GetPlaybackInfo()
  @{app = $s.SourceAppUserModelId; title = $p.Title; artist = $p.Artist; status = "$($i.PlaybackStatus)";
    can_next = [bool]$i.Controls.IsNextEnabled; can_previous = [bool]$i.Controls.IsPreviousEnabled }
}
$mode = $args[0]
if ($mode -eq 'list') {
  $out = @(); foreach ($s in $mgr.GetSessions()) { $out += Describe $s }
  ConvertTo-Json -Compress -InputObject @($out)
  exit 0
}
$want = $args[1]
$target = $null
foreach ($s in $mgr.GetSessions()) { if ($s.SourceAppUserModelId -eq $want) { $target = $s; break } }
if ($null -eq $target) { ConvertTo-Json -Compress -InputObject @{sent = $false; reason = 'session_gone'}; exit 0 }
$before = Describe $target
if ($mode -eq 'next') { $ok = Await ($target.TrySkipNextAsync()) ([bool]) }
else { $ok = Await ($target.TrySkipPreviousAsync()) ([bool]) }
$after = $before
for ($n = 0; $n -lt 8; $n++) {
  Start-Sleep -Milliseconds 400
  $after = Describe $target
  if ($after.title -ne $before.title) { break }
}
ConvertTo-Json -Compress -InputObject @{sent = [bool]$ok; before = $before.title; after = $after.title}
"""


def _run(*args: str, timeout: float = 8.0):
    if sys.platform != "win32":
        return None
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-Command", "& {" + _PS + "}", *args],
            capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        text = proc.stdout.decode("utf-8", errors="replace").strip()
        return json.loads(text) if text else None
    except Exception:  # noqa: BLE001 - no media sessions is an answer, not a crash
        return None


def sessions() -> list[dict] | None:
    """Every media session Windows knows about, or None when it cannot be read."""
    data = _run("list")
    if data is None:
        return None
    if isinstance(data, dict):
        data = [data]
    return [d for d in data if isinstance(d, dict)]


def now_playing(found: list[dict] | None = None) -> dict | None:
    """The session that is playing (the first one), else None."""
    found = sessions() if found is None else found
    for s in found or []:
        if str(s.get("status") or "").lower() == "playing":
            return s
    return None


def is_browser(session: dict) -> bool:
    return str(session.get("app") or "").lower() in _BROWSERS


def app_label(session: dict) -> str:
    app = str(session.get("app") or "")
    if app.lower() in _BROWSERS:
        return _BROWSERS[app.lower()]
    low = app.lower().replace(" ", "").replace(".", "")
    for key, label in _APPS:
        if key in low:
            return label
    name = app.split("!")[0].split("\\")[-1]
    return name[:-4] if name.lower().endswith(".exe") else (name or "播放器")


def skip(session: dict, direction: str = "next") -> dict:
    """Skip inside that app. {sent, changed, before, after}."""
    data = _run("next" if direction == "next" else "previous", str(session.get("app") or ""),
                timeout=12.0)
    if not isinstance(data, dict):
        return {"sent": False, "changed": False, "reason": "unavailable"}
    before, after = str(data.get("before") or ""), str(data.get("after") or "")
    return {"sent": bool(data.get("sent")), "changed": bool(after) and after != before,
            "before": before, "after": after, "reason": data.get("reason", "")}
