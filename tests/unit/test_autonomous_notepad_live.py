"""The first autonomous Windows task's runner (scripts/autonomous_notepad_live.py): what it
judges, and what its isolation policy lets through. Offline: no window, no model."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("autonomous_notepad_live", ROOT / "scripts" / "autonomous_notepad_live.py")
live = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(live)

TEXT = live.EXPECTED_TEXT


def _steps(*tools, ok=True):
    return [{"tool": t, "success": ok} for t in tools]


# ---- the verdict ------------------------------------------------------------------------------
def test_done_by_operating_notepad_is_a_pass():
    v = live.judge(_steps("desktop_open_app", "desktop_type_text", "desktop_save_as"),
                   TEXT.encode("utf-8"), interventions=[], stopped="")
    assert v["result"] == "PASS" and v["content_exact"] and v["operated_the_program"]


@pytest.mark.parametrize("data", [TEXT.encode("utf-8-sig"), TEXT.encode("utf-16"), TEXT.encode("cp950"),
                                  (TEXT + "\r\n").encode("utf-8")])
def test_whatever_encoding_notepad_chose_is_read(data):
    assert live.decode_saved(data).strip("\r\n") == TEXT


def test_a_file_written_without_the_program_is_not_autonomous_ui_work():
    v = live.judge(_steps("desktop_open_app", "file_write"), TEXT.encode("utf-8"), interventions=[], stopped="")
    assert v["result"] == "FAIL" and v["wrote_files_directly"] == ["file_write"] and not v["operated_the_program"]


def test_wrong_content_no_file_an_intervention_or_a_stop_are_never_a_pass():
    steps = _steps("desktop_open_app", "desktop_type_text", "desktop_save_as")
    assert live.judge(steps, "今天完成小言測試".encode(), interventions=[], stopped="")["result"] == "FAIL"
    assert live.judge(steps, None, interventions=[], stopped="")["result"] == "FAIL"
    assert live.judge(steps, TEXT.encode(), interventions=[{"kind": "confirmation_asked"}],
                      stopped="")["result"] == "NEEDED_INTERVENTION"
    assert live.judge(steps, TEXT.encode(), interventions=[], stopped="owner_input:mouse")["result"] == "STOPPED"


def test_failed_steps_do_not_count_as_operating_the_program():
    steps = _steps("desktop_open_app") + _steps("desktop_type_text", "desktop_save_as", ok=False)
    assert not live.judge(steps, TEXT.encode(), interventions=[], stopped="")["operated_the_program"]


# ---- the isolation policy ---------------------------------------------------------------------
STARTED = 1000.0


@pytest.fixture
def world(tmp_path):
    """Window 10 is the owner's (an old process), 20 Notepad the run started, 30 its dialog,
    40 a Chrome the run started (never the run's to operate)."""
    windows = {"10": (5, "explorer.exe", 10.0), "20": (6, "notepad.exe", 1001.0),
               "30": (6, "notepad.exe", 1001.0), "40": (7, "chrome.exe", 1002.0)}
    created = {pid: c for pid, _n, c in windows.values()}
    info = lambda h: {"process_id": windows[str(h)][0], "process_name": windows[str(h)][1]} if str(h) in windows else {}
    iso = live.Isolation(STARTED, str(tmp_path / "test_files"), info=info, created=lambda pid: created.get(pid, 0.0))

    class Worker:
        class _REGISTRY:
            _window_handle = ""

        front = "20"
        working = "20"

        @classmethod
        def working_window(cls):
            return {"handle": cls.working} if cls.working else {}

        class win:
            @staticmethod
            def get_foreground():
                return {"window_handle": Worker.front}

    sent, cancelled = [], []

    def execute(cmd, payload=None):
        sent.append((cmd, dict(payload or {})))
        if cmd == "list_windows":
            return {"success": True, "windows": [{"window_handle": h, "title": "t" + h} for h in windows]}
        if cmd == "get_active_window":
            return {"success": True, "window_handle": Worker.front, "title": "front"}
        return {"success": True}

    run = live.guard_desktop(execute, iso, worker=Worker, cancel=lambda: cancelled.append(1))
    return iso, Worker, run, sent, cancelled


def test_the_runs_own_notepad_and_its_dialog_may_be_operated(world):
    iso, w, run, sent, _ = world
    w.front = "10"            # the launcher's console still in front: keys go to the working window
    assert run("type_text", {"text": "x"})["success"]
    assert run("press_key", {"key": "ctrl+s", "window_handle": "30"})["success"]
    assert run("snapshot", {})["success"] and run("open_app", {"app_name": "記事本"})["success"]
    assert [c for c, _ in sent] == ["type_text", "press_key", "snapshot", "open_app"] and not iso.stop_reason


@pytest.mark.parametrize("command, payload, front, working", [
    ("type_text", {"text": "x"}, "10", ""),                      # no working window, the owner's in front
    ("type_text", {"text": "x", "window_handle": "10"}, "20", "20"),   # aimed at the owner's window
    ("click", {"element_ref": "d1"}, "20", "20"),                # a snapshot of the owner's window
    ("focus_window", {"window_handle": "10"}, "20", "20"),
    ("snapshot", {"window_handle": "40"}, "20", "20"),           # a browser the run started is not the run's
])
def test_anything_on_a_window_not_of_this_run_stops_the_run(world, command, payload, front, working):
    iso, w, run, sent, cancelled = world
    w.front, w.working = front, working
    if command == "click":
        w._REGISTRY._window_handle = "10"
    out = run(command, payload)
    assert out["error_type"] == "outside_this_test" and sent == [] and cancelled and iso.stop_reason
    assert run("open_app", {"app_name": "記事本"})["error_type"] == "outside_this_test", "nothing after a stop"


def test_no_screenshot_and_no_folder_outside_the_test(world, tmp_path):
    iso, w, run, sent, _ = world
    assert run("screenshot", {})["error_type"] == "outside_this_test"
    assert run("open_path", {"path": str(tmp_path / "elsewhere.txt")})["error_type"] == "outside_this_test"
    assert run("open_path", {"path": str(tmp_path / "test_files" / "a.txt")})["success"]
    assert [c for c, _ in sent] == ["open_path"]


def test_the_owners_windows_are_never_shown_to_the_model(world):
    iso, w, run, sent, _ = world
    listed = run("list_windows", {})["windows"]
    assert [x["window_handle"] for x in listed] == ["20", "30"]
    w.front = "10"
    active = run("get_active_window", {})
    assert active["window_handle"] == "" and "不是這次測試" in active["title"]


def test_a_file_dialog_is_filled_only_for_the_runs_program_inside_the_test_folder(world, tmp_path):
    iso, *_ = world
    filled = []
    fill = live.guard_dialog_fill(lambda h, p, **k: filled.append((h, p)) or {"filled": True}, iso)
    inside = str(tmp_path / "test_files" / live.EXPECTED_NAME)
    assert fill("30", inside)["filled"]
    assert fill("30", str(tmp_path / "Desktop" / live.EXPECTED_NAME))["reason"] == "outside_this_test"
    assert filled == [("30", inside)] and iso.stop_reason == "file_dialog_outside_this_test"


def test_the_runner_holds_no_sequence_of_operations():
    """The harness supplies the goal and the policy; the steps are the agent's."""
    source = (ROOT / "scripts" / "autonomous_notepad_live.py").read_text(encoding="utf-8")
    for call in ('execute("open_app"', 'execute("type_text"', 'execute("press_key"', "fill_file_dialog(",
                 'run_tool("desktop_', "keyboard.send_text", "SendInput"):
        assert call not in source.replace("guard_dialog_fill(", "").replace("windows_uia.fill_file_dialog = ", ""), call


# ---- the model budget -------------------------------------------------------------------------
MODEL = live.PINNED_MODEL
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:streamGenerateContent?alt=sse"
PIN, POUT = live.PRICE_PER_MTOK


def test_the_pinned_model_and_its_official_price():
    assert MODEL == "gemini-3.8-flash" and live.PRICE_PER_MTOK == (0.75, 3.75)
    assert live.pricing_problem("2026-12-03", (0.75, 3.75)) == ""
    assert live.pricing_problem("2026-12-31", (0.75, 3.75)) == ""
    assert "not_valid_on" in live.pricing_problem("2027-01-01", (0.75, 3.75))       # 1.50 / 7.50 then
    assert "differs" in live.pricing_problem("2026-12-03", (0.30, 2.50))
    assert "differs" in live.pricing_problem("2026-12-03", None)


def test_xiaoyans_own_table_agrees_with_the_official_price():
    from app.agent import model_router

    assert live.pricing_problem("2026-12-03", model_router.price_per_mtok(MODEL)) == ""


@pytest.mark.parametrize("version,ok", [
    ("gemini-3.8-flash", True), ("models/gemini-3.8-flash", True), ("gemini-3.8-flash-001", True),
    ("gemini-3.8-flash-lite", False), ("gemini-3.5-flash", False), ("gemini-3.8-flash-tts", False), ("", False)])
def test_which_answering_model_counts_as_the_pinned_one(version, ok):
    assert live.model_version_ok(version) is ok


def _gate(**kw):
    halts = []
    gate = live.SpendGate(MODEL, live.PRICE_PER_MTOK, limit_usd=kw.get("limit", 0.75),
                          max_calls=kw.get("calls", 20), time_limit_s=kw.get("time_limit"),
                          clock=kw.get("clock", lambda: 0.0), on_halt=halts.append)
    return gate, halts


def _body(n_bytes=1000, out_cap=8192, budget=0, tag="a"):
    import json as _json

    cfg = {"maxOutputTokens": out_cap}
    if budget is not None:
        cfg["thinkingConfig"] = {"thinkingBudget": budget}
    pad = "x" * max(0, n_bytes - 100)
    return _json.dumps({"contents": [{"role": "user", "parts": [{"text": tag + pad}]}],
                        "generationConfig": cfg}).encode()


def _answer(prompt=100, out=50, thoughts=0, total=None, version=MODEL, sse=True):
    import json as _json

    usage = {"promptTokenCount": prompt, "candidatesTokenCount": out, "thoughtsTokenCount": thoughts,
             "totalTokenCount": prompt + out + thoughts if total is None else total}
    chunks = [{"candidates": [{"content": {"parts": [{"text": "好"}]}}], "modelVersion": version},
              {"candidates": [{"content": {"parts": [{"text": "。"}]}}], "usageMetadata": usage,
               "modelVersion": version}]
    if not sse:
        return _json.dumps(chunks[-1]).encode()
    return "".join("data: " + _json.dumps(c) + "\r\n\r\n" for c in chunks).encode()


def test_only_the_pinned_model_and_only_its_generate_calls_go_out():
    gate, _ = _gate()
    for url in (URL.replace("gemini-3.8-flash", "gemini-3.5-flash"),            # another model
                URL.replace("gemini-3.8-flash", "gemini-3.8-flash-lite"),
                "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
                "https://example.com/v1beta/models/gemini-3.8-flash:generateContent"):
        with pytest.raises(live.Refused):
            gate.before(url, _body())
    assert gate.before(URL, _body())["n"] == 1 and len(gate.calls) == 1


def test_the_next_call_is_bounded_by_its_bytes_its_output_cap_and_its_thinking():
    gate, _ = _gate()
    body = _body(100_000, 8192, budget=0)
    call = gate.before(URL, body)
    assert call["thinking_allowance"] == live.THINKING_ALLOWANCE_WHEN_OFF
    assert call["bound_usd"] == pytest.approx((len(body) * PIN + (8192 + 8192) * POUT) / 1e6, rel=1e-5)
    gate.observe(call, 200, _answer())
    call2 = gate.before(URL, _body(1000, 8192, budget=None, tag="b"))      # thinks with no budget
    assert call2["thinking_allowance"] == live.DEFAULT_OUTPUT_BOUND
    gate.observe(call2, 200, _answer())
    call3 = gate.before(URL, b'{"contents": [3]}')                          # no output cap stated
    assert call3["output_cap"] == live.DEFAULT_OUTPUT_BOUND


def test_the_cost_is_read_from_the_response_thinking_tokens_included():
    gate, halts = _gate()
    call = gate.before(URL, _body(60_000))
    gate.observe(call, 200, _answer(prompt=20_000, out=300, thoughts=700))
    assert call["usage"]["billable_output"] == 1000 and call["model_version"] == MODEL
    assert call["cost_usd"] == pytest.approx((20_000 * PIN + 1000 * POUT) / 1e6)
    assert gate.spent() == pytest.approx(call["cost_usd"]) and not halts


def test_tokens_the_total_holds_beyond_the_parts_are_charged_as_output():
    gate, _ = _gate()
    call = gate.before(URL, _body(60_000))
    gate.observe(call, 200, _answer(prompt=20_000, out=300, thoughts=0, total=20_500))
    assert call["usage"]["unexplained_in_total"] == 200 and call["usage"]["billable_output"] == 500


def test_a_request_without_a_read_usage_is_charged_its_whole_bound():
    gate, halts = _gate()
    call = gate.before(URL, _body(60_000))
    gate.observe(call, 503, b'{"error": {"code": 503, "status": "UNAVAILABLE"}}')   # reached Google, refused
    assert call["cost_usd"] is None and gate.spent() == pytest.approx(call["bound_usd"]) and not halts
    call2 = gate.before(URL, _body(60_000, tag="b"))
    gate.observe(call2, None, b"")                                         # no response at all
    assert gate.spent() == pytest.approx(call["bound_usd"] + call2["bound_usd"])
    assert len(gate.calls) == 2                                            # both count toward the limit


@pytest.mark.parametrize("answer,why", [
    (b'data: {"candidates": []}\r\n\r\n', "usage_not_reported"),
    (_answer(version=""), "model_version_not_reported"),
    (_answer(version="gemini-3.5-flash"), "answered_by_another_model"),
    (_answer(thoughts=live.THINKING_ALLOWANCE_WHEN_OFF + 1), "thinking_beyond_its_bound"),
    (_answer(out=8192 + live.THINKING_ALLOWANCE_WHEN_OFF + 1), "output_beyond_its_bound"),
    (_answer(prompt=10_000_000), "input_beyond_its_bound"),
])
def test_accounting_that_cannot_be_trusted_halts_every_later_request(answer, why):
    gate, halts = _gate()
    call = gate.before(URL, _body(60_000))
    gate.observe(call, 200, answer)
    assert halts and halts[0].startswith(why) and gate.halted.startswith(why)
    with pytest.raises(live.Refused, match="halted"):
        gate.before(URL, _body(60_000, tag="b"))


def test_the_budget_refuses_a_call_whose_bound_does_not_fit():
    gate, _ = _gate(limit=0.10)
    call = gate.before(URL, _body(20_000))                                 # bound ~0.076
    gate.observe(call, 200, _answer(prompt=6_000, out=100))                # cost ~0.0049
    with pytest.raises(live.Refused, match="budget"):
        gate.before(URL, _body(50_000, tag="b"))                           # 0.0049 + ~0.099 > 0.10
    gate2, _ = _gate(limit=0.10)
    open_one = gate2.before(URL, _body(20_000))
    gate2.observe(open_one, None, b"")                                     # unread: whole bound counts
    with pytest.raises(live.Refused, match="budget"):
        gate2.before(URL, _body(20_000, tag="b"))


def test_no_resend_no_overlap_a_call_limit_and_a_time_limit():
    gate, _ = _gate()
    first = gate.before(URL, _body(tag="a"))
    with pytest.raises(live.Refused, match="still open"):
        gate.before(URL, _body(tag="b"))                                   # one at a time
    gate.observe(first, 400, b"")
    with pytest.raises(live.Refused, match="resend"):
        gate.before(URL, _body(tag="a", budget=None))                      # same request, settings changed
    gate3, _ = _gate(calls=2)
    for tag in "ab":
        gate3.observe(gate3.before(URL, _body(tag=tag)), 200, _answer())
    with pytest.raises(live.Refused, match="call limit"):
        gate3.before(URL, _body(tag="c"))
    now = [0.0]
    gate4, _ = _gate(time_limit=280, clock=lambda: now[0])
    now[0] = 281.0
    with pytest.raises(live.Refused, match="time limit"):
        gate4.before(URL, _body())


@pytest.fixture
def network(monkeypatch):
    """The real httpx / urllib / socket entry points, put back after the test."""
    import socket
    import urllib.request

    import httpx

    monkeypatch.setattr(httpx.Client, "send", httpx.Client.send)
    monkeypatch.setattr(urllib.request, "urlopen", urllib.request.urlopen)
    monkeypatch.setattr(socket, "create_connection", socket.create_connection)
    monkeypatch.setattr(socket.socket, "connect", socket.socket.connect)
    return httpx


def test_a_streamed_answer_is_read_back_into_the_gate_through_real_httpx(network):
    httpx = network
    gate, halts = _gate()
    log = []
    live.install_network_gate(gate, log)
    sent = []

    class Arriving(httpx.SyncByteStream):          # a stream that is read as it arrives
        def __init__(self, data):
            self.data, self.closed = data, False

        def __iter__(self):
            for i in range(0, len(self.data), 37):
                yield self.data[i:i + 37]

        def close(self):
            self.closed = True

    def google(request):
        sent.append(request)
        data = _answer(prompt=900, out=40, thoughts=10)
        if b"streamGenerateContent" in bytes(str(request.url), "ascii"):
            return httpx.Response(200, stream=Arriving(data))
        return httpx.Response(200, content=data)

    with httpx.Client(transport=httpx.MockTransport(google)) as client:
        with client.stream("POST", URL, content=_body(2000)) as resp:
            lines = [ln for ln in resp.iter_lines() if ln.startswith("data:")]
    assert len(sent) == 1 and len(lines) == 2
    call = gate.calls[0]
    assert call["state"] == "closed" and call["usage"]["billable_output"] == 50 and not halts
    with httpx.Client(transport=httpx.MockTransport(google)) as client:
        assert client.post(URL.replace("streamGenerateContent?alt=sse", "generateContent"),
                           content=_body(2000, tag="b")).status_code == 200
    assert gate.calls[1]["usage"]["promptTokenCount"] == 900
    with httpx.Client(transport=httpx.MockTransport(google)) as client:
        with pytest.raises(live.Refused):
            client.get("https://example.com/")
    assert len(sent) == 2 and any(e["event"] == "model_call_refused" for e in log)


def test_an_error_answer_through_real_httpx_is_counted_and_charged_its_bound(network):
    httpx = network
    gate, halts = _gate()
    live.install_network_gate(gate, [])

    class Arriving(httpx.SyncByteStream):
        def __iter__(self):
            yield b'{"error": {"code": 503}}'

    def busy(request):
        return httpx.Response(503, stream=Arriving())

    with httpx.Client(transport=httpx.MockTransport(busy)) as client:
        with client.stream("POST", URL, content=_body(2000)) as resp:
            resp.read()
    call = gate.calls[0]
    assert call["status"] == 503 and call["state"] == "closed" and not halts
    assert gate.spent() == pytest.approx(call["bound_usd"])


def test_nothing_else_leaves_through_urllib_or_a_raw_socket(network):
    import socket
    import urllib.request

    gate, _ = _gate()
    log = []
    live.install_network_gate(gate, log)
    with pytest.raises(live.Refused):
        urllib.request.urlopen("https://example.com/", timeout=1)
    with pytest.raises(OSError):
        socket.create_connection(("example.com", 443), timeout=1)
    assert not gate.calls and len(log) == 2


def test_only_notepad_may_be_started(world):
    iso, w, run, sent, _ = world
    assert run("open_app", {"app_name": "小畫家"})["error_type"] == "outside_this_test"
    assert run("open_app", {"app_name": "Notepad"})["success"]


def test_the_brain_stays_on_the_pinned_model_whatever_the_app_sets():
    from app.agent.providers import gemini as gemini_provider

    class Router:
        select_provider = None

    class Retry:
        decide = None

    provider = gemini_provider.GeminiAgentProvider.__new__(gemini_provider.GeminiAgentProvider)
    provider.model = "gemini-3.5-flash"
    live.pin_provider(provider, Router, Retry)
    provider.model = "gemini-3.5-flash"                    # what router._apply_brain does every turn
    provider.model = "gemini-3.1-flash-lite"               # a walk or a race
    assert provider.model == MODEL and isinstance(provider, gemini_provider.GeminiAgentProvider)
    assert provider.pin_refused_models == ["gemini-3.5-flash", "gemini-3.1-flash-lite"]
    assert provider.stay_on_model and provider.step_aside_from_a_stalled_model() == ""
    assert provider.stalled_model_is_alive() is None and provider.hedge() is None
    assert Router.select_provider() == (provider, "") and Retry.decide() is None


# ---- the quiet check before the run (2026-12-03: signed tick count after 24.8 days) ----------
DAY_MS = 86_400_000
WRAP = 2 ** 32


@pytest.mark.parametrize("uptime_ms,last_input,idle", [
    (3 * DAY_MS, 3 * DAY_MS - 7_000, 7.0),                       # 1. normal uptime
    (25 * DAY_MS, 25 * DAY_MS - 6_000, 6.0),                     # 2. past 24.8 days (tick > 2**31)
    (3_027_146_937, 2_975_162_937, 51_984.0),                    # 3. the 35-day reading of the stopped run
    (WRAP + 1_000, WRAP - 4_000, 5.0),                           # 4. input before the 49.7-day wrap, now after
    (WRAP + 1_000, 500, 0.5),                                    # 4. both after the wrap
    (WRAP - 100, WRAP - 2_100, 2.0),                             # 4. just before the wrap
])
def test_the_idle_time_is_read_as_unsigned_ticks(uptime_ms, last_input, idle):
    assert live.idle_seconds_from(uptime_ms, last_input) == pytest.approx(idle)


@pytest.mark.parametrize("uptime_ms,last_input", [
    (10_000, 20_000),                  # an input in the future with no wrap possible: impossible
    (0, 0), (-5, 0), (10_000, -1), (10_000, WRAP), (None, 0), ("5", 0), (10_000, 1.5), (True, 0),
])
def test_an_invalid_or_impossible_reading_is_not_quiet(uptime_ms, last_input):
    assert live.idle_seconds_from(uptime_ms, last_input) is None


def _clock(readings, step=0.2):
    """A fake clock that moves `step` every sleep, and the idle readings in order."""
    now, seen = [0.0], iter(readings)
    return (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + step)), (lambda: next(seen))


