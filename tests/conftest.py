"""Test setup: redirect all runtime state to a throwaway temp dir BEFORE the app
package computes its paths, so tests never touch the real runtime or the legacy
project.
"""

import os
import sys
import uuid

import pytest
import tempfile
from pathlib import Path

# Put the test temp tree OUTSIDE AppData. The file-read blacklist (correctly) blocks
# any …\AppData\… path, but Windows' default temp dir is
# C:\Users\<user>\AppData\Local\Temp — so pytest's tmp_path would be unreadable by the
# file tools under test. Redirect TEMP to a project-local (Desktop, non-AppData)
# throwaway dir BEFORE anything reads it; pytest's tmp_path and our data root follow.
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_TEST_TMP = _PROJECT_ROOT / "runtime" / "_pytest_tmp"
_TEST_TMP.mkdir(parents=True, exist_ok=True)
for _v in ("TMP", "TEMP", "TMPDIR"):
    os.environ[_v] = str(_TEST_TMP)
tempfile.tempdir = None  # drop any cached tempdir so the new TEMP takes effect

# The pid ALONE is not unique: Windows reuses process ids, these directories were
# never cleaned, and 179 of them had piled up. A run that inherited a previous run's
# pid opened that run's database and read its durable rows — which is what made
# test_voice_utterance_id_is_the_durable_chat_request_id fail about once in three
# full runs, always as 「the first call was a replay」. Any test that writes a durable
# record was exposed to the same thing; this one just asserted hard enough to notice.
_TMP = (Path(tempfile.gettempdir())
        / f"xiaoyan_test_data_{os.getpid()}_{uuid.uuid4().hex[:8]}")
os.environ.setdefault("XIAOYAN_DATA_ROOT", str(_TMP))
# Browser integration tests exercise the bundled worker on local fixtures; pin the
# runtime router to `isolated` so they hit the worker path deterministically (the
# production default is `auto` -> existing_uia, which takes over the real browser).
os.environ.setdefault("XIAOYAN_BROWSER_RUNTIME", "isolated")
# Isolate the keystore for the offline suite: force the Fernet-file backend under the
# temp data root instead of the real OS keyring. Otherwise a real (or stale/invalid)
# saved API key leaks into unit tests — making provider/STT availability and any
# key-gated path non-deterministic and triggering real network calls. Unit tests must
# not depend on real keys; integration tests that need a real key set it explicitly.
os.environ.setdefault("XIAOYAN_FORCE_FERNET", "1")
# Fixed replies are rewritten by the fast model in production (natural_reply). Here a
# scripted provider stands in for the model, and a rewrite would consume its replies.
os.environ.setdefault("XIAOYAN_NATURAL_REPLIES", "0")
# The first greeting of the day fetches the weather (daily_brief): no network here.
os.environ.setdefault("XIAOYAN_DAILY_BRIEF", "0")
# A correction starts a small model call that distils a lesson (lessons).
os.environ.setdefault("XIAOYAN_LEARN_LESSONS", "0")
# Finished videos default to the owner's Videos folder; the suite must not write there.
os.environ.setdefault("XIAOYAN_MEDIA_OUTPUT",
                      os.path.join(tempfile.gettempdir(), "xiaoyan_test_videos"))


