"""Watch a demonstration and turn it into steps — never a recording.

The user asked 小言 to learn by watching them work. It keeps the shape of the
work: which application, on which document, in what order - and since 2026-11-07
(owner: 「他會記錄使用者的步驟學習」, after Grok Bot's teach-by-demonstration) what
was done inside it: the page opened, the button pressed BY ITS NAME, the field
filled and what went into it, Enter. `demonstration_watch` observes those through
accessibility; this module keeps and describes them.

Never captured: screenshots, the clipboard, keystrokes one by one, passwords (a
password field is never read), or a value that looks like a secret. What a field
held is shown back to the owner before anything is kept, and stays on this machine.

Recording only ever starts on an explicit instruction and says so while it runs.
There is no ambient mode and no default-on: a assistant that records by default
gets exactly one chance to be wrong about it.
"""

from __future__ import annotations

import json
import re
import threading

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

IDLE = "idle"
RECORDING = "recording"
REVIEWING = "reviewing"

# What a person says to start and stop. Both need a clear cue: 「學」 alone appears
# in 「幫我查學區房價」, and a recorder that starts on that is the failure this
# whole module is written to avoid.
_START_CUES = ("開始學我", "看我做一次", "看我操作", "學我操作", "跟著我做一次",
               "記錄我的操作", "我示範給你看", "示範給你看")
_STOP_CUES = ("好了", "學起來", "就這樣", "結束示範", "停止記錄", "記完了", "學會了嗎")

_MAX_EVENTS = 400
_MAX_ACTIONS = 300
_MIN_DWELL_S = 1.0


# A question about the owner's own doing is not a request to record it: 「你看我操作
# 有沒有哪裡錯？」 started the recorder.
_ASKS_A_QUESTION_RE = re.compile(r"嗎|呢|有沒有|對不對|是不是|哪裡錯|怎麼樣|如何|[？?]")


def asks_to_start(text: str) -> bool:
    t = str(text or "")
    return any(cue in t for cue in _START_CUES) and not _ASKS_A_QUESTION_RE.search(t)


def asks_to_stop(text: str) -> bool:
    return any(cue in str(text or "") for cue in _STOP_CUES)


# Executable name -> what a person calls it. A different key space from the
# alias maps in direct_local_tasks, which go the other way (what the user typed
# -> which app to launch); nothing there is keyed by an .exe. Anything not listed
# falls back to the file name without its extension, which is usually right.
_APP_DISPLAY = {
    "excel.exe": "Excel", "winword.exe": "Word", "powerpnt.exe": "PowerPoint",
    "outlook.exe": "Outlook", "chrome.exe": "Chrome", "msedge.exe": "Edge",
    "firefox.exe": "Firefox", "explorer.exe": "檔案總管", "notepad.exe": "記事本",
    "line.exe": "LINE", "code.exe": "VS Code", "acrobat.exe": "Acrobat",
}


# What each app appends to its own window title. Per-app rather than a generic
# 「strip the last - segment」, which would turn 「報表 - 2026年」 into 「報表」.
_TITLE_SUFFIXES = {
    "chrome.exe": ("Google Chrome",), "msedge.exe": ("Microsoft​ Edge", "Microsoft Edge"),
    "firefox.exe": ("Mozilla Firefox",), "excel.exe": ("Excel",), "winword.exe": ("Word",),
    "powerpnt.exe": ("PowerPoint",), "notepad.exe": ("記事本", "Notepad"),
}


# Windows runs Store apps inside a shared host process, so the executable says
# ApplicationFrameHost and the window title says 小算盤. Measured on a real run:
# 「ApplicationFrameHost：小算盤」, which names the host and not the app. For these the
# title IS the application name.
_HOST_PROCESSES = {"applicationframehost.exe", "runtimebroker.exe"}


def app_name(process: str, title: str = "") -> str:
    """The application in the words its user would use."""
    raw = str(process or "").strip()
    if raw.lower() in _HOST_PROCESSES:
        return str(title or "").split(" - ")[-1].strip() or raw
    return _APP_DISPLAY.get(raw.lower(), raw.rsplit(".", 1)[0] or raw)


