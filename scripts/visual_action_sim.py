"""An isolated, offline desktop for the visual-action pipeline (M10-B, owner 2026-11-24:
「Do not conduct live desktop tests while the owner is using the computer. Use offline tests
first.」).

Nothing here touches the owner's screen, mouse or keyboard:
  - web pages are rendered in a HEADLESS Chromium (Playwright, no window), read by a page
    script that lists what UI Automation would expose (role, name, box, value, password) and
    the visible text lines (standing in for OCR), and acted on with the page's own mouse and
    keyboard events;
  - File Explorer and Notepad are simulated over real files in a scratch folder: a folder
    window lists its files and its address, a double click opens a Notepad window over the
    file, typing changes its buffer (title gets the unsaved 「*」), Ctrl+S writes the file to
    disk (a file never saved opens a Save As dialog instead).

The pipeline is driven through its own stand-in hooks (run.run observer / actor /
windows_now, task.run_task runner / windows_now / folder_of): every decision, check and
verification is the real code. What differs from the live desktop is only how the screen is
read and how input arrives - so these results are OFFLINE SIMULATION results, reported as
such, never as live ones.
"""

from __future__ import annotations

import functools
import hashlib
from pathlib import Path
from typing import Optional

COLLECT_JS = r"""() => {
  const out = [];
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const lbl = e => (e.getAttribute('aria-label') || (e.labels && e.labels[0] && e.labels[0].innerText.trim())
                    || e.getAttribute('title') || '').trim();
  const skip = ['script','style','option','head','title','svg','path'];
  for (const e of document.querySelectorAll('body *')) {
    const tag = e.tagName.toLowerCase();
    if (skip.includes(tag) || !vis(e)) continue;
    const role = (e.getAttribute('role') || '').toLowerCase();
    let r = null, n = '', value = null, password = false;
    if (role === 'dialog' || role === 'alertdialog' || tag === 'dialog') { r = 'dialog'; n = lbl(e); }
    else if (tag === 'button' || role === 'button') { r = 'button'; n = lbl(e) || e.innerText.trim(); }
    else if (tag === 'a') { r = 'link'; n = lbl(e) || e.innerText.trim(); }
    else if (tag === 'input' || tag === 'textarea') {
      const t = (e.type || '').toLowerCase();
      if (t === 'checkbox' || t === 'radio') { r = t; n = lbl(e); }
      else if (t === 'submit' || t === 'button') { r = 'button'; n = e.value || lbl(e); }
      else if (t === 'hidden') { continue; }
      else { r = 'edit'; n = lbl(e); password = t === 'password'; value = password ? null : e.value; }
    }
    else if (tag === 'select') { r = 'combobox'; n = lbl(e); value = e.value; }
    else if (tag === 'li') { r = 'listitem'; n = e.innerText.replace(/\s+/g, ''); }
    else if (['td','th','dd','dt'].includes(tag)) { r = 'dataitem'; n = e.innerText.trim(); }
    else if (tag === 'tr') { r = 'row'; n = ''; }
    else if (['article','section','fieldset'].includes(tag) || ['group','article','region','listitem'].includes(role)) {
      r = role === 'listitem' ? 'listitem' : 'group'; n = lbl(e); }
    else {
      const direct = [...e.childNodes].filter(c => c.nodeType === 3 && c.textContent.trim())
                       .map(c => c.textContent.trim()).join(' ');
      if (direct && tag !== 'label') { r = 'text'; n = direct; }
      else if (direct && tag === 'label') { r = 'text'; n = direct; }
    }
    if (!r) continue;
    const b = e.getBoundingClientRect();
    out.push({role: r, name: (n || '').replace(/\s+/g, ' ').slice(0, 200),
              bounds: [Math.round(b.left), Math.round(b.top), Math.round(b.right), Math.round(b.bottom)],
              enabled: !e.disabled, visible: true, password: password, value: value});
  }
  return {els: out, title: document.title, lines: document.body.innerText.split('\n').map(x => x.trim()).filter(Boolean)};
}"""