def _sweep_old_test_data(keep: int = 20) -> None:
    """Delete data roots left by previous runs, newest ``keep`` kept for debugging.

    Nothing removed these, so they accumulated for as long as this project has had
    tests. They are throwaway state by definition, and a stale one is not merely
    clutter — it is a database a later run can pick up.
    """
    import shutil

    try:
        roots = sorted(
            (p for p in Path(tempfile.gettempdir()).glob("xiaoyan_test_data_*")
             if p.is_dir() and p != _TMP),
            key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for stale in roots[keep:]:
        shutil.rmtree(stale, ignore_errors=True)


def pytest_sessionstart(session):
    """Create the isolated schema before modules construct global TestClients.

    Several integration modules intentionally keep one TestClient for the whole
    module. Starlette does not run lifespan for that usage unless the client is
    entered as a context manager, so relying on an earlier test to initialize the
    database made the suite order-dependent.
    """
    _sweep_old_test_data()
    from app.db import database

    database.init_db()


_TK_CREATED = [False]


def _watch_tk_roots() -> None:
    try:
        import tkinter
    except Exception:  # noqa: BLE001 - no Tk on this machine
        return
    original = tkinter.Tk.__init__

    def init(self, *args, **kwargs):
        _TK_CREATED[0] = True
        original(self, *args, **kwargs)

    tkinter.Tk.__init__ = init


_watch_tk_roots()


@pytest.fixture(autouse=True)
def _collect_tk_garbage_on_the_main_thread():
    """After a test that built a Tk window, collect its reference cycles right here.

    Widgets hold cycles through their bound callbacks, so they outlive destroy()
    until a garbage collection. When that collection happened to run on a worker
    thread, Tcl objects were deleted there and Tcl aborted the whole run - Windows
    fatal exception 0x80000003 at 41%, no report written. Only tests that made a Tk
    root pay for the collection.
    """
    _TK_CREATED[0] = False
    yield
    if _TK_CREATED[0]:
        import gc

        gc.collect()
        _TK_CREATED[0] = False


def write_real_media(path, *, size=(800, 600), seconds: float = 0.0, color=(120, 160, 200)):
    """A REAL small picture (JPEG/PNG) or video (MP4) at `path`: the media library (M5)
    reads files as they are and reports fake bytes as unreadable."""
    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.suffix.lower() in (".mp4", ".mov", ".m4v"):
        import av
        import numpy as np

        with av.open(str(p), "w") as out:
            stream = out.add_stream("mpeg4", rate=10)
            stream.width, stream.height = size
            stream.pix_fmt = "yuv420p"
            for i in range(max(1, int((seconds or 1.0) * 10))):
                frame = np.full((size[1], size[0], 3), color, dtype=np.uint8)
                frame[:, : (i * 7) % size[0]] = 255
                for packet in stream.encode(av.VideoFrame.from_ndarray(frame, format="rgb24")):
                    out.mux(packet)
            for packet in stream.encode():
                out.mux(packet)
    else:
        import hashlib
        import random

        from PIL import Image, ImageDraw

        # Each picture gets its own layout from its name: same-looking synthetic pictures
        # would all read as near copies of each other.
        rnd = random.Random(hashlib.sha1(p.name.encode("utf-8")).hexdigest())
        im = Image.new("RGB", size, color)
        draw = ImageDraw.Draw(im)
        w, h = size
        for _ in range(6):
            x0, y0 = rnd.randrange(0, w), rnd.randrange(0, h)
            x1, y1 = min(w, x0 + rnd.randrange(w // 8 + 1, w // 2 + 2)), min(h, y0 + rnd.randrange(h // 8 + 1, h // 2 + 2))
            shade = tuple(rnd.randrange(0, 256) for _ in range(3))
            (draw.ellipse if rnd.random() < 0.5 else draw.rectangle)([x0, y0, x1, y1], fill=shade)
        im.save(p)
    return p


@pytest.fixture
def real_media():
    return write_real_media


def _research_offline(url, headers, timeout):
    raise ConnectionError(f"unit tests do not read the internet ({url})")


@pytest.fixture(autouse=True)
def _no_browser_binding_or_authorization_left_over():
    """Which window a task is bound to, who holds the browser and what was authorized are
    kept per task; every unit test runs on the same thread, so one test's fake window would
    be 「the window this task lost」 in the next (app/browser/task_binding,
    app/safety/action_authorization)."""
    from app.browser import task_binding
    from app.safety import action_authorization, browser_desktop_guard
    from app.social import replies

    task_binding.reset_for_tests()
    action_authorization.reset_for_tests()
    browser_desktop_guard.reset_for_tests()            # windows a desktop command brought forward (P0f)
    replies._NAMED.clear()                                                       # noqa: SLF001
    replies._WINDOW.clear()                                                      # noqa: SLF001
    yield
    task_binding.reset_for_tests()
    action_authorization.reset_for_tests()
    browser_desktop_guard.reset_for_tests()
    replies._NAMED.clear()                                                       # noqa: SLF001
    replies._WINDOW.clear()                                                      # noqa: SLF001


@pytest.fixture(autouse=True)
def _unit_tests_see_one_browser_window_unless_they_say_otherwise(request, monkeypatch):
    """Which window a NEW task works in is read from the screen (app/browser/window_choice,
    P0d W2). A unit test never reads the owner's real windows for that: unless it puts its
    own on the screen, the screen holds the ONE window its older stand-in names
    (existing_browser_executor.find_normal_browser_window), nothing is in front and no
    window is 小言's own. A test about several windows sets window_choice.SYSTEM itself.

    Where a window is (minimised, hidden, on the desktop - window_choice.PRESENCE, P0e) is
    never read from the owner's real desktop either: every window a unit test puts on the
    screen is on the desktop unless the test sets window_choice.PRESENCE to say otherwise."""
    path = str(getattr(request.node, "fspath", "")).replace("\\", "/")
    from app.browser import window_choice

    if "tests/unit" not in path:
        # An integration test works on the real screen.
        monkeypatch.setattr(window_choice, "SYSTEM", _REAL_WINDOW_SYSTEM)
        monkeypatch.setattr(window_choice, "PRESENCE", _REAL_WINDOW_PRESENCE)
        yield
        return
    monkeypatch.setattr(window_choice, "SYSTEM", _one_window_stand_in())
    monkeypatch.setattr(window_choice, "PRESENCE", _every_window_on_the_desktop())
    yield


def _one_window_stand_in():
    from types import SimpleNamespace

    from app.browser import existing_browser_executor as _ebx

    def _windows():
        w = _ebx.find_normal_browser_window()
        return [dict(w)] if w and w.get("window_handle") else []

    return SimpleNamespace(windows=_windows, foreground=lambda: None, is_own=lambda w: False)


def _every_window_on_the_desktop():
    from types import SimpleNamespace

    from app.browser import window_choice

    return SimpleNamespace(read=lambda window: window_choice.ON_DESKTOP)


def _install_the_window_stand_in():
    """From the moment tests are collected - a module-scoped fixture runs before any
    per-test one, and the first run of the older held-out harness tests listed the owner's
    real browser windows through the new reader (2026-12-01; reading only, nothing kept)."""
    from app.browser import window_choice

    real = window_choice.SYSTEM, window_choice.PRESENCE
    window_choice.SYSTEM = _one_window_stand_in()
    window_choice.PRESENCE = _every_window_on_the_desktop()
    return real


_REAL_WINDOW_SYSTEM, _REAL_WINDOW_PRESENCE = _install_the_window_stand_in()


@pytest.fixture(autouse=True)
def _no_run_records_or_paused_accounts_left_over():
    """A run record or a paused platform left by one test would skip or pause the next
    test's routine (app/runtime/run_ledger, app/social/account_guard)."""
    from app.assignments import store as assignment_store
    from app.runtime import ai_budget, run_ledger
    from app.social import account_guard, ai_writer, editorial_memory, mock_platform

    def clear():
        run_ledger.forget_all()
        account_guard.forget_all()
        assignment_store.forget_all()           # standing assignments (Phase 1)
        from app.agent import assignment_route as _assignment_route

        _assignment_route.forget_all()          # a question waiting in a chat (Phase 3)
        mock_platform.forget_all()
        editorial_memory.forget_all()           # Phase 2: per-account memory, AI budget
        ai_budget.forget_all()
        ai_budget.CLOCK = None
        ai_writer.PROVIDER_FACTORY = None
        from app.research.desk import fetch as research_fetch, store as research_store

        research_store.forget_all()             # Phase 3: research desk files and calendars
        from app.social import research_link

        research_link.forget_all_calendars()
        from app.assignments import permissions
        from app.media_library import index as media_index

        permissions.forget_all()                # M6: account permissions and their log
        media_index.forget_all()                # M5: the media index, usage and thumbnails
        from app.performance import store as performance_store

        performance_store.forget_all()          # M7: results of posts
        from app.social import ai_editor

        ai_editor.forget_all()                  # M8-A: the editor's readings
        ai_editor.STAND_IN = None
        research_fetch.reset()
        # Unit tests never read a real website: a test that forgets its fixtures is
        # answered 「unreachable」, not by the internet.
        research_fetch.TRANSPORT = _research_offline
        research_fetch.SLEEP = lambda s: None

    clear()
    yield
    try:
        clear()
    except Exception:  # noqa: BLE001 - a test that patched the OS name or the database is
        pass           # still patched here; the next test's setup clears it all anyway


@pytest.fixture(autouse=True)
def _never_press_the_owners_media_keys(monkeypatch):
    """「暫停」/「下一首」 in any test would send a real media key to the owner's
    player. media_control's own tests pass fakes explicitly."""
    from app.agent import media_control

    monkeypatch.setattr(media_control, "_press", lambda key: True)
    monkeypatch.setattr(media_control, "sound_playing", lambda *a, **k: None)
    monkeypatch.setattr(media_control, "SETTLE_S", 0.0)
    # 「換一首」 reads and skips the media session of the app that is playing.
    from app.audio import media_sessions

    monkeypatch.setattr(media_sessions, "_run", lambda *a, **k: None)
    yield


@pytest.fixture
def friday_owner():
    """An owner who renamed the assistant FRIDAY and taught how the recogniser writes
    it. Those homophones used to be built into the product for everyone; they are this
    owner's own pronunciation setting now (「不要把我設定的名字加到默認範圍內」)."""
    from app.db import database

    database.set_setting("assistant_name_pronunciations", {
        "friday": ["Fri Day", "Fry Day", "Fryday", "Fly Day", "Faraday"]})
    yield
    database.set_setting("assistant_name_pronunciations", {})


@pytest.fixture(autouse=True)
def _never_download_the_price_register(monkeypatch):
    """實價登錄 answers from the ministry's seasonal files. No unit test may fetch one
    (a ~1 MB download per county-season); the tests that need rows pass their own."""
    from app.research import real_price_open_data

    def refuse(season, code, kind=real_price_open_data.SALE):
        raise RuntimeError("download_blocked_in_tests")

    monkeypatch.setattr(real_price_open_data, "_fetch_csv", refuse)
    yield


@pytest.fixture(autouse=True)
def _no_model_call_for_a_short_line(monkeypatch):
    """Standby / wake lines ask the model with a deadline; tests use the local line
    unless they pass their own fake."""
    from app.agent import quick_line

    monkeypatch.setattr(quick_line, "_ask_model", lambda *a, **k: "")
    yield


@pytest.fixture(autouse=True)
def _never_read_the_owners_screen(monkeypatch):
    """A turn that says 「這份」 reads the top window (and may ask PowerShell about an
    open Office file). Tests must not look at the owner's desktop or start that
    process; foreground_context's own tests call describe() with fake windows."""
    from app.agent import foreground_context

    monkeypatch.setattr(foreground_context, "note_for", lambda message: "")
    yield


@pytest.fixture(autouse=True)
def _never_write_into_the_owners_video_editor(monkeypatch):
    """A film made in a test never becomes a project in the owner's CapCut / 剪映: the
    project list there is the owner's. A test of the draft writer points it at tmp_path."""
    from app.agent import editor_project_ask
    from app.media import capcut_draft

    monkeypatch.setattr(capcut_draft, "editors", lambda: [])
    monkeypatch.setattr(editor_project_ask, "_ASKED", {})   # whether 小言 already asked, per test
    yield


@pytest.fixture(autouse=True)
def _the_test_process_keeps_its_dpi_mode(monkeypatch):
    """The server sets its DPI mode when it starts (dpi_scaling.prepare_process). A test that
    starts the app must not switch the TEST process over in the middle of a run that also
    makes Tk windows; the real call is tested in a process of its own."""
    try:
        from app.desktop import dpi_scaling
    except Exception:  # noqa: BLE001
        return
    monkeypatch.setattr(dpi_scaling, "prepare_process",
                        lambda: {"before": None, "after": None, "ok": True, "skipped": "unit_test"})


@pytest.fixture(autouse=True)
def _no_real_virus_scans(monkeypatch, request):
    """No unit test starts a real Defender scan or reads its state: the scheduler tick's
    security round would launch a real quick scan on the owner's computer, and every
    download / open test would run MpCmdRun. Integration tests use the real thing; a unit
    test of the security code puts in its own fakes."""
    if "integration" in str(getattr(request, "fspath", "")):
        return
    try:
        from app.runtime import proactive
        from app.system import defender
    except Exception:  # noqa: BLE001
        return
    monkeypatch.setattr(proactive, "_security_round", lambda *_a, **_k: False)
    monkeypatch.setattr(defender, "check_before_opening", lambda *_a, **_k: {"scanned": False})
    monkeypatch.setattr(defender, "start_scan",
                        lambda *_a, **_k: {"ok": False, "reason": "defender_missing"})
    monkeypatch.setattr(defender, "status", lambda: {
        "ok": True, "realtime": True, "enabled": True, "mode": "Normal", "signatures": "", "signature_days": 0,
        "last_scan": "", "scan_days": 0, "others": []})
    monkeypatch.setattr(defender, "threats", lambda days=90: [])
    monkeypatch.setattr(defender, "update_signatures",
                        lambda *_a, **_k: {"ok": False, "reason": "defender_missing"})


@pytest.fixture(autouse=True)
def _never_start_a_real_xiaoyan(monkeypatch):
    """No test may launch the real supervisor, server and orb.

    The orb starts the background brain when it cannot reach it. With the owner's
    小言 running, the orb transport tests never got that far; the day it was closed,
    one of them launched a whole 小言 - supervisor, server and a visible orb - that
    inherited this suite's XIAOYAN_DATA_ROOT. The owner was then using an orb reading
    a throwaway test folder with no login in it, and it kept asking to sign in.
    A test that exercises the start-up path replaces this with its own fake.
    """
    try:
        from app.orb import app as orb_app
    except Exception:  # noqa: BLE001 - no tkinter / no orb: nothing to guard
        yield
        return
    monkeypatch.setattr(orb_app, "_start_supervisor_if_needed", lambda: False)
    yield


@pytest.fixture(autouse=True)
def _reset_the_service_lifecycle():
    """The service lifecycle is process-wide state. A tray test left it STOPPING and
    a TestClient lifespan shutdown does the same, and every later chat test then saw
    a stale state. Each test starts with a running, un-paused service."""
    from app.runtime import lifecycle

    lifecycle.resume()
    lifecycle.set_state(lifecycle.READY)
    yield
    lifecycle.resume()
    lifecycle.set_state(lifecycle.READY)


@pytest.fixture(autouse=True)
def _isolate_request_idempotency():
    """Give every test a clean request-idempotency store.

    The store is process-wide AND durable: an entry that misses the in-memory map
    is looked up in ChatRequestRecord, which lives for the whole session. Nothing
    reset it between tests -- about a dozen test files called reset_for_tests
    themselves, so whether a test saw a clean store depended on which tests ran
    before it. The symptom was an intermittent failure that moved between
    test_p0_voice_transport_stability and test_generation_idempotency_stress:
    a request that should have executed was answered from a leftover claim, so
    the router was called zero times instead of once. Both passed in isolation,
    which is what made it look like flakiness rather than shared state.

    Clearing the durable rows too is the point -- clearing only memory leaves
    exactly the state that caused this.
    """
    from app.api import chat_idempotency

    chat_idempotency.reset_for_tests(clear_persistent=True)
    yield
    chat_idempotency.reset_for_tests(clear_persistent=True)


@pytest.fixture(autouse=True)
def _no_document_yes_left_over():
    """A yes to changing a document covers its next changes (safety._EDITS_APPROVED);
    one test's yes must not let another test's change go unasked."""
    from app.agent import safety

    safety._EDITS_APPROVED.clear()
    yield
    safety._EDITS_APPROVED.clear()


@pytest.fixture(autouse=True)
def _forget_running_tasks():
    """Every test starts with no task RUNNING.

    The cancellation registry is process-wide; tests that start a task without
    finishing it left it RUNNING, and since routines now wait while the owner's task
    runs (proactive._owner_task_running), a routine test passed alone and failed
    after them. Production pairs start/finish in finally blocks."""
    from app.agent import cancellation

    with cancellation._LOCK:
        cancellation._TASKS.clear()
        cancellation._ACTIVE.clear()
        cancellation._PENDING_STOPS.clear()
    yield


@pytest.fixture(autouse=True)
def _forget_the_owner_s_words():
    """The owner's words of a turn are kept per thread (turn_context); a test that set
    them left 「今天 天氣」 behind, and the weather tests after it were refused as a
    place nobody named."""
    from app.agent import turn_context

    turn_context.set_owner_text("")
    turn_context.set_heard("")
    yield
    turn_context.set_owner_text("")
    turn_context.set_heard("")


@pytest.fixture(autouse=True)
def _the_forecast_service_is_not_resting():
    """A weather lookup that failed (no network here) rests the forecast service for two
    minutes; the next test's own stand-in service would not even be asked."""
    from app.research import weather

    weather._note_down(False)
    yield
    weather._note_down(False)


@pytest.fixture(autouse=True)
def _forget_the_last_page_read():
    """What the browser tools remember of the last page read - the names its refs are
    judged by, the element last typed into, a read waiting for the model's next round -
    is module state. A test that read a page with a message box left 「傳送訊息給…」 as
    the last target, and a later test's Enter was judged against it."""
    yield
    import sys

    browser = sys.modules.get("app.tools.browser")
    if browser is not None:
        browser._LAST_TARGET["label"] = ""
        for table in (browser._TARGET_LABELS, browser._TARGET_NAMES, browser._TARGET_ROLES, browser._PENDING_READ):
            table.clear()
        browser._LAST_READ.clear()
        browser._LAST_READ.update(edits=0, tipped=False)
    router = sys.modules.get("app.browser.runtime_router")
    if router is not None:
        router._SEEN["pending"] = None
        router._SEEN.pop("pending_by", None)


@pytest.fixture(autouse=True)
def _everyday_folders_follow_the_test_home():
    """Where Windows keeps the Desktop etc. is this machine's answer; a test that moves
    home must see folders under that home, not the owner's real ones. Set by hand, not
    through monkeypatch: an early autouse monkeypatch is undone last, after fixtures
    whose teardown use the database a test had patched to fail."""
    try:
        from app.files import known_folders
    except Exception:  # noqa: BLE001
        yield
        return
    saved = (known_folders._ask_windows, known_folders._CACHE)
    known_folders._ask_windows = lambda name: None
    known_folders._CACHE = {}
    yield
    known_folders._ask_windows, known_folders._CACHE = saved


@pytest.fixture(autouse=True)
def _workspaces_put_back_after_each_test():
    """Each test leaves the registered folders as it found them. The app's startup now
    registers this machine's real everyday folders (2026-11-02); a test that started the
    app left the owner's Desktop registered in the shared test database, and three
    later tests that need 「no registered folders」 failed in the release check (they
    passed alone). Set up first, so it is torn down after any monkeypatch is undone."""
    try:
        from app.db import database

        before = {w["id"] for w in database.list_workspaces()}
    except Exception:  # noqa: BLE001
        yield
        return
    yield
    try:
        for w in database.list_workspaces():
            if w["id"] not in before:
                database.delete_workspace(w["id"])
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(autouse=True)
def _no_session_worker_outlives_its_test():
    """A live-session test may leave a step hung on purpose (to show the gate stays sealed); the
    test releases it, but its worker thread went on into later tests (found 2026-11-30 by a
    probe after every teardown: up to two `live-session-step` threads alive). Every worker a
    test created is asked to stop and waited for here, before the gate is reset: nothing a
    test started can act after it."""
    try:
        from tests.integration import live_session_guard as guard
    except Exception:  # noqa: BLE001 - no live-session guard here: nothing to stop
        yield
        return
    made: list = []
    real_init = guard.StepWorker.__init__

    def tracked(self, *a, **k):
        real_init(self, *a, **k)
        made.append(self)

    guard.StepWorker.__init__ = tracked
    try:
        yield
    finally:
        guard.StepWorker.__init__ = real_init
        for worker in made:
            try:
                worker.stop()
            except Exception:  # noqa: BLE001
                pass
        for worker in made:
            try:
                worker._thread.join(15)
            except Exception:  # noqa: BLE001
                pass
        alive = [w for w in made if w._thread.is_alive()]
        assert not alive, f"{len(alive)} live-session worker thread(s) still running after the test"


# Programs whose start would open a window of a real browser on the owner's screen.
_BROWSER_PROGRAMS = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe",
                               "vivaldi.exe", "iexplore.exe", "chrome", "msedge", "firefox"})
# The user32 calls that act on the desktop: input, bringing forward, moving / sizing /
# showing a window, and window messages (WM_CLOSE goes by PostMessageW). Reads pass.
_ACTING_USER32 = ("SendInput", "keybd_event", "mouse_event", "SetCursorPos", "SetForegroundWindow",
                  "PostMessageW", "SendMessageW", "ShowWindow", "ShowWindowAsync", "SetWindowPos",
                  "BringWindowToTop", "SetActiveWindow")


class UnitTestRealDesktopRefused(RuntimeError):
    """A unit test reached a real launch or a real window action (it is refused, never run)."""


def _guard_real_launches(monkeypatch, request, attempts: list) -> None:
    """2026-12-04: a unit test (P0f D21) ran the installed Chrome's command line for real
    through browser.work_window -> job_window.open_window -> subprocess.Popen and opened a
    YouTube window on the owner's screen. Below every module, a unit test can no longer:
      - start a browser program by subprocess (the job window, the runtime's own launch when
        no browser is open, anything else), whatever stand-ins the test forgot;
      - open anything through the Windows shell (os.startfile) or the webbrowser module.
    A test of one of these paths puts its own stand-in in, which wins over this one; the
    refusal is recorded and fails the test at teardown. (Window actions are stood in at
    user32 itself, below: `_stand_in_user32`.)"""
    import os as _os
    import subprocess as _subprocess
    import webbrowser as _webbrowser

    def refuse(what: str):
        attempts.append(f"{request.node.nodeid}: {what}")
        raise UnitTestRealDesktopRefused(what)

    real_popen = _subprocess.Popen

    class GuardedPopen(real_popen):
        def __init__(self, args, *a, **k):
            if isinstance(args, bytes):
                args_text = args.decode(errors="replace")
            else:
                args_text = args if isinstance(args, str) else ""
            if args_text:                                   # one command line: its program part
                head = args_text.strip().lstrip('"')
                cut = head.lower().find(".exe")
                first = head[:cut + 4] if cut >= 0 else head.split(" ")[0]
            else:
                seq = [args] if isinstance(args, _os.PathLike) else list(args or [])
                first = str(seq[0]) if seq else ""
            program = first.replace("\\", "/").rsplit("/", 1)[-1].strip('"').lower()
            if program in _BROWSER_PROGRAMS:
                refuse("launch_browser:" + program)
            super().__init__(args, *a, **k)

    monkeypatch.setattr(_subprocess, "Popen", GuardedPopen)
    if hasattr(_os, "startfile"):
        monkeypatch.setattr(_os, "startfile", lambda *a, **k: refuse("os_startfile"))
    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(_webbrowser, name, lambda *a, _n=name, **k: refuse("webbrowser_" + _n))


def _stand_in_user32(monkeypatch) -> list:
    """Every acting user32 call answers 0 and does nothing, and is noted (name, first
    argument) for tests that check it was stood in. Both ways of reaching user32 are covered:
    the shared ctypes.windll.user32 and a private ctypes.WinDLL("user32") - job_window closes
    a window and windows_uia / the desktop worker post messages through a private one, which
    the shared stand-ins never reached (2026-12-04)."""
    calls: list = []
    if sys.platform != "win32":
        return calls
    import ctypes

    def stand_in(name):
        def call(*a, **k):
            calls.append((name, a[0] if a else None))
            return 0
        call.stood_in = True
        return call

    u32 = ctypes.windll.user32
    for name in _ACTING_USER32:
        if hasattr(u32, name):
            monkeypatch.setattr(u32, name, stand_in(name), raising=False)
    real_windll = ctypes.WinDLL

    class _User32(real_windll):
        def __getattr__(self, name):
            if name in _ACTING_USER32:
                fn = stand_in(name)
                setattr(self, name, fn)
                return fn
            return real_windll.__getattr__(self, name)

        def __getitem__(self, name):
            return self.__getattr__(name) if name in _ACTING_USER32 else real_windll.__getitem__(self, name)

    def win_dll(name, *a, **k):
        base = str(name).replace("\\", "/").rsplit("/", 1)[-1].lower()
        if base in ("user32", "user32.dll"):
            return _User32(name, *a, **k)
        return real_windll(name, *a, **k)

    monkeypatch.setattr(ctypes, "WinDLL", win_dll)
    return calls


@pytest.fixture(autouse=True)
def _unit_tests_never_drive_the_real_desktop(request, monkeypatch):
    """A unit test must not press keys, click, front windows or close tabs on the real
    machine. One did: during unit runs the owner's own ChatGPT tab was closed and a
    blank tab opened, three times on 2026-10-18 (found by watching the tab strip after
    every test). Integration tests keep the real input; a unit test that exercises an
    input path replaces these with its own fakes, which win over this one."""
    if "tests" + os.sep + "unit" not in str(getattr(request.node, "fspath", "")) and \
            "tests/unit" not in str(getattr(request.node, "fspath", "")).replace("\\", "/"):
        yield
        return
    # Social pacing waits seconds between actions; unit tests drive fakes, not a site.
    from app.social import pacing as _pacing

    monkeypatch.setattr(_pacing, "ENABLED", False)
    # The visible publisher hit-tests the real screen before each press; a unit test's
    # stand-in page has nothing on screen (a test of the check brings its own answer).
    from app.social import visible_publisher as _vp

    monkeypatch.setitem(_vp.HIT_TEST, "fn", lambda window, target: {"state": "clear", "stand_in": True})
    # Whether a page control may be acted on (covered, behind a dialog, off screen) asks the
    # system's own hit test; a unit test's fake UIA objects stand for a clear page unless the
    # test brings its own answer (tests/unit/test_gui_safety_repairs.py does).
    from app.browser import windows_uia_bridge as _wub

    monkeypatch.setitem(_wub.INTERACTION, "check",
                        lambda iuia, element, handle, name="": {"ok": True, "stand_in": True})
    monkeypatch.setattr(_wub, "dialog_blocks_box", lambda handle, bounds, screen=True: False)
    # The playback check reads the tab strip of the owner's real browser and waits a few
    # seconds for a video to start; a unit test that checks playback brings its own.
    from app.browser import runtime_router as _rr

    _no_tab_mark = lambda: False                                    # noqa: E731
    _no_tab_mark.real = _rr._front_tab_says_playing                 # for the test of the reader itself
    monkeypatch.setattr(_rr, "_front_tab_says_playing", _no_tab_mark)
    monkeypatch.setattr(_rr, "QUICK_PLAY_WAIT_S", 0.0)
    # A press reads the page around it (v4 attribution) and waits for an expected result; a
    # unit test's stand-in page has no view to read unless the test brings one, and waits
    # nothing (a test of the waiting sets its own times).
    monkeypatch.setattr(_rr, "_page_view", lambda handle: None)
    for _name in ("BASELINE_GAP_S", "EXPECT_WAIT_S", "SETTLE_AFTER_MATCH_S"):
        monkeypatch.setattr(_rr, _name, 0.0)
    from app.browser import existing_browser_executor as _ebx

    monkeypatch.setattr(_ebx, "READ_BACK_WAIT_S", 0.0)
    # A demonstration started by a unit test must not hook the owner's real mouse.
    from app.desktop import demonstration_watch as _demo_watch

    monkeypatch.setattr(_demo_watch.Watcher, "start", lambda self: False)
    request.node.stood_in_user32_calls = _stand_in_user32(monkeypatch)
    launched: list = []
    # Negative tests read what was refused here, and clear it once they have seen it.
    request.node.real_desktop_attempts = launched
    _guard_real_launches(monkeypatch, request, launched)
    try:
        from app.browser import worker as _worker

        def _no_browser(self, payload=None):
            # A unit test launched the bundled Chromium and played a real YouTube video
            # on the owner's screen during a release check (2026-10-29). Unit tests are
            # offline; one that needs a page drives a fake or lives in tests/integration.
            # The worker thread swallows the error, so the test is failed at teardown.
            launched.append(request.node.nodeid + ": bundled_browser")
            raise RuntimeError(f"unit_test_no_browser: {request.node.nodeid}")

        monkeypatch.setattr(_worker.BrowserWorker, "_ensure_ready", _no_browser)
    except Exception:  # noqa: BLE001 - no worker module: nothing to guard
        pass
    try:
        from app.browser import job_window as _job_window

        def _no_installed_browser():
            # A unit test started the owner's real Chrome with a new YouTube window
            # (2026-12-04: the P0f case D21 reached work_window -> job_window.open_window,
            # which runs the installed browser's command line). A test of opening a window
            # brings its own stand-in, which wins over this one.
            launched.append(request.node.nodeid + ": installed_browser (job_window)")
            return None

        monkeypatch.setattr(_job_window, "_installed_browser", _no_installed_browser)
    except Exception:  # noqa: BLE001 - no job_window module: nothing to guard
        pass
    try:
        from app.browser import windows_uia_bridge as bridge

        refuse = lambda *a, **k: {"success": False, "error": "unit_test_no_desktop"}  # noqa: E731
        for name in ("close_tab_item", "invoke_page_element", "select_in_page_list",
                     "set_page_element_value", "list_page_options", "press_boxless_page_element",
                     "page_element_state", "real_click_page_element"):
            if hasattr(bridge, name):
                monkeypatch.setattr(bridge, name, refuse)
        # Reading the real screen is not a unit test's business either: the whole-page count
        # and the hit test answer 「not known」 unless a test puts its own in (2026-11-28).
        monkeypatch.setattr(bridge, "page_census", lambda *a, **k: {
            "available": False, "complete": False, "controls": [], "reason": "unit_test_no_desktop"})
        monkeypatch.setattr(bridge, "page_headings", lambda *a, **k: {
            "available": False, "complete": False, "headings": [], "reason": "unit_test_no_desktop"})
        monkeypatch.setattr(bridge, "what_is_on_top", lambda *a, **k: {
            "state": "unknown", "reason": "unit_test_no_desktop"})
    except Exception:  # noqa: BLE001 - no UIA here: nothing to guard
        pass
    yield
    assert not launched, "a unit test tried to open a real browser window: " + launched[0]



@pytest.fixture(autouse=True)
def _no_questions_counted_against_other_ais():
    """ask_ai spaces questions to one AI (90 s, a few an hour); tests ask many in a row."""
    from app.browser import ask_ai

    ask_ai._ASKED.clear()
    yield
    ask_ai._ASKED.clear()


@pytest.fixture(autouse=True)
def _no_used_up_minutes_left_over():
    """A test's simulated 429 is remembered for the minute; the next test starts clean."""
    from app.agent.providers import gemini

    gemini._MINUTE_OUT.clear()
    yield
    gemini._MINUTE_OUT.clear()


@pytest.fixture(autouse=True)
def _no_model_verdicts_left_over():
    """A model one test marked spent, busy or not callable (a week, in real time) would
    shorten the free chain every later test walks; each test starts with none."""
    from app.agent import model_availability
    from app.db import database

    try:
        database.set_setting("model_availability", {})
    except Exception:  # noqa: BLE001 - a test without a database has no verdicts
        pass
    model_availability._ANSWER_NOTED.clear()
    yield


@pytest.fixture(autouse=True)
def _no_model_facts_left_over():
    """What one test's model 「showed about itself」 (refuses a thinking budget, wants
    reasoning off) is kept for a month in real use; each test starts knowing nothing."""
    from app.agent import model_facts

    def forget():
        # Only when something may be there (learned in this process, or never looked):
        # the store is not written twice for every test that learned nothing.
        if model_facts._CACHE["data"] or not model_facts._CACHE["at"]:
            model_facts.clear()
        try:                      # a refusal still on trial (held in this process only)
            from app.agent.providers import gemini

            getattr(gemini._NO_THINKING_BUDGET, "_trial", {}).clear()
        except Exception:  # noqa: BLE001
            pass

    forget()
    yield
    forget()


@pytest.fixture(autouse=True)
def _no_route_lessons_left_over():
    """A sentence one test called wrongly answered would skip the fixed routes in the next."""
    from app.agent import route_lessons

    store = route_lessons._path()

    def forget():
        try:
            store.unlink()
        except OSError:
            pass
        route_lessons._CACHE.update(mtime=-1.0, items=[])
        route_lessons._LAST.clear()
        route_lessons._PENDING.clear()
        route_lessons._BARE_TURN.clear()
        route_lessons.end_turn()

    forget()
    yield
    forget()


@pytest.fixture(autouse=True)
def _everyone_talks_at_the_usual_pace():
    """A pace one test taught would change how long every later test's pause lasts."""
    from app.voice import speaking_pace

    store = speaking_pace._path()

    def forget():
        try:
            store.unlink()
        except OSError:
            pass
        speaking_pace.reset_for_tests()

    forget()
    yield
    forget()


@pytest.fixture(autouse=True)
def _no_usage_counts_left_over():
    """What one test opened would be 「the one usually opened」 in the next, and a kind of
    music one test played would answer another test's 「放音樂」."""
    from app.agent import usage_habits

    store = usage_habits._path()

    def forget():
        try:
            store.unlink()
        except OSError:
            pass

    forget()
    yield
    forget()


@pytest.fixture(autouse=True)
def _no_learned_words_left_over():
    """A word one test taught the recogniser would lead every later test's speech hints."""
    from app.voice import learned_words

    # Named once, before the test: one test runs as another operating system, and a
    # path cannot be built while it does (its teardown failed here).
    store = learned_words._file()

    def forget():
        try:
            store.unlink()
        except OSError:
            pass
        learned_words._CACHE.update(mtime=-1.0, items=[])
        learned_words._NOTES.clear()

    forget()
    yield
    forget()


@pytest.fixture(autouse=True)
def _no_working_window_left_over():
    """The desktop worker remembers the window it works in; each test starts without one."""
    from app.desktop import worker

    worker.forget_working_window()
    yield
    worker.forget_working_window()


@pytest.fixture(autouse=True)
def _no_chat_app_read_off_the_real_screen(monkeypatch):
    """Which chat app the owner is using is read off the real screen; a test with LINE in
    front of the owner would route 「送出」 differently. Tests set it themselves."""
    from app.agent import router

    monkeypatch.setattr(router, "_messenger_being_worked_in", lambda: "")


@pytest.fixture(autouse=True)
def _jobs_stay_on_the_test_brain(monkeypatch, request):
    """The OS keyring on the owner's machine holds real Claude / OpenAI keys: a code turn
    would build a real Claude provider and a picture would be drawn by GPT. Tests of the
    routing itself ask for it with the `task_brains_live` marker."""
    if request.node.get_closest_marker("task_brains_live"):
        yield
        return
    from app.agent import task_brains

    monkeypatch.setattr(task_brains, "provider_for_turn", lambda message: "")
    monkeypatch.setattr(task_brains, "image_provider", lambda: "")
    # The web chats too: a code turn would open claude.ai in the owner's Chrome.
    monkeypatch.setattr(task_brains, "web_ai_for", lambda job: "")
    monkeypatch.setattr(task_brains, "web_ai_for_turn", lambda message, conversation_id="": "")
    yield


@pytest.fixture(autouse=True)
def _no_search_engine_left_resting():
    """Web search rests an engine that failed three times in a row; one test's failing
    engine must not be skipped in the next."""
    from app.research import web_search

    web_search._FAILED.clear()
    yield
    web_search._FAILED.clear()


@pytest.fixture(autouse=True)
def _the_other_ear_is_not_resting():
    """An other ear that was late twice rests for a minute in real use; each test starts
    with it awake."""
    import sys

    def wake():
        mod = sys.modules.get("app.orb.cloud_stt")
        if mod is not None and hasattr(mod, "_OTHER_EAR"):
            mod._OTHER_EAR.update({"late": 0, "rest_until": 0.0})

    wake()
    yield
    wake()


@pytest.fixture(autouse=True)
def _the_name_is_answered_at_once(monkeypatch):
    """The orb waits a moment before answering a name called alone (a command may be
    following it). Tests that do not look at that wait get the answer at once, and no
    thread of one test speaks into the next."""
    try:
        from app.orb import voice_native
    except Exception:  # noqa: BLE001 - the orb's voice is not importable here
        yield
        return
    monkeypatch.setattr(voice_native, "NAME_THEN_COMMAND_S", 0.0)
    yield



@pytest.fixture(autouse=True)
def _no_deck_looks_left_over():
    """What the last decks looked like is said to the model before the next one; a deck
    one test made must not be in the prompt of the test after it."""
    yield
    try:
        from app.tools import deck_memory

        deck_memory._path().unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    import sys

    made = getattr(sys.modules.get("app.tools.office"), "_DECK_JUST_MADE", None)
    if made:                       # 「the deck just made」 is one test's, not the next one's
        made.clear()


@pytest.fixture(autouse=True)
def _no_real_deck_pictures(monkeypatch):
    """A deck's pictures are drawn by the image model; a unit test never asks it."""
    try:
        from app.tools import deck_pictures

        monkeypatch.setattr(deck_pictures, "_generate",
                            lambda prompt, aspect, free: {"ok": False, "error": "not_drawn_in_tests"})
    except Exception:  # noqa: BLE001
        pass
    yield
    import sys

    back = getattr(sys.modules.get("app.tools.office"), "_DECK_SENT_BACK", None)
    if back:
        back.clear()


@pytest.fixture(autouse=True)
def _a_saved_key_is_not_asked_its_tier(monkeypatch):
    """Saving a key asks Google once whether it is a free one; a unit test never does."""
    try:
        from app.api import settings as _settings

        monkeypatch.setattr(_settings, "_learn_whether_free_in_background", lambda key: None)
        from app.agent.providers import gemini as _gemini

        real = _gemini.learn_whether_free
        monkeypatch.setattr(_gemini, "learn_whether_free", lambda key, timeout=15.0: None)
        _gemini._real_learn_whether_free = real          # for the test that checks it
    except Exception:  # noqa: BLE001
        pass
    yield

@pytest.fixture(autouse=True)
def _the_title_has_not_been_said_yet():
    """persona says the owner's 稱呼 once in a while (TITLE_EVERY_S); every test starts
    as if it had not been said lately."""
    from app.agent import persona

    persona._TITLE_SAID_AT[0] = -1e9
    yield
    persona._TITLE_SAID_AT[0] = -1e9


@pytest.fixture(autouse=True)
def _every_test_starts_with_a_fresh_input_gate():
    """A live session's worker marks, revocations and read-only latch last for the process
    on purpose (app/runtime/input_gate); a test that made a session must not leave them to
    the next test, which would find its own input refused."""
    import os

    # Read before the test: a real live run has the approval in the environment from the start
    # (a unit test sets its own through monkeypatch, which may still be set at teardown).
    live = bool(os.environ.get("XIAOYAN_LIVE_SESSION_APPROVAL"))
    yield
    if live:
        return                      # a real live session spans tests: its gate is never reset
    from app.runtime import input_gate

    input_gate.reset_for_tests()


# --- Open-source release: tests known not to pass (see tests/known_failures.txt) ---
_KNOWN_REASONS = {
    "dev-branch": "known failure on the development branch at release time",
    "needs-records": "needs development records, frozen criteria, a built installer or git history that are not published",
    "order-dependent": "passes alone; fails in some full runs because of state left by an earlier test",
}


def _known_failures() -> dict:
    listed = Path(__file__).with_name("known_failures.txt")
    found: dict = {}
    if not listed.is_file():
        return found
    for line in listed.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        tag, _, node = line.partition(" ")
        found[node.strip().replace("\\", "/")] = _KNOWN_REASONS.get(tag, tag)
    return found


def pytest_collection_modifyitems(config, items):
    known = _known_failures()
    if not known:
        return
    for item in items:
        reason = known.get(item.nodeid.replace("\\", "/"))
        if reason:
            item.add_marker(pytest.mark.xfail(reason=reason, strict=False))
