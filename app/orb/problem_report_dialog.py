"""Tk consent dialog for privacy-minimized problem reports."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from app.orb import auth
from app.runtime import problem_reporting


CATEGORIES = {
    "安裝問題": "install",
    "登入問題": "login",
    "語音辨識": "stt",
    "語音播放": "tts",
    "任務執行": "task",
    "更新問題": "update",
    "異常關閉": "crash",
    "其他問題": "other",
}


class ProblemReportDialog(tk.Toplevel):
    def __init__(self, master, *, queued_report: dict[str, Any] | None = None,
                 crash: bool = False, on_result: Callable[[str], None] | None = None):
        super().__init__(master)
        self.title("回報問題")
        self.geometry("520x620")
        self.minsize(480, 560)
        self.attributes("-topmost", True)
        self.configure(bg="#0E1726")
        self.transient(master)
        self._queued = queued_report
        self._report: dict[str, Any] | None = None
        self._on_result = on_result
        self._master = master
        self._sending = False
        self._preparing = False
        self._category = tk.StringVar(value="異常關閉" if crash else "其他問題")
        self._consent = tk.BooleanVar(value=False)
        self._build()
        if queued_report:
            self._report = {key: value for key, value in queued_report.items() if key != "_queue_path"}
            self._render_preview()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.after(60, self.focus_force)

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _later(self, fn: Callable[[], None]) -> None:
        """Run fn on the Tk thread, and only while this dialog is still open.

        Worker threads used self.after(...): once the owner had closed the dialog
        that raised TclError, and a finished upload was never acknowledged."""
        def run():
            if not self._alive():
                return
            try:
                fn()
            except tk.TclError:
                pass              # closed between the check and the update

        try:
            self._master.after(0, run)
        except (tk.TclError, RuntimeError):
            pass

    def _label(self, text: str, *, color: str = "#8AA0C0", size: int = 10, bold: bool = False):
        label = tk.Label(self, text=text, bg="#0E1726", fg=color, justify="left",
                         anchor="w", wraplength=470,
                         font=("Microsoft JhengHei", size, "bold" if bold else "normal"))
        label.pack(fill="x", padx=22)
        return label

    def _build(self) -> None:
        top = tk.Frame(self, bg="#12203A", height=52)
        top.pack(fill="x")
        tk.Label(top, text="回報問題", bg="#12203A", fg="#7AE1FF",
                 font=("Microsoft JhengHei", 14, "bold")).pack(side="left", padx=20, pady=14)
        tk.Button(top, text="×", command=self.destroy, bg="#12203A", fg="#8AA0C0",
                  bd=0, font=("Segoe UI", 15), cursor="hand2").pack(side="right", padx=14)
        self._label(
            "小言會先產生可預覽的匿名診斷資料，送出前需要你明確同意。"
            "資料會在本機二次清理，不包含對話內容、Email、Token、Cookie、API key 或完整本機路徑。",
            color="#B8C8DD", size=10,
        )

        if not self._queued:
            self._label("問題類型", size=9, bold=True).pack_configure(pady=(14, 4))
            combo = ttk.Combobox(self, values=list(CATEGORIES), textvariable=self._category,
                                 state="readonly", font=("Microsoft JhengHei", 10))
            combo.pack(fill="x", padx=22)
            combo.bind("<<ComboboxSelected>>", lambda _event: self._invalidate_preview())
            self._label("補充說明，請不要輸入 Email、密碼、Token 或私人內容", size=9, bold=True).pack_configure(pady=(14, 4))
            self.description = tk.Text(self, height=5, bg="#12203A", fg="#E7EEF8",
                                       insertbackground="#7AE1FF", bd=0, wrap="word",
                                       font=("Microsoft JhengHei", 10))
            self.description.pack(fill="x", padx=22)
            self.description.bind("<KeyRelease>", lambda _event: self._invalidate_preview())
            tk.Button(self, text="產生並預覽診斷資料", command=self._prepare,
                      bg="#203554", fg="#DCEAFF", bd=0, cursor="hand2",
                      font=("Microsoft JhengHei", 10, "bold")).pack(fill="x", padx=22, pady=(12, 8), ipady=7)
        else:
            self._label(
                "這份回報先前因網路問題留在本機。請重新預覽並同意後再送出。",
                color="#FFD38A", bold=True,
            ).pack_configure(pady=(14, 8))

        self.preview = tk.Text(self, height=13, bg="#0A1423", fg="#C7D8EE", bd=0,
                               wrap="word", font=("Microsoft JhengHei", 9), state="disabled")
        self.preview.pack(fill="both", expand=True, padx=22, pady=(2, 8))
        self.consent = tk.Checkbutton(
            self, text="我已檢查預覽內容，並同意送出這份匿名診斷資料",
            variable=self._consent, command=self._sync_send_button,
            bg="#0E1726", fg="#E7EEF8", selectcolor="#12203A",
            activebackground="#0E1726", activeforeground="#FFFFFF",
            font=("Microsoft JhengHei", 10), anchor="w", state="disabled",
        )
        self.consent.pack(fill="x", padx=20, pady=(2, 6))
        self.status = self._label("", color="#FFD38A", size=9)
        self.send_button = tk.Button(self, text="送出回報", command=self._send,
                                     bg="#1E6FE0", fg="#FFFFFF", bd=0,
                                     disabledforeground="#65748A", cursor="hand2",
                                     font=("Microsoft JhengHei", 11, "bold"), state="disabled")
        self.send_button.pack(fill="x", padx=22, pady=(8, 18), ipady=9)

    def _invalidate_preview(self) -> None:
        self._report = None
        self._consent.set(False)
        self.consent.configure(state="disabled")
        self._sync_send_button()

    def _prepare(self) -> None:
        if self._preparing:
            return
        self.status.configure(text="正在產生匿名診斷資料...")
        self._preparing = True
        description = self.description.get("1.0", "end").strip()
        category = CATEGORIES.get(self._category.get(), "other")
        crash = self._category.get() == "異常關閉"
        threading.Thread(
            target=self._prepare_worker, args=(category, description, crash), daemon=True
        ).start()

    def _prepare_worker(self, category: str, description: str, crash: bool) -> None:
        try:
            report = problem_reporting.prepare_report(category, description, crash=crash)
            self._later(lambda: self._finish_prepare(report, ""))
        except Exception as exc:  # noqa: BLE001
            reason = type(exc).__name__
            self._later(lambda: self._finish_prepare(None, reason))

    def _finish_prepare(self, report: dict[str, Any] | None, error: str) -> None:
        self._preparing = False
        if not report:
            self.status.configure(text=f"無法產生診斷資料：{error or 'unknown_error'}")
            return
        self._report = report
        self._render_preview()
        self.status.configure(text="請確認預覽內容後再勾選同意。")

    def _render_preview(self) -> None:
        if not self._report:
            return
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", problem_reporting.preview_text(self._report))
        self.preview.configure(state="disabled")
        self.consent.configure(state="normal")
        self._consent.set(False)
        self._sync_send_button()

    def _sync_send_button(self) -> None:
        enabled = bool(self._report and self._consent.get() and not self._sending)
        self.send_button.configure(state="normal" if enabled else "disabled")

    def _send(self) -> None:
        if not self._report or not self._consent.get() or self._sending:
            return
        if not auth.stored_token():
            messagebox.showinfo("請先登入", "回報問題需要先登入小言帳號。", parent=self)
            return
        self._sending = True
        self.status.configure(text="正在送出回報...")
        self._sync_send_button()
        threading.Thread(target=self._send_worker, daemon=True).start()

    def _send_worker(self) -> None:
        try:
            result = problem_reporting.upload_report(self._report or {}, token=auth.stored_token())
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "retryable": True, "reason": type(exc).__name__}
        # What the upload means for the queue is settled here, whether or not the
        # dialog is still open: a sent report leaves the queue, an unsent one joins it.
        try:
            if result.get("ok"):
                if self._queued:
                    problem_reporting.delete_queued(self._queued)
            elif result.get("retryable") and not self._queued:
                problem_reporting.queue_report(self._report or {},
                                               reason=result.get("reason", "offline"))
        except Exception:  # noqa: BLE001
            pass
        if result.get("ok") and self._on_result:
            message = f"問題回報已送出，回報 ID：{result.get('report_id', '')}"
            on_result = self._on_result
            try:
                self._master.after(0, lambda: on_result(message))
            except (tk.TclError, RuntimeError):
                pass
        self._later(lambda: self._finish_send(result))

    def _finish_send(self, result: dict[str, Any]) -> None:
        self._sending = False
        if result.get("ok"):
            message = f"問題回報已送出，回報 ID：{result.get('report_id', '')}"
            messagebox.showinfo("回報完成", message, parent=self)
            self.destroy()
            return
        if result.get("retryable"):
            message = "目前網路或官網暫時不可用，回報已先留在本機。恢復連線後小言會再次詢問是否送出。"
        else:
            message = "回報送出失敗：" + str(result.get("reason") or "unknown_error")
        self.status.configure(text=message)
        self._sync_send_button()
