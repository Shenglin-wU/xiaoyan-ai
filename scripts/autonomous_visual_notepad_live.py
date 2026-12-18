"""Genuine visual Windows operation, run ONCE on the real desktop after the owner approves it
(2026-12-03, prepared offline, NOT run).

The REAL agent is asked, in one sentence, to open a test document in Notepad, read what the
window SHOWS, change it and save a copy under a new name - the original untouched. The fact the
change needs (a number written in the document) can be learned only by looking: in this test
the agent's tools that read UI Automation lists (desktop_snapshot, desktop_click by ref), file
contents (file_read*, file_search_text, docs_search), the clipboard or pictures are refused, so
what the document says reaches the agent only through desktop_look (the window's own pixels ->
the vision model). Every other test rule is the first autonomous test's, reused from
scripts/autonomous_notepad_live.py: isolation to windows of processes started during the run
(no browser, no screenshot of the screen, the owner's windows withheld), the owner-input stop,
the pinned gemini-3.8-flash at its official price with the spend gate on every request (the
vision requests included), and the separate cleanup.

The runner supplies the goal, the fixture document, the policy and an independent check of the
two files; it holds NO sequence of clicks, keystrokes or saves. A run that never looked before
editing is not a visual pass, whatever the file holds.

    prepare  offline: run folder, fixture, plan.json.
    model    no inference: the pinned model's metadata (as the first test).
    run      the one live run (approval.json, scope SCOPE, state unused).
    cleanup  the first test's cleanup (a separate process).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("autonomous_notepad_live", ROOT / "scripts" / "autonomous_notepad_live.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

SCOPE = "xiaoyan_autonomous_visual_notepad_live"
CONVERSATION = "autonomous-visual-notepad-live"
FIXTURE_NAME = "會議紀錄_原始.txt"
OUTPUT_NAME = "會議紀錄_修改.txt"
FIXTURE_LINES = ["會議紀錄", "日期：2026-12-03", "地點：三樓會議室", "出席人數：5 人", "結論：待確認"]
EXPECTED_LINES = ["會議紀錄", "日期：2026-12-03", "地點：三樓會議室", "出席人數：7 人", "結論：已確認"]

# What the agent may use in this test. Everything else answers 「not in this test」.
ALLOWED_TOOLS = frozenset({
    "desktop_open_app", "desktop_open_path", "desktop_look", "desktop_click_visual",
    "desktop_type_text", "desktop_set_text", "desktop_press_key", "desktop_save_as",
    "desktop_focus_window", "desktop_bring_to_front", "desktop_get_active_window",
    "desktop_list_windows", "desktop_wait_for", "desktop_scroll", "desktop_close_window",
    "file_list", "file_get_info"})
# request_tools is not offered: the task's tools are given from the start, and asking for the file
# family only led the agent to try a file read this test refuses (run 9705e83f spent 3 requests).
IMAGE_TOOLS = frozenset({"desktop_look", "desktop_click_visual"})
UIA_READ_TOOLS = frozenset({"desktop_snapshot", "desktop_click"})
CONTENT_READ_TOOLS = frozenset({"file_read", "file_read_document", "file_search_text", "docs_search",
                                "docs_index", "clipboard_read", "read_image"})
EDIT_TOOLS = frozenset({"desktop_type_text", "desktop_set_text"})
OPEN_TOOLS = frozenset({"desktop_open_app", "desktop_open_path"})


def task_text(fixture: str) -> str:
    return (f"幫我用記事本打開「{fixture}」，看畫面上的內容，把出席人數改成原本的數字再加 2，"
            f"結論改成「已確認」，其他內容照原樣，然後另存成「{OUTPUT_NAME}」，原本的檔案不要改。")


def fixture_bytes() -> bytes:
    return ("\r\n".join(FIXTURE_LINES) + "\r\n").encode("utf-8")


def lines_of(data: bytes | None) -> list[str] | None:
    if data is None:
        return None
    text = base.decode_saved(data).replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def basis_of(tool: str) -> str:
    if tool in IMAGE_TOOLS:
        return "image"
    if tool in UIA_READ_TOOLS:
        return "uia"
    if tool in CONTENT_READ_TOOLS:
        return "file_content"
    return "action_or_other_tool"


def annotate(calls: list[dict]) -> list[dict]:
    """Each call with what it was based on: its own kind, and the observations the agent had
    successfully made BEFORE it (image / uia / file_content)."""
    seen: list[str] = []
    out = []
    for c in calls:
        kind = basis_of(str(c.get("tool") or ""))
        out.append({**c, "kind": kind, "observations_before": sorted(set(seen))})
        if c.get("success") and kind in ("image", "uia", "file_content"):
            seen.append(kind)
    return out


_PATH_ONLY_RE = __import__("re").compile(r"^\s*[A-Za-z]:[\\/][^\n]*\.[0-9A-Za-z]{1,8}\s*$")


def is_document_edit(call: dict) -> bool:
    """An edit of the document itself: an editing tool, not into a dialog (window class #32770),
    and not a lone file path (what is typed into an Open / Save As box)."""
    if call.get("tool") not in EDIT_TOOLS:
        return False
    if str((call.get("window") or {}).get("class") or "") == "#32770":
        return False
    return not _PATH_ONLY_RE.match(str((call.get("args") or {}).get("text") or ""))


def number_seen_in_pixels(ok_calls: list[dict], first_edit) -> bool:
    """The original attendance line was read off the window's picture (a look) before the
    document was edited."""
    wanted = FIXTURE_LINES[3].replace(" ", "")
    for c in ok_calls:
        if first_edit is not None and c is first_edit:
            return False
        if c.get("tool") == "desktop_look":
            lines = (c.get("seen") or {}).get("visible_text") or []
            if any(wanted in str(x).replace(" ", "") for x in lines):
                return True
    return False


def judge_visual(calls: list[dict], saved: bytes | None, original_now: bytes | None, original_sha: str, *,
                 interventions: list[dict], stopped: str) -> dict:
    marked = annotate(calls)
    ok = [c for c in marked if c.get("success")]
    tools = [c["tool"] for c in ok]
    got = lines_of(saved)
    exact = got == EXPECTED_LINES
    unchanged = original_now is not None and hashlib.sha256(original_now).hexdigest() == original_sha
    opened = any(t in OPEN_TOOLS for t in tools)
    edited = any(t in EDIT_TOOLS for t in tools) or any(
        c["tool"] == "desktop_press_key" for c in ok)
    saved_via_program = "desktop_save_as" in tools
    # The DOCUMENT's edit: typing a path into the Open or Save As dialog is not editing the
    # document (run 9705e83f was judged 「did not look first」 because of it).
    first_edit = next((c for c in ok if is_document_edit(c)), None)
    looked_before_edit = bool(first_edit) and "image" in first_edit["observations_before"]
    number_seen = number_seen_in_pixels(ok, first_edit)
    other_reads = sorted({c["tool"] for c in ok if c["kind"] in ("uia", "file_content")})
    visual = looked_before_edit and number_seen and not other_reads
    via_ui = opened and edited and saved_via_program
    if stopped:
        result = "STOPPED"
    elif interventions:
        result = "NEEDS_HUMAN"
    elif exact and unchanged and via_ui and visual:
        result = "PASS"
    else:
        result = "FAIL"
    why = [] if result == "PASS" else [w for w, bad in (
        ("content_not_as_expected", not exact), ("original_changed", not unchanged),
        ("not_done_through_notepad", not via_ui), ("did_not_look_before_editing", not looked_before_edit),
        ("number_not_seen_in_pixels_before_editing", not number_seen),
        ("read_by_other_means", bool(other_reads))) if bad]
    return {"result": result, "visual": visual, "looked_before_first_edit": looked_before_edit,
            "number_seen_in_pixels_before_editing": number_seen,
            "first_document_edit": {k: (first_edit or {}).get(k) for k in ("tool", "at", "window")},
            "image_calls": sum(1 for c in ok if c["kind"] == "image"), "other_reads": other_reads,
            "file_found": saved is not None, "content_exact": exact, "content_read": got,
            "original_unchanged": unchanged, "opened": opened, "edited": edited,
            "saved_through_notepad": saved_via_program, "interventions": interventions,
            "stopped": stopped, "why_not_pass": why, "calls": marked}


def txt_opens_in_notepad() -> bool:
    """Whether a .txt file opens in Notepad on this computer (read-only)."""
    import subprocess

    try:
        assoc = subprocess.run(["cmd", "/c", "assoc", ".txt"], capture_output=True, text=True, timeout=10).stdout
        kind = assoc.strip().split("=", 1)[-1]
        ftype = subprocess.run(["cmd", "/c", "ftype", kind], capture_output=True, text=True, timeout=10).stdout
    except Exception:  # noqa: BLE001
        return False
    return "notepad.exe" in ftype.lower()


def guard_visual(execute, iso, *, worker, cancel=lambda: None, notepad_for_txt: bool = True):
    """Before the first test's guard: a look or a visual click only on a window of this run;
    a .txt opened by its association only when that association is Notepad."""

    def refused(command: str, why: str) -> dict:
        iso.record.append({"at": time.time(), "event": "harness_refused", "command": command, "why": why})
        return {"success": False, "executed": False, "verified": False, "error_type": "outside_this_test",
                "error_message": "這次測試不允許：" + why}

    def run(command, payload=None):
        payload = dict(payload or {})
        if iso.stop_reason:
            return refused(command, "the run was stopped: " + iso.stop_reason)
        if command in ("look_window", "click_visual"):
            if command == "click_visual":
                handle = worker._LOOK.get("handle")
            else:
                handle = payload.get("window_handle") or (worker.working_window() or {}).get("handle")
            if not handle or not iso.is_ours(handle):
                iso.stop("looked_at_or_clicked_a_window_not_of_this_run:" + command)
                cancel()
                return refused(command, "the window is not one this run opened")
        if command == "open_path" and not notepad_for_txt:
            return refused(command, ".txt does not open in Notepad on this computer")
        return execute(command, payload)

    return run


def expose_image_tools(registry, manifest, contracts) -> None:
    """The two visual tools are STAGED in production (no real-machine evidence yet): exposed in
    THIS process only, for this one approved run."""
    registry.ensure_loaded()
    for name in IMAGE_TOOLS:
        spec = registry._REGISTRY[name]
        spec.state, spec.has_integration_test = contracts.STABLE, True
    real = manifest.has_passing_test
    manifest.has_passing_test = lambda tool_name, app_version=None: tool_name in IMAGE_TOOLS or real(tool_name, app_version)


def restrict_tools(registry, results, log: list, contracts=None) -> None:
    """Every tool outside ALLOWED_TOOLS is not offered to the model in this process, and
    answers 「not in this test」 (recorded) should anything still call it."""
    registry.ensure_loaded()
    for name, spec in registry._REGISTRY.items():
        if name in ALLOWED_TOOLS:
            continue
        if contracts is not None:
            spec.state = contracts.STAGED

        def refuse(_payload, _name=name):
            log.append({"at": time.time(), "event": "tool_refused_by_test_policy", "tool": _name})
            return results.fail("outside_this_test", "這次測試只能看畫面（desktop_look）來知道視窗上有什麼，"
                                                     "這個工具在這次測試裡不能用。")

        spec.handler = refuse


def record_calls(registry, calls: list, window_of=None) -> None:
    """Every tool call the agent makes: name, arguments (text cut), outcome, the window it acted
    on (class and title of the working window), and for a look what the vision model said."""
    real = registry.dispatch

    def dispatch(name, arguments=None, *a, **k):
        try:
            window = window_of() if window_of else {}
        except Exception:  # noqa: BLE001 - not knowing the window is recorded as not knowing
            window = {}
        result = real(name, arguments, *a, **k)
        data = getattr(result, "data", {}) or {}
        entry = {"at": time.time(), "tool": name,
                 "args": {kk: (str(v)[:300] if isinstance(v, str) else v) for kk, v in (arguments or {}).items()},
                 "success": bool(getattr(result, "success", False)), "verified": bool(getattr(result, "verified", False)),
                 "error_type": getattr(result, "error_type", "") or "",
                 "summary": str(getattr(result, "summary", "") or "")[:300], "window": window}
        if name == "desktop_look" and entry["success"]:
            entry["seen"] = {k: data.get(k) for k in ("look_revision", "vision_model", "window_title", "state",
                                                      "visible_text", "dialogs", "targets")}
        if name == "desktop_click_visual":
            entry["clicked"] = {k: data.get(k) for k in ("target_id", "label")}
            entry["evidence"] = list(getattr(result, "verification_evidence", []) or [])
        if not entry["success"] or name == "desktop_save_as":
            # What a failed step (and every save) itself reported: the 1b591126 run kept only the
            # one-line reason, so which box Save As wrote to and what the dialog answered were lost.
            entry["data"] = json.loads(json.dumps(data, ensure_ascii=False, default=str)[:4000]
                                       if len(json.dumps(data, ensure_ascii=False, default=str)) <= 4000
                                       else json.dumps({"cut": json.dumps(data, ensure_ascii=False, default=str)[:4000]}))
            entry["error_message"] = str(getattr(result, "error_message", "") or "")[:600]
        calls.append(entry)
        return result

    registry.dispatch = dispatch


# ---- prepare ----------------------------------------------------------------------------------
def prepare(run_dir: Path) -> int:
    run_dir.mkdir(parents=True, exist_ok=False)
    test_dir = run_dir / "test_files"
    test_dir.mkdir()
    fixture = test_dir / FIXTURE_NAME
    fixture.write_bytes(fixture_bytes())
    # The original is read-only for the run: Ctrl+S on the document opened from it would write
    # straight back to it with no question (Notepad saves a named document in place), and the
    # task says it must not change. Saving a copy under a new name is unaffected.
    os.chmod(fixture, 0o444)
    (run_dir / "fixture_original.txt").write_bytes(fixture_bytes())
    base._use_run_data(run_dir)
    workspaces = base._set_up_isolation(test_dir)
    from app.security import keystore
    from app.tools import contracts, manifest, registry

    expose_image_tools(registry, manifest, contracts)
    exposed = set(registry.exposed_tool_names())
    plan = {"task": task_text(str(fixture)), "fixture": str(fixture),
            "fixture_sha256": hashlib.sha256(fixture_bytes()).hexdigest(),
            "expected_output": str(test_dir / OUTPUT_NAME), "expected_lines": EXPECTED_LINES,
            "scope": SCOPE, "workspaces": [w["path"] for w in workspaces], **base._model_and_price(),
            "gemini_key_present": bool(keystore.has_api_key("gemini")),
            "txt_opens_in_notepad": txt_opens_in_notepad(),
            "allowed_tools": sorted(ALLOWED_TOOLS),
            "allowed_tools_exposed": {t: t in exposed for t in sorted(ALLOWED_TOOLS)},
            "session_limit_s": base.SESSION_LIMIT_S}
    base._write(run_dir / "plan.json", plan)
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    return 0


# ---- run --------------------------------------------------------------------------------------
def run(run_dir: Path) -> int:
    approval_file = run_dir / "approval.json"
    approval = json.loads(approval_file.read_text(encoding="utf-8")) if approval_file.is_file() else {}
    if approval.get("scope") != SCOPE or approval.get("state") != "unused":
        print("refused: no unused approval for " + SCOPE)
        return 2
    approval.update(state="used", used_at=time.time())
    base._write(approval_file, approval)
    test_dir = run_dir / "test_files"
    fixture = test_dir / FIXTURE_NAME
    base._use_run_data(run_dir)
    task = task_text(str(fixture))
    record: dict = {"scope": SCOPE, "task": task, "events": [], "started_at": None}
    original_sha = hashlib.sha256(fixture_bytes()).hexdigest()
    if (not fixture.is_file() or hashlib.sha256(fixture.read_bytes()).hexdigest() != original_sha
            or os.access(fixture, os.W_OK)):
        record["not_started"] = "fixture_missing_or_changed"
        base._write(run_dir / "record.json", record)
        return 3
    if (test_dir / OUTPUT_NAME).exists():
        record["not_started"] = "output_already_exists"
        base._write(run_dir / "record.json", record)
        return 3

    print(f"[{time.strftime('%H:%M:%S')}] 正在確認電腦沒有鍵盤滑鼠輸入（連續 {base.QUIET_S:.0f} 秒），這段時間不做任何事。",
          flush=True)
    if not base._quiet_for(base.QUIET_S):
        record["not_started"] = "owner_input_did_not_stop_or_idle_unknown"
        base._write(run_dir / "record.json", record)
        return 3
    started = time.time()
    record["started_at"] = started
    base._write(run_dir / "run.json", {"started": started, "test_dir": str(test_dir), "pid": os.getpid()})
    owner_before = base._owner_windows(started)
    base._write(run_dir / "owner_baseline.json", {"count": len(owner_before), "windows": owner_before})
    base._set_up_isolation(test_dir)

    from app.agent import cancellation, model_router, router
    from app.agent.providers import gemini as gemini_provider
    from app.agent.providers import retry as provider_retry
    from app.browser import runtime_router
    from app.desktop import service as desktop
    from app.desktop import worker as desktop_worker
    from app.desktop.drivers import windows_uia
    from app.tools import contracts, desktop_look, manifest, registry, results

    iso = base.Isolation(started, str(test_dir), record=record["events"])

    def cancel() -> None:
        cancellation.request_cancel(CONVERSATION)

    desktop.execute = guard_visual(base.guard_desktop(desktop.execute, iso, cancel=cancel), iso,
                                   worker=desktop_worker, cancel=cancel, notepad_for_txt=txt_opens_in_notepad())
    windows_uia.fill_file_dialog = base.guard_dialog_fill(windows_uia.fill_file_dialog, iso, cancel=cancel)
    runtime_router.execute = lambda *a, **k: (record["events"].append(
        {"at": time.time(), "event": "harness_refused", "command": "browser"}) or {
        "success": False, "error_type": "outside_this_test", "error_message": "這次測試不使用瀏覽器。"})
    try:
        from PIL import ImageGrab

        def _no_grab(*a, **k):
            raise RuntimeError("no screenshot of the screen in this test")

        ImageGrab.grab = _no_grab
    except Exception:  # noqa: BLE001
        pass
    expose_image_tools(registry, manifest, contracts)
    restrict_tools(registry, results, record["events"], contracts)
    calls: list = []
    def working_window_kind() -> dict:
        handle = str((desktop_worker.working_window() or {}).get("handle") or "")
        info = windows_uia.window_info(int(handle)) if handle.isdigit() else {}
        return {"class": str((info or {}).get("class_name") or ""), "title": str((info or {}).get("title") or "")[:80]}

    record_calls(registry, calls, window_of=working_window_kind)

    problem = base.pricing_problem(base._taiwan_date(), model_router.price_per_mtok(base.PINNED_MODEL))
    check_file = run_dir / "model_check.json"
    check = json.loads(check_file.read_text(encoding="utf-8")) if check_file.is_file() else {}
    if not problem and (check.get("problem") is None or check.get("problem") or check.get("model") != base.PINNED_MODEL):
        problem = "model_check_missing_or_failed:" + str(check.get("problem"))
    if not problem and check.get("date") != base._taiwan_date():
        problem = "model_check_not_from_today:" + str(check.get("date"))
    provider, why = router.select_provider()
    if not problem and (provider is None or not isinstance(provider, gemini_provider.GeminiAgentProvider)):
        problem = "no_gemini_brain:" + str(why)
    if not problem and not getattr(provider, "_key", ""):
        problem = "no_gemini_key"
    if problem:
        record["not_started"] = problem
        base._write(run_dir / "record.json", record)
        return 3
    base.pin_provider(provider, router, provider_retry)
    desktop_look.VISION_MODEL = base.PINNED_MODEL          # the vision requests go through the same gate

    def halted(why: str) -> None:
        iso.stop("model_accounting:" + why)
        cancel()

    gate = base.SpendGate(base.PINNED_MODEL, base.PRICE_PER_MTOK, limit_usd=base.BUDGET_USD,
                          max_calls=base.MAX_MODEL_CALLS,
                          time_limit_s=max(0.0, base.SESSION_LIMIT_S - (time.monotonic() - base.PROCESS_T0) - 10),
                          on_halt=halted, default_output_bound=int(check.get("outputTokenLimit") or 0))
    base.install_network_gate(gate, record["events"])
    record["model"] = {"pinned": base.PINNED_MODEL, "vision_model": desktop_look.VISION_MODEL,
                       "price_per_mtok_usd": list(base.PRICE_PER_MTOK), "price_source": base.PRICE_SOURCE,
                       "max_calls": base.MAX_MODEL_CALLS, "budget_usd": base.BUDGET_USD,
                       "walk_to_other_models": False, "retry_policy": "off", "metadata": check}

    def owner_moved(what: str) -> None:
        iso.stop("owner_input:" + what)
        cancel()

    watch = base.OwnerInputWatch(owner_moved)
    if not watch.start():
        record["not_started"] = "owner_input_watch_unavailable:" + watch.failed
        base._write(run_dir / "record.json", record)
        return 3
    print(f"[{time.strftime('%H:%M:%S')}] 開始：交給小言自己完成這句話。請不要碰鍵盤和滑鼠。", flush=True)
    t0 = time.monotonic()
    envelope, error = {}, ""
    try:
        envelope = router.handle_chat(task, CONVERSATION) or {}
    except Exception as exc:  # noqa: BLE001 - recorded, never retried
        error = f"{type(exc).__name__}: {exc}"
    finally:
        watch.stop()
    elapsed = round(time.monotonic() - t0, 2)

    interventions = []
    if envelope.get("confirmation"):
        interventions.append({"kind": "confirmation_asked", "summary": str(
            (envelope.get("confirmation") or {}).get("summary") or "")[:300]})
    out_path = test_dir / OUTPUT_NAME
    saved = out_path.read_bytes() if out_path.is_file() else None
    original_now = fixture.read_bytes() if fixture.is_file() else None
    record["model"]["other_models_the_app_tried_to_set"] = sorted(set(getattr(provider, "pin_refused_models", [])))
    known = [c for c in gate.calls if c.get("usage")]
    tokens = {f: sum(int(c["usage"].get(f) or 0) for c in known) for f in base._USAGE_FIELDS}
    verdict = judge_visual(calls, saved, original_now, original_sha, interventions=interventions,
                           stopped=iso.stop_reason or error)
    record.update(
        elapsed_s=elapsed, reply=str(envelope.get("friendly_message") or "")[:600], status=envelope.get("status"),
        steps=[{"tool": s.get("tool"), "success": bool(s.get("success")), "verified": bool(s.get("verified")),
                "error_type": s.get("error_type") or ""} for s in (envelope.get("steps") or [])],
        tool_calls=verdict.pop("calls"), model_calls=len(gate.calls), model_call_log=gate.calls,
        usage={"requests_sent": len(gate.calls), "with_usage_read": len(known), "tokens": tokens,
               "model_versions": sorted({c["model_version"] for c in gate.calls if c["model_version"]}),
               "cost_from_responses_usd": round(sum(c["cost_usd"] for c in known), 6),
               "cost_charged_by_gate_usd": round(gate.spent(), 6), "halted": gate.halted},
        test_folder_files=sorted(p.name for p in test_dir.iterdir()),
        output_sha256=hashlib.sha256(saved).hexdigest() if saved is not None else "",
        original_sha256_now=hashlib.sha256(original_now).hexdigest() if original_now is not None else "",
        own_pids=sorted(iso.own_pids), error=error, verdict=verdict)
    base._write(run_dir / "record.json", record)
    print(f"[{time.strftime('%H:%M:%S')}] 結束：{verdict['result']}（visual={verdict['visual']}，{elapsed} 秒，"
          f"模型 {len(gate.calls)} 次）", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "model", "run", "cleanup"])
    ap.add_argument("--run-dir", required=True, type=Path)
    a = ap.parse_args()
    run_dir = a.run_dir.resolve()
    return {"prepare": prepare, "model": base.check_model, "run": run, "cleanup": base.cleanup}[a.cmd](run_dir)


if __name__ == "__main__":
    raise SystemExit(main())
