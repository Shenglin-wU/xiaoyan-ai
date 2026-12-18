"""Generate offline KWS test fixtures with Windows SAPI (same trick as zh_hello.wav).

Produces two 16-bit PCM mono wavs under tests/fixtures/:
  - kws_xiaoyan.wav   — contains 「小言」 (should trigger the wake-word spotter)
  - kws_negative.wav  — no wake word          (should NOT trigger)

SAPI is real, offline, on every Windows box — no model download, no network. We drive
it via the .NET System.Speech assembly through PowerShell so it works without pywin32.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"

CASES = {
    "kws_xiaoyan.wav": "小言，幫我查一下天氣",
    "kws_negative.wav": "今天天氣很好，我們出去走走吧",
}

PS = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
# prefer a Chinese voice if installed; otherwise the default still pronounces it
foreach ($v in $s.GetInstalledVoices()) {{
  if ($v.VoiceInfo.Culture.Name -like 'zh*') {{ $s.SelectVoice($v.VoiceInfo.Name); break }}
}}
$s.Rate = -1
$s.SetOutputToWaveFile('{out}')
$s.Speak('{text}')
$s.Dispose()
"""


def main() -> int:
    FIX.mkdir(parents=True, exist_ok=True)
    for fname, text in CASES.items():
        out = FIX / fname
        script = PS.format(out=str(out).replace("\\", "\\\\"), text=text)
        print(f"generating {out.name}: 「{text}」")
        subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)
        print("  ->", out, out.stat().st_size, "bytes" if out.is_file() else "MISSING")
    print("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