def document_name(title: str, app: str, process: str = "") -> str:
    """The document, without the app name Windows appends to nearly every title."""
    text = str(title or "").strip()
    names = [app] + list(_TITLE_SUFFIXES.get(str(process or "").lower(), ()))
    for name in names:
        for suffix in (" - " + name, " — " + name):
            if name and text.endswith(suffix):
                return text[: -len(suffix)].strip()
    return text


@dataclass
class Step:
    app: str
    title: str
    seconds: float = 0.0
    actions: list[dict] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        out = {"app": self.app, "title": self.title, "seconds": round(self.seconds, 1)}
        if self.actions:
            out["actions"] = [dict(a) for a in self.actions]
        return out


def _clean_action(action: dict) -> Optional[dict]:
    """An observed action as it is kept: a known kind, a name, nothing secret."""
    do = str((action or {}).get("do") or "")
    if do == "open":
        url = str(action.get("url") or "").strip()
        return {"do": "open", "url": url[:200]} if url.startswith(("http://", "https://")) else None
    if do == "key":
        key = str(action.get("key") or "").strip()
        return {"do": "key", "key": key} if key else None
    name = " ".join(str(action.get("target_name") or "").split())[:60]
    if do not in ("click", "type") or not name:
        return None
    out = {"do": do, "target_name": name}
    role = str(action.get("role") or "")
    if role:
        out["role"] = role
    if do == "type":
        example = str(action.get("example") or "").strip()
        if example and not _SECRET_FIELD_RE.search(name) and not _secret(example):
            out["example"] = example[:80]
    return out


# A field whose own name says it holds a secret keeps no example, whatever was typed.
_SECRET_FIELD_RE = re.compile(r"密碼|金鑰|驗證碼|認證碼|安全碼|卡號|身分證|身份證|帳號|"
                              r"password|passcode|token|api.?key|secret|cvv|cvc|pin\b|otp",
                              re.IGNORECASE)


def _secret(text: str) -> bool:
    """Credentials in a sentence (user_memory) or in a page value (page_privacy)."""
    try:
        from app.agent import user_memory
        from app.browser import page_privacy

        return bool(user_memory._looks_secret(text)) or page_privacy.redact(text)[1] > 0
    except Exception:  # noqa: BLE001 - unsure means do not keep it
        return True