def test_new_input_resets_the_wait_and_a_whole_quiet_interval_is_needed():
    clock, sleep, read = _clock([3.0, 4.8, 0.1, 1.0, 2.0, 3.0, 4.0, 4.9, 5.0])
    assert live._quiet_for(5.0, within_s=60, read_idle=read, clock=clock, sleep=sleep) is True
    clock, sleep, read = _clock([4.9] * 400)
    assert live._quiet_for(5.0, within_s=60, read_idle=read, clock=clock, sleep=sleep) is False


def test_a_failed_or_unknown_reading_stops_the_wait_at_once():
    calls = []

    def read():
        calls.append(1)
        return None

    clock, sleep, _ = _clock([])
    assert live._quiet_for(5.0, within_s=60, read_idle=read, clock=clock, sleep=sleep) is False
    assert len(calls) == 1


def test_a_failing_windows_call_is_not_quiet(monkeypatch):
    import ctypes

    def broken(*a, **k):
        raise OSError("call failed")

    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *a, **k: broken)
    assert live._read_idle_seconds() is None


def test_a_windows_call_that_reports_failure_is_not_quiet(monkeypatch):
    import ctypes

    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *a, **k: (lambda *aa, **kk: (lambda *x: 0)))
    assert live._read_idle_seconds() is None
