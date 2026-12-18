"""意見回饋 (owner, 2026-10-15: 「我需要用戶可以回饋」).

What a member writes goes to the website under their own account: it lands in the
staff support inbox (where it can be answered - the answer shows on the website's
客服 page) and is mailed to the developer. Problem reports stay separate: they are
anonymous diagnostics, which cannot be answered.
"""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Callable

from app.orb import auth

_BG, _BAR, _INK, _SUB, _OK, _ERR = "#0E1726", "#12203A", "#E7EEF8", "#8AA0C0", "#7AE1FF", "#FF9A8A"
MAX_CHARS = 4000


def _app_version() -> str:
    try:
        from app import RELEASE_VERSION

        return str(RELEASE_VERSION)
    except Exception:  # noqa: BLE001
        return ""


class FeedbackDialog(tk.Toplevel):
    def __init__(self, master, *, send: Callable[[str, str], dict] | None = None):
        super().__init__(master)
        self.title("意見回饋")
        self.geometry("480x420")
        self.minsize(420, 380)
        self.attributes("-topmost", True)
        self.configure(bg=_BG)
        self.transient(master)
        self._master = master
        self._send_fn = send or auth.send_feedback
        self._sending = False
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.after(60, self._focus_text)

    # -- layout --
    def _build(self) -> None:
        top = tk.Frame(self, bg=_BAR, height=52)
        top.pack(fill="x")
        tk.Label(top, text="意見回饋", bg=_BAR, fg=_OK,
                 font=("Microsoft JhengHei", 14, "bold")).pack(side="left", padx=20, pady=14)
        tk.Button(top, text="×", command=self.destroy, bg=_BAR, fg=_SUB, bd=0,
                  activebackground=_BAR, activeforeground=_INK, cursor="hand2",
                  font=("Segoe UI", 14)).pack(side="right", padx=14)
        tk.Label(self, text="想讓小言更好用？建議、想要的新功能、哪裡用得不順，都可以寫在這裡。"
                            "會用你登入的帳號送給開發團隊，回覆會出現在官網的「客服」頁。",
                 bg=_BG, fg=_SUB, justify="left", anchor="w", wraplength=430,
                 font=("Microsoft JhengHei", 10)).pack(fill="x", padx=22, pady=(14, 8))
        self.text = tk.Text(self, height=9, bg=_BAR, fg=_INK, bd=0, relief="flat", wrap="char",
                            insertbackground=_OK, font=("Microsoft JhengHei", 11),
                            padx=10, pady=8)
        self.text.pack(fill="both", expand=True, padx=22)
        self.text.bind("<Button-3>", self._menu)
        row = tk.Frame(self, bg=_BG)
        row.pack(fill="x", padx=22, pady=12)
        self.status = tk.Label(row, text="", bg=_BG, fg=_SUB, anchor="w", justify="left",
                               wraplength=260, font=("Microsoft JhengHei", 9))
        self.status.pack(side="left", fill="x", expand=True)
        self.send_button = tk.Button(row, text="送出", command=self.submit, bg="#1E6FE0",
                                     fg="white", bd=0, padx=18, pady=6, cursor="hand2",
                                     activebackground="#1659B8", activeforeground="white",
                                     font=("Microsoft JhengHei", 10, "bold"))
        self.send_button.pack(side="right")
        tk.Button(row, text="取消", command=self.destroy, bg=_BAR, fg=_INK, bd=0, padx=14, pady=6,
                  cursor="hand2", activebackground=_BAR, activeforeground=_OK,
                  font=("Microsoft JhengHei", 10)).pack(side="right", padx=(0, 8))

    def _focus_text(self) -> None:
        try:
            self.focus_force()
            self.text.focus_set()
        except tk.TclError:
            pass

    def _menu(self, event):
        """Right-click cut / copy / paste / select all, like the chat box."""
        has_sel = bool(self.text.tag_ranges("sel"))
        try:
            has_clip = bool(self.text.clipboard_get())
        except tk.TclError:
            has_clip = False
        m = tk.Menu(self, tearoff=0)
        state = "normal" if has_sel else "disabled"
        m.add_command(label="剪下", state=state, command=lambda: self.text.event_generate("<<Cut>>"))
        m.add_command(label="複製", state=state, command=lambda: self.text.event_generate("<<Copy>>"))
        m.add_command(label="貼上", state="normal" if has_clip else "disabled",
                      command=lambda: self.text.event_generate("<<Paste>>"))
        m.add_separator()
        m.add_command(label="全選", command=lambda: self.text.tag_add("sel", "1.0", "end-1c"))
        self.text.focus_set()
        m.tk_popup(event.x_root, event.y_root)
        return "break"

    # -- sending --
    def _say(self, text: str, color: str = _SUB) -> None:
        self.status.configure(text=text, fg=color)

    def submit(self) -> None:
        if self._sending:
            return
        body = self.text.get("1.0", "end").strip()
        if not body:
            self._say("先寫下你的回饋再送出。", _ERR)
            return
        if len(body) > MAX_CHARS:
            self._say(f"回饋太長了（{len(body)} 字），請精簡到 {MAX_CHARS} 字以內。", _ERR)
            return
        self._sending = True
        self.send_button.configure(state="disabled")
        self._say("正在送出…")
        self._result = None
        threading.Thread(target=self._send_worker, args=(body,), daemon=True).start()
        self.after(100, self._poll)

    def _send_worker(self, body: str) -> None:
        # The answer is left for the Tk thread to pick up (_poll): Tk is not called
        # from this thread at all.
        try:
            self._result = self._send_fn(body, _app_version())
        except Exception:  # noqa: BLE001 - never let a worker kill the dialog silently
            self._result = {"ok": False, "message": "送出時發生錯誤，請稍後再試。"}

    def _poll(self) -> None:
        try:
            if not self.winfo_exists():
                return
            if self._result is None:
                self.after(100, self._poll)
                return
            self._done(self._result)
        except tk.TclError:
            pass              # closed while sending

    def _done(self, result: dict) -> None:
        self._sending = False
        if result.get("ok"):
            self.text.configure(state="disabled")
            self._say("已收到，謝謝你的回饋！", _OK)
            self.after(1600, self.destroy)
            return
        self.send_button.configure(state="normal")
        self._say(result.get("message") or "送不出去，請稍後再試。", _ERR)