_KEYS = {"ctrl+s": "Control+s", "ctrl+a": "Control+a", "ctrl+end": "Control+End", "enter": "Enter",
         "escape": "Escape", "tab": "Tab"}


class Desktop:
    """One isolated desktop: windows by handle, each a page or a simulated program."""

    def __init__(self) -> None:
        self.windows: dict[int, dict] = {}
        self._next = 100
        self._pw = None
        self._browser = None

    # ── lifecycle ──────────────────────────────────────────────────────────────────
    def _browser_(self):
        if self._browser is None:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=True)
        return self._browser

    def close_all(self) -> None:
        for h in list(self.windows):
            self.close(h)
        if self._browser is not None:
            self._browser.close()
            self._pw.stop()
            self._browser = self._pw = None

    def _new(self, w: dict) -> int:
        self._next += 1
        self.windows[self._next] = w
        return self._next

    def close(self, hwnd: int) -> None:
        w = self.windows.pop(int(hwnd), None)
        if w and w["kind"] == "page":
            w["page"].close()

    # ── opening windows ────────────────────────────────────────────────────────────
    def open_page(self, path: Path, query: str = "") -> int:
        page = self._browser_().new_page(viewport={"width": 1240, "height": 960})
        page.goto(Path(path).as_uri() + (query or ""))
        page.wait_for_load_state("load")
        return self._new({"kind": "page", "page": page})

    def open_folder(self, folder: Path) -> int:
        return self._new({"kind": "explorer", "folder": Path(folder)})

    def _open_file(self, path: Optional[Path]) -> int:
        text = path.read_text(encoding="utf-8") if path else ""
        return self._new({"kind": "notepad", "path": path, "buffer": text, "dirty": False, "dialog": False})

    def open_notepad(self, path: Optional[Path], typed: str = "") -> int:
        h = self._open_file(path)
        if typed:
            w = self.windows[h]
            w["buffer"] = w["buffer"] + typed
            w["dirty"] = True
        return h

    # ── what each window shows ─────────────────────────────────────────────────────
    def title(self, hwnd: int) -> str:
        w = self.windows[int(hwnd)]
        if w["kind"] == "page":
            return w["page"].title() + " - Google Chrome"
        if w["kind"] == "explorer":
            return w["folder"].name
        name = w["path"].name if w["path"] else "未命名"
        return ("*" if w["dirty"] else "") + f"{name} - 記事本"

    def observe(self, hwnd, *, out_dir=None, name="", allowed_pids=(), page_only=False, url="", ocr=None) -> dict:
        from app.visual_action.observe import WindowGone

        h = int(hwnd)
        if h not in self.windows:
            raise WindowGone(f"window {h} is gone")
        w = self.windows[h]
        if w["kind"] == "page":
            got = w["page"].evaluate(COLLECT_JS)
            els, lines = got["els"], got["lines"]
            shot = w["page"].screenshot()
        elif w["kind"] == "explorer":
            files = sorted(p.name for p in w["folder"].iterdir() if p.is_file())
            els = [{"role": "toolbar", "name": f"位址: {w['folder']}", "bounds": [115, 159, 1521, 181], "enabled": True,
                    "visible": True, "password": False, "value": None},
                   {"role": "button", "name": "刪除", "bounds": [332, 60, 374, 129], "enabled": True, "visible": True,
                    "password": False, "value": None}]
            for i, f in enumerate(files):
                y = 219 + 21 * i
                els.append({"role": "listitem", "name": f, "bounds": [182, y, 780, y + 21], "enabled": True,
                            "visible": True, "password": False, "value": None})
            els.append({"role": "text", "name": f"{len(files)} 個項目", "bounds": [20, 1025, 70, 1048], "enabled": True,
                        "visible": True, "password": False, "value": None})
            lines = files + [f"{len(files)} 個項目"]
            shot = "|".join(lines).encode("utf-8")
        else:
            els = [{"role": "edit", "name": "文字編輯器", "bounds": [8, 51, 892, 590], "enabled": True, "visible": True,
                    "password": False, "value": w["buffer"]},
                   {"role": "menuitem", "name": "檔案(F)", "bounds": [8, 31, 60, 50], "enabled": True, "visible": True,
                    "password": False, "value": None}]
            if w["dialog"]:
                els.append({"role": "dialog", "name": "另存新檔", "bounds": [100, 100, 700, 500], "enabled": True,
                            "visible": True, "password": False, "value": None})
            lines = [x for x in w["buffer"].splitlines() if x.strip()]
            shot = (self.title(h) + w["buffer"] + str(w["dialog"])).encode("utf-8")
        return {"hwnd": h, "title": self.title(h), "rect": [0, 0, 1240, 960], "elements": els, "ocr_lines": lines,
                "screenshot": "", "screenshot_sha256": hashlib.sha256(shot).hexdigest(), "url": url,
                "process": "sim", "at": 0.0, "seconds": 0.0}

    def page_text(self, hwnd: int) -> str:
        w = self.windows.get(int(hwnd))
        if not w or w["kind"] != "page":
            return ""
        got = w["page"].evaluate(COLLECT_JS)
        parts = []
        for e in got["els"]:
            parts += [x for x in (e["name"], e.get("value") or "") if x]
        return "\n".join(parts + got["lines"])

    def titles(self) -> list[str]:
        return [self.title(h) for h in self.windows]

    def window_list(self) -> list[dict]:
        return [{"window_handle": str(h), "title": self.title(h), "process_id": h} for h in self.windows]

    def folder_of(self, hwnd: int) -> str:
        w = self.windows.get(int(hwnd))
        return str(w["folder"]) if w and w["kind"] == "explorer" else ""

    # ── input ──────────────────────────────────────────────────────────────────────
    def act(self, obs: dict, step: dict, *, cancelled=None, before_input=None) -> dict:
        h = int(obs["hwnd"])
        if cancelled and cancelled():
            return {"sent": False, "reason": "cancelled_before_input"}
        if h not in self.windows:
            return {"sent": False, "reason": "window_gone"}
        w = self.windows[h]
        if before_input:
            before_input()
        action, b = step.get("action"), step.get("bounds")
        if w["kind"] == "page":
            p = w["page"]
            if action in ("click", "double_click", "type"):
                x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                (p.mouse.dblclick if action == "double_click" else p.mouse.click)(x, y)
            if action == "type":
                if step.get("mode") == "append":
                    p.keyboard.press("Control+End")
                    p.keyboard.press("Enter")
                else:
                    p.keyboard.press("Control+a")
                p.keyboard.insert_text(step.get("text") or "")
            if action == "key":
                p.keyboard.press(_KEYS.get(step["key"], step["key"]))
            p.wait_for_timeout(250)
            return {"sent": True, "marked": True, "method": f"sim:{action}"}
        if w["kind"] == "explorer":
            if action == "double_click":
                name = step.get("control") or ""
                path = w["folder"] / name
                if path.is_file():
                    self._open_file(path)
            return {"sent": True, "marked": True, "method": f"sim:{action}"}
        # notepad
        if action == "type":
            sep = "" if (not w["buffer"] or step.get("mode") != "append") else "\n"
            w["buffer"] = (w["buffer"] + sep + (step.get("text") or "")) if step.get("mode") == "append" \
                else (step.get("text") or "")
            w["dirty"] = True
        elif action == "key" and step.get("key") == "ctrl+s":
            if w["path"] is None:
                w["dialog"] = True
            else:
                w["path"].write_text(w["buffer"], encoding="utf-8")
                w["dirty"] = False
        return {"sent": True, "marked": True, "method": f"sim:{action}"}

    # ── the pipeline, wired to this desktop ────────────────────────────────────────
    def runner(self):
        from app.visual_action import run as run_mod

        return functools.partial(run_mod.run, observer=self.observe, actor=self.act, windows_now=self.titles,
                                 gap_s=0.6)
