"""The read-only live window diagnostic (tests/integration/window_readonly_diag) - its entry.

    selfcheck   offline. Under the guard in `dry` mode (every window call refused): imports
                what a run would import, builds nothing that talks to Windows, compares the
                project files a run exercises with the newest frozen manifest. Reads no window.
    grant       writes down ONE approval the owner gave, in their words (from a UTF-8 file).
                `--single`: the one-step mode (scenario A only; the owner has the window in
                front and hands off before it starts; the session waits for a quiet desktop
                itself and reads nothing until then).
    run         one approved session. Refuses without the guard in the approved mode, without
                an unused approval, or when the project's window code is not the frozen one.

Nothing here is started by itself: `run` needs an approval file that only `grant` writes,
and `grant` is run only after the owner has said the words.

    scripts\\window_readonly_diag_launch.ps1 -Mode dry
    scripts\\window_readonly_diag_launch.ps1 -Mode live -RunDir <folder>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# The implementation a run reads: the newest frozen one, P0f (the desktop tools may not get around
# the browser's checks). The runs of 2026-12-01 read P0d (acedf715) and the run of 2026-12-02
# read P0e (30cb1ba9); their records say so.
MANIFEST = ROOT / "docs" / "Xiaoyan_Browser_Target_Binding_P0f_Manifest_20261202.json"
FROZEN_AS = "P0f"
# The project files a run in `in_memory` mode exercises, and where the manifest pins them.
PINNED = {"app/browser/window_choice.py": "new_modules", "app/browser/window_identity.py": "new_modules",
          "app/desktop/worker.py": "other_changed", "app/desktop/drivers/windows_uia.py": "other_changed"}
ALSO_HASHED = ("app/browser/system_browser_discovery.py",)

SAY = {
    "arrange:A": "第 1 步（A）：請把一個瀏覽器視窗點到最前面。聽到兩聲之後請放開鍵盤和滑鼠。",
    "arrange:B": "下一步（B）：請換「另一個」瀏覽器視窗點到最前面（只開著一個就不用動）。聽到兩聲之後請放開。",
    "arrange:C": "下一步（C）：請點一下小言的對話面板，讓它在最前面。聽到兩聲之後請放開。",
    "arrange:D": "下一步（D）：請點一下檔案總管或任何不是瀏覽器、也不是小言的視窗。聽到兩聲之後請放開。",
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def pins() -> dict:
    """{file: {"sha256", "frozen", "same"}} for the project files a run exercises."""
    impl = json.loads(MANIFEST.read_text(encoding="utf-8"))["implementation"]
    out = {}
    for rel, where in PINNED.items():
        got, want = _sha(ROOT / rel), str(impl[where].get(rel) or "")
        out[rel] = {"sha256": got, "frozen": want, "same": got == want}
    for rel in ALSO_HASHED:
        out[rel] = {"sha256": _sha(ROOT / rel), "frozen": None, "same": None}
    return out


def guard_state(expected_mode: str) -> dict:
    """Is the outer guard in place, in the expected mode? Looking a function up is not a call."""
    import ctypes

    module = sys.modules.get("sitecustomize")
    info = getattr(module, "WINDIAG_GUARD", None) or {}
    refused = []
    for library in (ctypes.windll.user32, ctypes.WinDLL("user32")):
        for name in ("SendInput", "SetForegroundWindow", "PostMessageW", "SetCursorPos", "ShowWindow"):
            refused.append(getattr(getattr(library, name), "__name__", "").startswith("refused_"))
    title_refused = getattr(ctypes.WinDLL("user32").GetWindowTextW, "__name__", "").startswith("refused_")
    ok = bool(info) and info.get("mode") == expected_mode and all(refused) \
        and title_refused == (expected_mode != "in_memory")
    return {"ok": ok, "mode": info.get("mode"), "inputs_refused": all(refused), "titles_refused": title_refused}


def selfcheck() -> int:
    state = guard_state("dry")
    result: dict = {"guard": state, "pins": pins(), "imports": {}}
    if not state["ok"]:
        print(json.dumps({**result, "ok": False, "why": "run this under the guard in dry mode"}, ensure_ascii=False, indent=1))
        return 2
    from tests.integration import window_readonly_diag as diag

    for name in ("app.browser.window_choice", "app.browser.window_identity", "app.browser.system_browser_discovery",
                 "app.desktop.drivers.windows_uia", "app.desktop.worker"):
        __import__(name)
        result["imports"][name] = "imported, nothing called"
    result["rounds"] = list(diag.ROUNDS)
    result["ok"] = all(p["same"] is not False for p in result["pins"].values())
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 1


def grant(run_dir: Path, titles: str, rounds: str, words_file: Path, single: bool = False,
          presence: bool = False) -> int:
    from tests.integration import window_readonly_diag as diag

    diag.grant(run_dir, words_file.read_text(encoding="utf-8"), titles=titles, single=single, presence=presence,
               rounds=["P"] if presence else ["A"] if single else
               [r.strip().upper() for r in rounds.split(",") if r.strip()])
    print("approval written:", run_dir / "approval.json")
    return 0


def _signal(what: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    kind = what.split(":")[0]
    try:
        import winsound

        if kind == "arrange":
            winsound.Beep(880, 200)
        elif kind == "hands_off":
            winsound.Beep(880, 150)
            winsound.Beep(880, 150)
        elif kind == "done":
            winsound.Beep(660, 300)
        elif kind == "ready_check":
            winsound.Beep(880, 200)
        elif kind == "observing":
            pass                                        # no sound: nothing for a hand to react to
        else:
            winsound.Beep(330, 600)
    except Exception:  # noqa: BLE001 - no sound device: the lines below still say it
        pass
    line = {"arrange": SAY.get(what, what), "hands_off": "現在開始讀取：請不要碰鍵盤和滑鼠（約 7 秒）。",
            "done": "這一步讀完了。", "stopped": "已停止，不會再讀取任何東西。",
            "ready_check": "正在確認電腦沒有鍵盤滑鼠輸入（要連續安靜幾秒）。這段時間還不會讀取任何視窗。",
            "observing": "已確認安靜，開始讀取（約 5 秒）。",
            "not_ready": "電腦一直有輸入，沒有開始讀取。這次到此結束。"}.get(kind, what)
    print(f"[{stamp}] {line}", flush=True)


def run(run_dir: Path) -> int:
    from tests.integration import window_readonly_diag as diag

    run_dir = run_dir.resolve()
    try:
        approval = diag.take_approval(run_dir)
    except diag.Stop as stop:
        print("refused:", stop.reason)
        return 2
    titles = approval["titles"]
    state = guard_state(titles)
    pinned = pins()
    start = {"guard": state, "pins": pinned, "frozen_as": FROZEN_AS, "scope": approval["scope"]}
    (run_dir / "start.json").write_text(json.dumps(start, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    if not state["ok"]:
        print("refused: the outer guard is not in place in mode", titles)
        return 2
    if titles == "in_memory" and any(p["same"] is False for p in pinned.values()):
        print(f"refused: the project's window code is not the frozen {FROZEN_AS} implementation")
        return 2
    project_root = str(ROOT)
    if titles == "in_memory":
        from app import paths

        project_root = str(paths.PROJECT_ROOT)
    print(f"[{time.strftime('%H:%M:%S')}] 開始。這個程式只讀取視窗的中繼資料，不會操作任何東西。", flush=True)
    if approval["scope"] in diag.STEP_OF_SCOPE:
        record = diag.run_single(diag.Win32(), titles=titles, out_dir=run_dir, project_root=project_root,
                                 signal=_signal, step=diag.STEP_OF_SCOPE[approval["scope"]])
    else:
        record = diag.run_session(diag.Win32(), rounds=list(approval["rounds"]), titles=titles, out_dir=run_dir,
                                  project_root=project_root, signal=_signal)
    print(f"[{time.strftime('%H:%M:%S')}] 結束：{record.get('ended')} {json.dumps(record.get('stopped') or {}, ensure_ascii=False)}",
          flush=True)
    return 0 if record.get("ended") == "completed" else 3


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selfcheck")
    g = sub.add_parser("grant")
    g.add_argument("--run-dir", required=True, type=Path)
    g.add_argument("--titles", required=True, choices=("none", "in_memory"))
    g.add_argument("--rounds", default="")
    g.add_argument("--single", action="store_true")
    g.add_argument("--presence", action="store_true", help="the P0e presence step: step P only, titles in_memory")
    g.add_argument("--words-file", required=True, type=Path)
    r = sub.add_parser("run")
    r.add_argument("--run-dir", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "selfcheck":
        return selfcheck()
    if a.cmd == "grant":
        return grant(a.run_dir, a.titles, a.rounds, a.words_file, a.single, a.presence)
    return run(a.run_dir)


if __name__ == "__main__":
    raise SystemExit(main())