@dataclass
class Recorder:
    """A demonstration in progress. Pure: the clock and the observer are injected."""

    now: Callable[[], float]
    look: Callable[[], Optional[dict]]
    state: str = IDLE
    steps: list[Step] = field(default_factory=list)
    started_at: float = 0.0
    _step_started: float = 0.0
    _actions: int = 0
    _lock: Any = field(default_factory=threading.Lock)

    def start(self) -> dict[str, Any]:
        self.state = RECORDING
        self.steps = []
        self._actions = 0
        self.started_at = self.now()
        self._step_started = self.started_at
        return {"state": self.state,
                "note": "開始看你操作了，你照平常的方式做一次就好。我會記下你用了哪些程式、"
                        "打開的網址、按了哪些按鈕、在哪個欄位填了什麼；密碼不記，"
                        "也不截畫面、不看剪貼簿。做完跟我說「好了」。"}

    def act(self, action: dict, window: Optional[dict] = None) -> bool:
        """One action seen inside a window (a page opened, a button pressed, a field
        filled, Enter), kept under the window step it happened in."""
        if self.state != RECORDING:
            return False
        kept = _clean_action(action)
        if kept is None:
            return False
        with self._lock:
            if self._actions >= _MAX_ACTIONS:
                return False
            app = str((window or {}).get("process_name") or "").strip()
            title = str((window or {}).get("title") or "").strip()
            if app and not (self.steps and self.steps[-1].app == app):
                self.steps.append(Step(app=app, title=title))
                self._step_started = self.now()
            if not self.steps:
                return False
            actions = self.steps[-1].actions
            last = actions[-1] if actions else None
            if last and last == kept:
                return False                          # the same press seen twice
            if (last and kept["do"] == "type" and last.get("do") == "type"
                    and last.get("target_name") == kept["target_name"]):
                actions[-1] = kept                    # the field, as it was left
            else:
                actions.append(kept)
                self._actions += 1
            return True

    def observe(self) -> None:
        """One poll. Read-only, cheap, and a no-op when not recording."""
        if self.state != RECORDING:
            return
        moment = self.now()
        window = self.look() or {}
        app = str(window.get("process_name") or "").strip()
        title = str(window.get("title") or "").strip()
        if not app or app.lower() in ("python.exe", "pythonw.exe"):
            return          # 小言's own panel, where 「好了」 is typed
        with self._lock:
            last = self.steps[-1] if self.steps else None
            if last and last.app == app and (last.title == title or last.actions):
                # A page that retitles itself as it is used is still the same step.
                last.seconds = moment - self._step_started
                return
            if len(self.steps) >= _MAX_EVENTS:
                return
            self.steps.append(Step(app=app, title=title))
            self._step_started = moment

    def stop(self) -> dict[str, Any]:
        self.state = REVIEWING
        return {"state": self.state, "steps": self.summary()}

    def summary(self) -> list[dict[str, Any]]:
        """Steps worth showing: a window glanced at for under a second is not a step,
        unless something was done in it."""
        return [s.public() for s in self.steps
                if s.seconds >= _MIN_DWELL_S or s.actions or s is self.steps[-1]]

    def describe(self) -> str:
        """What was watched, in plain words, for the user to confirm or correct."""
        steps = self.summary()
        if not steps:
            return "我沒有看到明確的操作步驟。"
        lines = ["我看到你這樣做："]
        for index, step in enumerate(steps, 1):
            name = app_name(step["app"], step["title"])
            doc = document_name(step["title"], name, step["app"])
            lines.append(f"　{index}. {name}" + (f"：{doc}" if doc else ""))
            for action in step.get("actions") or []:
                lines.append("　　・" + say_action(action))
        lines.append("要我把這個記成一個技能嗎？記下來的是步驟，不是畫面。")
        return "\n".join(lines)


# ── the live session ────────────────────────────────────────────────────────
# One recorder for the machine, driven by a polling thread that reads the
# foreground window once a second. Polling is read-only and touches nothing the
# user is doing; it exists at all only between an explicit start and stop.

import threading  # noqa: E402 - kept beside the session it serves
import time  # noqa: E402

_SESSION: Optional[Recorder] = None
_THREAD: Optional[threading.Thread] = None
_WATCHER: Any = None
_STOP = threading.Event()
_LOCK = threading.Lock()
_POLL_S = 1.0


def _foreground() -> Optional[dict]:
    try:
        from app.desktop.drivers import windows_uia

        return windows_uia.get_foreground()
    except Exception:  # noqa: BLE001 - a driver hiccup must not end the demonstration
        return None


def _run() -> None:
    while not _STOP.wait(_POLL_S):
        session = _SESSION
        if session is None or session.state != RECORDING:
            return
        try:
            session.observe()
        except Exception:  # noqa: BLE001
            return


def start_session() -> dict[str, Any]:
    """Begin watching. Idempotent: asking twice does not start a second recorder."""
    global _SESSION, _THREAD
    with _LOCK:
        if _SESSION is not None and _SESSION.state == RECORDING:
            return {"state": RECORDING, "note": "我已經在看了。做給我看就好，做完跟我說一聲。"}
        _SESSION = Recorder(now=time.monotonic, look=_foreground)
        note = _SESSION.start()
        _STOP.clear()
        _THREAD = threading.Thread(target=_run, daemon=True, name="xiaoyan-demo")
        _THREAD.start()
        _start_watcher(_SESSION)
        return note


