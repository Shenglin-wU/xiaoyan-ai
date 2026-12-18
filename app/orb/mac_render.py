"""對話球在 macOS 的渲染後端。

Windows 用 Win32 UpdateLayeredWindow 做 per-pixel alpha 的發光球;macOS 沒有這個 API。
這裡改用「透明 Tk 視窗 + 一個 Label 顯示 PIL RGBA 影像」——macOS Tk 會把 Label 的
systemTransparent 背景與 PNG 的 alpha 合成到桌面上,達到同樣的去背發光效果。

視窗層級的淡化(背景/穿透模式)用 `-alpha`。真正的滑鼠穿透 macOS Tk 無直接對應,
穿透模式在 Mac 以更淡的 alpha 呈現(誠實:不宣稱能點穿)。需在真 Mac 上驗證。
"""
from __future__ import annotations

import tkinter as tk


class MacOrbRender:
    def __init__(self, orb: tk.Tk):
        self.orb = orb
        self._photo = None                 # 保留參考,否則 Tk 影像會被 GC 掉變空白
        self.transparent = False
        bg = "black"
        try:
            orb.wm_attributes("-transparent", True)
            orb.configure(bg="systemTransparent")
            bg = "systemTransparent"
            self.transparent = True
        except Exception:  # noqa: BLE001 — 舊版/非預期 → 退回不透明,球仍看得到
            try:
                orb.configure(bg=bg)
            except Exception:  # noqa: BLE001
                pass
        self.label = tk.Label(orb, bd=0, highlightthickness=0, bg=bg)
        self.label.pack(fill="both", expand=True)

    def to_photo(self, pil_image):
        """PIL RGBA → Tk 影像(必須在主執行緒呼叫)。"""
        from PIL import ImageTk

        return ImageTk.PhotoImage(pil_image)

    def show(self, photo) -> None:
        """把一張已轉好的 Tk 影像貼到球上。"""
        if photo is None:
            return
        self._photo = photo                # 持有參考
        try:
            self.label.configure(image=photo)
        except Exception:  # noqa: BLE001 — 視窗關閉中
            pass

    def set_alpha(self, alpha_0_255: int) -> None:
        try:
            self.orb.wm_attributes("-alpha", max(0.05, min(1.0, alpha_0_255 / 255.0)))
        except Exception:  # noqa: BLE001
            pass

    def bind_drag(self, handlers: dict) -> None:
        """球本體的拖曳/選單事件綁在 Label 上(Label 蓋住視窗,事件先到它)。
        handlers: {'<ButtonPress-1>': fn, ...}"""
        for seq, fn in handlers.items():
            try:
                self.label.bind(seq, fn)
            except Exception:  # noqa: BLE001
                pass
