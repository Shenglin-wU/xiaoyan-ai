"""按「檢查更新」只告訴你版本號，按下去也不會自己更新。

Two things behind that report.

launch_installer takes a `silent` flag and NOTHING ever passed it, so 「立即更新」
downloaded the file, verified it, and then handed over an installer wizard to click
through. That is not updating; it is asking twice. The installer was always ready
for this: it is a per-user install (PrivilegesRequired=lowest, under LocalAppData)
so there is no UAC prompt, and its [Run] entry for an update restarts the new build
itself with no skipifsilent on it.

And when there is nothing to install, 「目前已是最新版本 0.1.30」 reads as 「it told me
the version」 rather than 「it checked」. Same words, different job: say a check
happened and what it was checked against.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.orb import updater


@pytest.fixture()
def fake_installer(tmp_path):
    exe = tmp_path / "XiaoyanAI-Setup.exe"
    exe.write_bytes(b"MZ")
    return exe


def _args(monkeypatch, exe, **kw):
    seen = {}

    class _Popen:
        def __init__(self, args, **kwargs):
            seen["args"] = list(args)

    monkeypatch.setattr(updater.subprocess, "Popen", _Popen)
    result = updater.launch_installer(exe, **kw)
    assert result["ok"] and result["launched"]
    return seen["args"]


def test_the_owner_is_not_asked_a_second_time(monkeypatch, fake_installer):
    args = _args(monkeypatch, fake_installer)
    assert "/VERYSILENT" in args, "pressing 立即更新 IS the approval"
    assert "/SUPPRESSMSGBOXES" in args, "nothing may sit waiting behind a hidden window"
    assert "/NORESTART" in args, "an update to a chat assistant never reboots the machine"


def test_it_still_closes_the_old_build_and_flags_the_update(monkeypatch, fake_installer):
    args = _args(monkeypatch, fake_installer)
    assert "/CLOSEAPPLICATIONS" in args
    assert "/XIAOYANUPDATE=1" in args, "this is what makes the installer restart the new build"


def test_the_wizard_is_still_available_on_purpose(monkeypatch, fake_installer):
    args = _args(monkeypatch, fake_installer, silent=False)
    assert "/VERYSILENT" not in args


def test_a_missing_installer_is_reported_not_launched(tmp_path):
    assert updater.launch_installer(tmp_path / "nope.exe")["reason"] == "installer_not_found"


def test_the_download_path_installs_silently_too():
    import inspect

    src = inspect.getsource(updater.download_and_launch)
    assert "silent=silent" in src, "the flag has to reach the launcher to do anything"
    assert inspect.signature(updater.download_and_launch).parameters["silent"].default is True


def test_the_orb_says_what_actually_happens():
    """The old text promised an installer window that no longer opens."""
    import inspect

    from app.orb import app as orb

    src = inspect.getsource(orb.Orb._handle_update_download_result)
    assert "安裝程式已開啟" not in src
    assert "正在安裝" in src

    checked = inspect.getsource(orb.Orb._handle_update_check_result)
    assert "已經向官網確認過了" in checked, "a check must read as a check, not as a version report"


class TestTheUpdateWindowHasAButton:
    """檢查更新後跳出視窗，但沒有可以按的東西。

    The update window was drawn at a fixed 360x230. `pack` hands out space in
    packing order, and the button row was packed LAST -- so once the message
    wrapped past the available height (a 77-character release note does it),
    the row was laid out with 1px of height and never mapped. The check worked,
    the download worked, the window opened, and the only control that starts an
    update was off the bottom edge.

    The window is now sized from its own content, and the buttons are packed
    before the message so they are never the thing that gets squeezed out.
    """

    NOTES_THAT_BROKE_IT = (
        "小言 AI Windows 0.1.31：修好對話框放大鈕（按了看起來沒反應、也縮不回來）。"
        "放大會依你這台螢幕的可用範圍調整，面板也可以自己拖邊框改大小。"
    )

    @staticmethod
    def _build(notes, *, content_sized):
        """Rebuild the dialog's geometry exactly as `_prompt_update` does."""
        tk = pytest.importorskip("tkinter")
        try:
            root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - headless CI
            pytest.skip(f"no display: {exc}")
        root.withdraw()
        dlg = tk.Toplevel(root)
        dlg.overrideredirect(True)
        width = 360
        screen_h = dlg.winfo_screenheight()
        dlg.geometry(f"{width}x230+40+40")
        inner = tk.Frame(dlg)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        bar = tk.Frame(inner)
        bar.pack(fill="x")
        # The orb in the title bar is 26px tall and sets the bar's height; leaving it
        # out of the reproduction moves the whole message up and hides the bug.
        tk.Canvas(bar, width=26, height=26, highlightthickness=0).pack(
            side="left", padx=(10, 6), pady=6)
        tk.Label(bar, text="小言有新版",
                 font=("Microsoft JhengHei", 11, "bold")).pack(side="left", pady=6)
        message = "新版本 0.1.31（你目前是 0.1.30）。"
        message += chr(10) + "下載後會驗證 SHA256。"
        message += chr(10) + "目前是 SHA256 驗證更新。"
        if notes:
            message += chr(10) * 2 + notes[:120]
        if content_sized:
            btns = tk.Frame(inner)
            btns.pack(side="bottom", fill="x", padx=16, pady=14)
            body = tk.Label(inner, text=message, justify="left", wraplength=width - 48,
                            font=("Microsoft JhengHei", 10))
            body.pack(anchor="w", padx=18, pady=(14, 6), fill="both", expand=True)
        else:
            body = tk.Label(inner, text=message, justify="left", wraplength=width - 48,
                            font=("Microsoft JhengHei", 10))
            body.pack(anchor="w", padx=18, pady=(14, 6), fill="x")
            btns = tk.Frame(inner)
            btns.pack(side="bottom", fill="x", padx=16, pady=14)
        go = tk.Button(btns, text="立即更新", padx=16, pady=6,
                       font=("Microsoft JhengHei", 10, "bold"))
        go.pack(side="right")
        tk.Button(btns, text="稍後再說", padx=14, pady=6,
                  font=("Microsoft JhengHei", 10)).pack(side="right", padx=(0, 10))
        if content_sized:
            dlg.update_idletasks()
            wanted = (bar.winfo_reqheight() + body.winfo_reqheight()
                      + btns.winfo_reqheight() + 44)
            height = max(200, min(wanted, int(screen_h * 0.8)))
            dlg.geometry(f"{width}x{height}+40+40")
        dlg.update_idletasks()
        dlg.update()
        measured = {
            "visible": bool(go.winfo_ismapped()),
            "bottom": go.winfo_rooty() - dlg.winfo_rooty() + go.winfo_height(),
            "window": dlg.winfo_height(),
        }
        root.destroy()
        return measured

    def test_the_old_fixed_height_lost_the_button(self):
        """The reported bug, reproduced: this is what the user was looking at."""
        old = self._build(self.NOTES_THAT_BROKE_IT, content_sized=False)
        assert not old["visible"] or old["bottom"] > old["window"], (
            "if this passes the bug never existed: "
            f"button bottom {old['bottom']} inside a {old['window']}px window")

    def test_a_long_release_note_cannot_hide_the_update_button(self):
        now = self._build(self.NOTES_THAT_BROKE_IT, content_sized=True)
        assert now["visible"]
        assert now["bottom"] <= now["window"]

    def test_a_note_long_enough_to_be_absurd_still_leaves_the_button(self):
        now = self._build(self.NOTES_THAT_BROKE_IT * 3, content_sized=True)
        assert now["visible"]
        assert now["bottom"] <= now["window"]

    def test_no_note_at_all_still_looks_like_a_window(self):
        now = self._build("", content_sized=True)
        assert now["visible"]
        assert now["window"] >= 200


def test_published_release_notes_stay_short_enough_for_installed_builds():
    """Every copy already installed draws the update window at a fixed height.

    They will never receive the content-sizing fix except by updating, and the
    button that starts that update is the thing a long note pushes off. So the
    feed itself keeps notes short.
    """
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "sync_web_release_manifest.py"
    spec = importlib.util.spec_from_file_location("_sync_manifest", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    long_note = "小言 AI Windows 0.1.31：" + "修好了一個很長很長的問題，" * 6
    manifest = module.build_manifest(notes=long_note)
    assert len(manifest["notes"]) <= module.MAX_NOTE_CHARS
    assert manifest["notes"].endswith("…")

    short = "修好對話框放大鈕，面板可以拖邊框。"
    assert module.build_manifest(notes=short)["notes"] == short