def _start_watcher(session: Recorder) -> None:
    """What is done inside each window; without it the steps are windows only."""
    global _WATCHER
    try:
        from app.desktop import demonstration_watch

        watcher = demonstration_watch.Watcher(session.act)
        _WATCHER = watcher if watcher.start() else None
    except Exception:  # noqa: BLE001 - the window steps still work without it
        _WATCHER = None


def _stop_watcher() -> None:
    global _WATCHER
    watcher, _WATCHER = _WATCHER, None
    if watcher is not None:
        try:
            watcher.stop()
        except Exception:  # noqa: BLE001
            pass


def stop_session() -> dict[str, Any]:
    """Stop watching and describe what was seen."""
    global _SESSION
    _stop_watcher()          # outside the lock: it flushes the field the owner was in
    with _LOCK:
        _STOP.set()
        session = _SESSION
        if session is None or session.state == IDLE:
            return {"state": IDLE, "note": "我現在沒有在看你操作。"}
        session.stop()
        return {"state": REVIEWING, "note": session.describe(),
                "steps": session.summary()}


def is_recording() -> bool:
    return _SESSION is not None and _SESSION.state == RECORDING


# ── turning a watched demonstration into a skill ────────────────────────────
# The point of watching is 「do it once and it knows how」. That means the steps
# have to reach the skill store, and they go through the SAME path a spoken
# lesson takes — catalog.generate_candidate, privacy cleanup, permissions read
# from the description, owner confirmation before anything is saved. A second
# learning system would be a second place to get consent wrong.

_PENDING_SKILL: dict[str, dict] = {}


def say_action(action: dict) -> str:
    """One action the way a person would say it."""
    do = action.get("do")
    if do == "open":
        return "\u6253\u958b " + str(action.get("url") or "")
    if do == "key":
        return "\u6309 " + str(action.get("key") or "")
    name = str(action.get("target_name") or "")
    if do == "type":
        example = action.get("example")
        return f"\u5728\u300c{name}\u300d\u586b\u5165\u5167\u5bb9" + (f"\uff08\u793a\u7bc4\u6642\u586b\u7684\u662f\uff1a{example}\uff09" if example else "")
    return f"\u9ede\u300c{name}\u300d"


_BROWSERS = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe")


def replay_steps(actions: list[dict]) -> list[dict]:
    """The page actions after the last page opened, as browser_steps can do them by name."""
    out: list[dict] = []
    for action in actions or []:
        do = action.get("do")
        if do == "open":
            out = []
        elif do == "click":
            out.append({k: action[k] for k in ("do", "target_name", "role") if action.get(k)})
        elif do == "type":
            out.append({"do": "type", "target_name": action["target_name"],
                        "role": action.get("role") or "edit",
                        "text": "\uff08\u9019\u6b21\u8981\u586b\u7684\uff1b\u6c92\u8aaa\u5c31\u7167\u793a\u7bc4\u586b\u7684\uff09"})
        elif do == "key":
            out.append({"do": "key", "key": action.get("key")})
    return out[:12]


def as_instruction(steps: list[dict]) -> str:
    """The demonstration written the way a person would describe it, with each page's
    steps in the form browser_steps takes, so it can be done again by name."""
    lines = []
    pages = []
    for index, step in enumerate(steps or [], 1):
        name = app_name(step.get("app", ""), step.get("title", ""))
        doc = document_name(step.get("title", ""), name, step.get("app", ""))
        lines.append(f"{index}. \u6253\u958b {name}" + (f"\uff0c{doc}" if doc else ""))
        actions = step.get("actions") or []
        for action in actions:
            lines.append("   - " + say_action(action))
        if str(step.get("app", "")).lower() in _BROWSERS:
            page = replay_steps(actions)
            if len(page) >= 2:
                pages.append(page)
    text = "\u6309\u9019\u500b\u9806\u5e8f\u505a\uff1a" + chr(10) + chr(10).join(lines)
    if any(step.get("actions") for step in steps or []):
        text += (chr(10) + chr(10) + "\u9019\u662f\u4e3b\u4eba\u793a\u7bc4\u904e\u4e00\u6b21\u7684\u505a\u6cd5\u3002\u6309\u9215\u548c\u6b04\u4f4d\u7167\u540d\u7a31\u627e\uff0c\u6bcf\u4e00\u6b65\u5148\u770b\u9801\u9762\u518d\u505a\uff1b"
                 "\u8981\u586b\u7684\u5167\u5bb9\u7167\u9019\u6b21\u7684\u8981\u6c42\uff0c\u9019\u6b21\u6c92\u8aaa\u7684\u7167\u793a\u7bc4\u6642\u586b\u7684\uff1b\u9801\u9762\u8ddf\u793a\u7bc4\u6642\u4e0d\u4e00\u6a23\u5c31\u7167\u73fe\u5728\u7684\u9801\u9762\u5224\u65b7\u3002")
    for page in pages:
        text += (chr(10) + "\u5728\u700f\u89bd\u5668\u90a3\u4e00\u9801\u53ef\u4ee5\u4ea4\u7d66 browser_steps \u4e00\u6b21\u505a\uff1a"
                 + json.dumps(page, ensure_ascii=False, separators=(",", ":")))
    return text


def offer_to_keep(conversation_id: str, steps: list[dict]) -> None:
    """Remember what was watched, so the next turn can name and save it."""
    if len(_PENDING_SKILL) >= 64:
        _PENDING_SKILL.pop(next(iter(_PENDING_SKILL)), None)
    _PENDING_SKILL[conversation_id] = {"steps": list(steps or [])}


def awaiting_name(conversation_id: str) -> bool:
    return bool((_PENDING_SKILL.get(conversation_id) or {}).get("named_asked"))


def has_pending(conversation_id: str) -> bool:
    return conversation_id in _PENDING_SKILL


def ask_for_name(conversation_id: str) -> str:
    entry = _PENDING_SKILL.get(conversation_id)
    if not entry:
        return ""
    entry["named_asked"] = True
    return ("\u597d\u3002\u8981\u53eb\u5b83\u4ec0\u9ebc\u540d\u5b57\uff1f\u4ee5\u5f8c\u4f60\u8aaa\u90a3\u500b\u540d\u5b57\uff0c\u6211\u5c31\u7167\u9019\u500b\u9806\u5e8f\u505a\u3002")


def drop(conversation_id: str) -> None:
    _PENDING_SKILL.pop(conversation_id, None)


def keep_as_skill(conversation_id: str, name: str) -> dict[str, Any]:
    """Save the demonstration as a skill the user can call by name.

    The draft is INSTALLED here, not just written. A draft is not in
    store.list_skills(), so it is never selected for a later turn - and the reply
    that follows this says 「我記下來了，以後你說這個名字我就照做」. Leaving it as a
    draft would make that sentence false, which is the one thing this codebase is
    built not to do.

    The owner confirmed twice to get here - yes to keeping it, then a name - so
    that is the confirmation install requires; it is not asked for a third time.
    """
    entry = _PENDING_SKILL.pop(conversation_id, None)
    if not entry or not entry.get("steps"):
        return {"ok": False, "reason": "nothing_watched"}
    clean = (name or "").strip()
    if not clean:
        return {"ok": False, "reason": "no_name"}
    from app.skills import catalog, store

    instruction = as_instruction(entry["steps"])
    candidate = catalog.generate_candidate(prompt=instruction, name=clean,
                                           triggers=[clean])
    directory = candidate.get("candidate_dir", "")
    try:
        installed = store.install_from_local(directory, owner_confirmed=True)
    except Exception as exc:  # noqa: BLE001 - a save failure is reported, never hidden
        installed = {"ok": False, "reason": type(exc).__name__}
    if not installed.get("ok"):
        return {"ok": False, "reason": "not_saved:" + str(installed.get("reason") or "unknown"),
                "name": clean, "candidate_dir": directory}
    return {"ok": True, "candidate_dir": directory, "name": clean,
            "instruction": instruction, "skill": candidate.get("skill", {}),
            "installed": True}
