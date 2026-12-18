"""Architecture health check (架構收斂 §十二) — fails (exit!=0) if the project
regresses toward the old split-brain architecture.

Checks the formal path does NOT depend on the bundled BrowserWorker, the runtime
default is the canonical normal-browser path, app/runtime vs /runtime boundary is
correct, the canonical modules are wired into the formal entry (not test-only), and
no insecure / forbidden patterns leak into the formal logic.

Run:  .venv\\Scripts\\python scripts\\architecture_health_check.py
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
problems: list[str] = []


def fail(msg: str) -> None:
    problems.append(msg)
    print(f"  [FAIL] {msg}")


def ok(msg: str) -> None:
    print(f"  [ok]   {msg}")


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                              text=True, timeout=20).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="ignore") if p.exists() else ""


def check_browser_tools_no_worker():
    # Match real CODE (imports/calls), not comments/docstrings that explain the rule.
    src = _read(APP / "tools" / "browser.py")
    bad = (re.search(r"(?m)^\s*(from app\.browser import [^\n]*\bservice\b|"
                     r"import app\.browser\.service\b)", src)
           or re.search(r"\bworker_service\b", src)
           or re.search(r"(?<![\w.])service\.execute\s*\(", src))
    if bad:
        fail("app/tools/browser.py calls/imports the bundled BrowserWorker/service directly")
    else:
        ok("browser tools do not import/call the bundled BrowserWorker")


def check_default_runtime_not_bundled():
    import sys
    sys.path.insert(0, str(ROOT))
    from app.browser import runtime_router as rr
    if rr._backend("auto") != rr.EXISTING_UIA:  # noqa: SLF001
        fail("default runtime 'auto' does not map to the canonical existing_uia path")
    else:
        ok("default runtime 'auto' -> existing_uia (canonical, not bundled)")
    # capability gate must not require the bundled worker on the canonical path
    gate = _read(APP / "tools" / "browser.py")
    if "def _browser_available" in gate and "existing_browser_executor" in gate:
        ok("browser capability gate anchored to UIA, not the bundled worker")
    else:
        fail("browser capability gate still tied to the bundled worker health gate")


def check_runtime_boundary():
    tracked = _git("ls-files", "app/runtime")
    if tracked.strip():
        ok(f"app/runtime is Git-tracked ({len(tracked.splitlines())} files)")
    else:
        fail("app/runtime source is NOT tracked by Git (may have been gitignored/deleted)")
    ignored = _git("check-ignore", "runtime/db")
    if ignored.strip():
        ok("/runtime runtime-data is Git-ignored")
    else:
        fail("/runtime runtime-data is NOT ignored by Git")
    gi = _read(ROOT / ".gitignore")
    if re.search(r"(?m)^\s*runtime/\s*$", gi):
        fail(".gitignore has un-anchored 'runtime/' (can hit app/runtime); use '/runtime/'")
    else:
        ok(".gitignore uses anchored /runtime/ (does not hit app/runtime)")


def check_single_runtime_router():
    routers = list(APP.glob("browser/*runtime_router*.py"))
    if len(routers) == 1:
        ok("exactly one runtime_router")
    else:
        fail(f"expected one runtime_router, found {len(routers)}: {[p.name for p in routers]}")


def _top_level_function(tree: ast.Module, name: str) -> ast.FunctionDef | None:
    return next(
        (node for node in tree.body
         if isinstance(node, ast.FunctionDef) and node.name == name),
        None,
    )


def check_shared_chat_turn_core():
    src = _read(APP / "agent" / "router.py")
    tree = ast.parse(src)
    core = _top_level_function(tree, "_execute_turn_core")
    sync = _top_level_function(tree, "handle_chat")
    stream = _top_level_function(tree, "handle_chat_stream")
    if not all((core, sync, stream)):
        fail("chat router is missing _execute_turn_core or a transport adapter")
        return

    def calls(node: ast.FunctionDef, name: str) -> int:
        return sum(
            1 for child in ast.walk(node)
            if isinstance(child, ast.Call)
            and isinstance(child.func, ast.Name)
            and child.func.id == name
        )

    if calls(sync, "_execute_turn_core") != 1:
        fail("handle_chat does not delegate exactly once to _execute_turn_core")
    elif calls(stream, "_execute_turn_core") != 1:
        fail("handle_chat_stream does not delegate exactly once to _execute_turn_core")
    else:
        forbidden = {
            "_handle_pending_confirmation", "_dispatch_skill", "_prepare_turn",
            "_finish_turn", "understand", "format_response",
        }
        direct = {
            child.func.id for child in ast.walk(stream)
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
        }
        leaked = sorted(direct & forbidden)
        if leaked:
            fail(f"stream adapter still owns routing decisions: {leaked}")
        else:
            ok("sync and SSE chat share one _execute_turn_core")


def check_one_routine_execution_engine():
    """A due routine is executed in exactly one place.

    app/routines/runner.py used to run them itself. Its docstring said it was not a
    second automation engine while being one, and it had missed everything the
    scheduler learned: it never advanced next_run, never notified, never spoke the
    result, had no error handling, compared 「已完成」 against an English word list,
    and never marked the turn as scheduler-originated - so a fired reminder could
    book another copy of itself. Same shape as the two TTS callers and the two STT
    selectors: not two brains, two hands doing one job, one of them out of date.
    """
    offenders = []
    for path in (APP / "routines").rglob("*.py"):
        if path.name == "__init__.py":
            continue
        src = _read(path)
        runs_a_handler = "handler(" in src or "handle_chat(" in src
        finds_due = "due_routines(" in src
        if runs_a_handler and finds_due and "proactive.tick" not in src:
            offenders.append(path.name)
    for path in (APP / "runtime").rglob("*.py"):
        if path.name in {"proactive.py", "__init__.py"}:
            continue
        src = _read(path)
        if "due_routines(" in src and ("handler(" in src or "handle_chat(" in src):
            offenders.append(path.name)
    if offenders:
        fail(f"a second routine execution engine: {offenders}")
    else:
        ok("due routines run through one scheduler tick")


def check_single_voice_acceptance_decision():
    src = _read(APP / "orb" / "voice_native.py")
    tree = ast.parse(src)
    handle = next(
        (node for node in ast.walk(tree)
         if isinstance(node, ast.FunctionDef) and node.name == "_handle"),
        None,
    )
    if handle is None:
        fail("native voice _handle is missing")
        return
    called_attrs = {
        child.func.attr for child in ast.walk(handle)
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
    }
    legacy_native_gates = (
        "_reject_utterance", "_looks_unclear_command", "_looks_hotword_leak",
    )
    if "assess_stt_quality" in called_attrs or any(
            name in src for name in legacy_native_gates):
        fail("native voice finalizer contains a second acceptance gate")
        return
    decision_calls = sum(
        1 for child in ast.walk(handle)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Attribute)
        and child.func.attr in {"decide", "decide_candidates"}
    )
    if decision_calls != 1 or "voice_decision" not in ast.unparse(handle):
        fail("native voice finalizer does not reuse the canonical VoiceDecision")
        return
    handle_src = ast.unparse(handle)
    if "canonical_text = str(decision.text" not in handle_src:
        fail("native voice does not promote VoiceDecision.text to the canonical transcript")
        return
    decision_index = next(
        (index for index, node in enumerate(handle.body)
         if isinstance(node, ast.Assign) and any(
             isinstance(target, ast.Name) and target.id == "decision"
             for target in node.targets
         )),
        -1,
    )
    downstream = ast.Module(body=handle.body[decision_index + 1:], type_ignores=[])
    if decision_index < 0 or any(
        isinstance(node, ast.Name) and node.id == "clean" and isinstance(node.ctx, ast.Load)
        for node in ast.walk(downstream)
    ):
        fail("native voice uses a pre-decision transcript after VoiceDecision")
        return
    if "text_gate = transcript_filter.assess(" in src:
        fail("provisional STT still drops text through a pre-VoiceDecision text gate")
        return
    input_src = _read(APP / "interfaces" / "input" / "voice_input.py")
    input_tree = ast.parse(input_src)
    route = _top_level_function(input_tree, "route_utterance")
    api_src = _read(APP / "api" / "voice.py")
    if route is None:
        fail("voice input route_utterance is missing")
        return
    route_decisions = sum(
        1 for child in ast.walk(route)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Attribute)
        and child.func.attr == "decide"
    )
    if route_decisions != 1:
        fail(f"voice input must call the canonical decision once, found {route_decisions}")
        return
    forbidden_api_gates = ("transcript_filter.assess(", "should_auto_submit(")
    leaked = [gate for gate in forbidden_api_gates if gate in api_src]
    if leaked:
        fail(f"voice API contains a second acceptance gate: {leaked}")
        return
    ok("native and web voice reuse one canonical VoiceDecision without API re-veto")


def check_single_stt_provider_registry():
    registry = APP / "voice" / "stt" / "registry.py"
    if not registry.exists():
        fail("canonical STT provider registry is missing")
        return
    native = _read(APP / "orb" / "voice_native.py")
    native_tree = ast.parse(native)
    cached_dedicated = any(
        isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(
            isinstance(target, ast.Name) and target.id == "dedicated_stt"
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
        for node in native_tree.body
    )
    if cached_dedicated:
        fail("native voice caches dedicated_stt at import time")
        return
    voice_input = _read(APP / "interfaces" / "input" / "voice_input.py")
    if "stt_registry.cloud_provider()" not in native:
        fail("native voice bypasses the canonical STT provider registry")
        return
    race = next(
        (node for node in ast.walk(native_tree)
         if isinstance(node, ast.FunctionDef) and node.name == "_run_stt_race"),
        None,
    )
    if race is None or "stt_registry.dedicated_provider()" not in ast.unparse(race):
        fail("native voice does not resolve the dedicated STT provider per utterance")
        return
    if "stt_registry.available_providers()" not in voice_input:
        fail("web/server voice bypasses the canonical STT provider registry")
        return
    if "decision_owner" not in _read(registry):
        fail("STT registry does not declare the canonical VoiceDecision owner")
        return
    registry_src = _read(registry)
    providers_fn = _top_level_function(ast.parse(registry_src), "providers")
    if providers_fn is None or "dedicated_provider()" not in ast.unparse(providers_fn):
        fail("dedicated STT provider is not first-class in the canonical registry")
        return
    legacy_normalizer_users = []
    for relative in (
        Path("orb/voice_native.py"),
        Path("voice/candidate_ranker.py"),
    ):
        if "normalize_domain_terms" in _read(APP / relative):
            legacy_normalizer_users.append(str(relative))
    if legacy_normalizer_users:
        fail("STT candidate path still uses legacy command rewrites: "
             f"{legacy_normalizer_users}")
        return
    prompt_users = []
    for relative in (Path("orb/cloud_stt.py"), Path("orb/live_stt.py")):
        source = _read(APP / relative)
        if "voice_lexicon.prompt_snippet(" in source:
            prompt_users.append(str(relative))
    if prompt_users:
        fail(f"STT providers still receive full command phrase prompts: {prompt_users}")
        return
    ok("dedicated/Gemini/local STT providers share one registry and one VoiceDecision owner")


def check_local_file_route_precedes_web():
    direct_src = _read(APP / "agent" / "direct_local_tasks.py")
    tree = ast.parse(direct_src)
    maybe = _top_level_function(tree, "maybe_handle")
    web = _top_level_function(tree, "_search_web")
    understanding_src = _read(APP / "agent" / "understanding.py")
    if maybe is None or web is None:
        fail("direct local task router is missing maybe_handle or _search_web")
        return
    maybe_src = ast.unparse(maybe)
    # ``maybe_handle`` may be a thin instrumentation scope. Follow its one
    # canonical delegate rather than mistaking the wrapper for a second router.
    if "_maybe_handle_scoped" in maybe_src:
        scoped = _top_level_function(tree, "_maybe_handle_scoped")
        if scoped is None:
            fail("direct local task router delegates to a missing scoped core")
            return
        maybe_src = ast.unparse(scoped)
    if maybe_src.find("_local_file_search") < 0 or (
            maybe_src.find("_local_file_search") > maybe_src.find("_search_web")):
        fail("local_file_search does not precede web search")
        return
    if "local_file_intent.parse(text).matched" not in ast.unparse(web):
        fail("web search does not exclude local file scope")
        return
    if 'return "local_file_search"' not in understanding_src:
        fail("task understanding does not preserve local_file_search intent")
        return
    ok("local file lookup owns local scope before web/browser research")


def check_supervisor_owns_api_lifecycle():
    offenders = []
    for path in APP.rglob("*.py"):
        if path == APP / "runtime" / "service_manager.py":
            continue
        source = _read(path)
        if "request_server_restart(" in source:
            offenders.append(str(path.relative_to(ROOT)))
    if offenders:
        fail(f"non-supervisor clients can request API restarts: {offenders}")
    else:
        ok("desktop clients never restart a healthy API; supervisor owns lifecycle")


def check_canonical_modules_active():
    inv = ROOT / "reports" / "architecture_inventory.json"
    if not inv.exists():
        fail("reports/architecture_inventory.json missing (run architecture_inventory.py)")
        return
    data = json.loads(_read(inv))
    by_name = {m["module"]: m for m in data["modules"]}
    canonical = ["app.agent.loop", "app.agent.router", "app.tools.browser",
                 "app.tools.registry", "app.browser.runtime_router",
                 "app.browser.perception_hub", "app.browser.action_confidence_gate",
                 "app.browser.candidate_extractor", "app.browser.local_controller",
                 "app.browser.perception_loop", "app.browser.action_loop",
                 "app.browser.action_verifier", "app.browser.accessibility_backends",
                 "app.browser.web_candidates", "app.agent.media_task_flow"]
    for m in canonical:
        rec = by_name.get(m)
        if not rec:
            fail(f"canonical module missing from inventory: {m}")
        elif not rec["formal_entry_path"]:
            fail(f"canonical module NOT on the formal entry path (test-only/orphan): {m}")
    if not problems:
        ok("all canonical modules are wired into the formal entry path")
    else:
        ok("canonical-module check ran")


def check_find_candidates_wired():
    rr = _read(APP / "browser" / "runtime_router.py")
    if "_find_candidates_uia" in rr and 'action == "find_candidates"' in rr:
        ok("find_candidates routes through runtime_router -> candidate_extractor")
    else:
        fail("find_candidates is NOT wired into the existing_uia router path")


def check_single_perception_entry():
    rr = _read(APP / "browser" / "runtime_router.py")
    if ("from app.browser import perception_hub" in rr
            and "perception_hub.observe(" in rr
            and "def _observe_page" in rr):
        ok("browser snapshot routes through the canonical perception_hub")
    else:
        fail("browser snapshot bypasses the canonical perception_hub")


def check_perception_gate_wired():
    rr = _read(APP / "browser" / "runtime_router.py")
    if ("action_confidence_gate.evaluate(" in rr
            and "def _action_gate_error" in rr
            and "perception_gate_blocked" in rr):
        ok("coordinate browser actions pass through the perception confidence gate")
    else:
        fail("coordinate browser actions bypass the perception confidence gate")


def check_no_forbidden_patterns():
    forbidden = {
        # real definition/instantiation, not a "no PlanRunner" comment
        r"class\s+PlanRunner\b|\bPlanRunner\s*\(": "PlanRunner (forbidden second flow)",
        r"verify\s*=\s*False": "verify=False (insecure TLS)",
        r"verify_ssl\s*=\s*False": "verify_ssl=False",
        r"trusted[-_]host": "trusted-host (insecure pip/registry)",
        r"_create_unverified_context": "unverified SSL context",
    }
    hits = 0
    for py in APP.rglob("*.py"):
        if "__pycache__" in py.parts or "legacy" in py.parts:
            continue
        txt = _read(py)
        for pat, desc in forbidden.items():
            if re.search(pat, txt):
                fail(f"forbidden pattern {desc} in {py.relative_to(ROOT)}")
                hits += 1
    if not hits:
        ok("no forbidden patterns (PlanRunner / verify=False / trusted-host)")


def check_fallthrough_not_read_as_decision():
    """A 「nothing matched」 value must not be turned into a decision.

    understanding -> chat_or_unknown, target_resolver -> pure_chat and
    task_complexity -> semantic_response_required are all produced when NO rule
    recognised the turn. Reading one as a positive category stripped every tool
    from real tasks, handed the tightest deadline to work that needed longer, and
    ended turns an owner could not deliver. See app/agent/fallthrough.py.

    Compares are found in the AST, not by grep: `stage == fallthrough.UNRESOLVED_STAGE`
    is the same violation as the string literal, and publishing those constants made
    that spelling the natural one to reach for.
    """
    import ast

    sentinel_names = {"UNRESOLVED_INTENT", "UNRESOLVED_STAGE", "UNRESOLVED_REASON"}
    literals = {"chat_or_unknown", "pure_chat", "semantic_response_required"}
    # Producers create the value; declarations name the constant. Neither decides.
    allowed = {
        "agent/understanding.py", "agent/target_resolver.py",
        "agent/task_complexity.py", "agent/goal_normalizer.py",
        "agent/execution_strategy.py", "agent/route_ownership.py",
        "agent/fallthrough.py",
        # Reviewed consumers: they ask 「unknown?」 and guard the answer.
        "agent/task_semantics.py", "agent/router.py", "agent/latency_policy.py",
    }

    def _is_sentinel(node) -> bool:
        if isinstance(node, ast.Constant) and node.value in literals:
            return True
        if isinstance(node, ast.Attribute) and node.attr in sentinel_names:
            return True
        return isinstance(node, ast.Name) and node.id in sentinel_names

    offenders = []
    for py in APP.rglob("*.py"):
        if "__pycache__" in py.parts:
            continue
        rel = py.relative_to(APP).as_posix()
        if rel in allowed:
            continue
        try:
            tree = ast.parse(_read(py))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                parts = [node.left, *node.comparators]
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)                     and node.func.attr in {"startswith", "endswith"}:
                parts = list(node.args)
            else:
                continue
            if any(_is_sentinel(part) for part in parts):
                offenders.append(f"{rel}:{getattr(node, 'lineno', 0)}")
    if offenders:
        for hit in sorted(set(offenders))[:10]:
            fail(f"fall-through value compared as a decision at {hit} "
                 "(use app/agent/fallthrough.py predicates and say why)")
    else:
        ok(f"fall-through values not read as decisions ({len(allowed)} reviewed sites)")


def check_extension_and_cft_optional():
    rr = _read(APP / "browser" / "runtime_router.py")
    if 'get_setting("browser_use_extension", False)' in rr:
        ok("Companion extension is opt-in (default False)")
    else:
        fail("extension is not clearly opt-in (default should be False)")
    # bundled / Chrome-for-Testing must not be the default mode
    if 'XIAOYAN_BROWSER_MODE' in rr and 'system' in rr:
        ok("system/normal-browser mode present; bundled is not the default")


def check_single_route_owner_per_intent():
    from app.agent import route_ownership

    errors = route_ownership.validate()
    if errors:
        for error in errors:
            fail(error)
        return
    ok(f"each intent has one route owner ({len(route_ownership.ROUTE_OWNERSHIP_MATRIX)} intents)")


def check_deterministic_provider_gate():
    src = _read(APP / "agent" / "router.py")
    gate = src.find("if task_complexity.is_provider_forbidden(route_decision):")
    provider = src.find("provider, reason = select_provider()")
    if gate >= 0 and provider >= 0 and gate < provider:
        ok("L0/L1 deterministic owner gate precedes provider and agent loop")
    else:
        fail("deterministic owner gate does not precede provider selection")


def check_step_side_effect_idempotency():
    executor = _read(APP / "agent" / "executor.py")
    loop = _read(APP / "agent" / "loop.py")
    if ("step_idempotency.reserve" in executor
            and "step_idempotency.record" in executor
            and "task_id=" in loop and "step_id=" in loop):
        ok("task_id + step_id + tool signature idempotency guards tool dispatch")
    else:
        fail("task-step side-effect idempotency is not wired through loop/executor")


def check_task_graph_uses_canonical_executor():
    graph = _read(APP / "agent" / "task_graph.py")
    loop = _read(APP / "agent" / "loop.py")
    if "registry.dispatch" in graph or "executor.run_tool" in graph:
        fail("Task Graph directly executes tools instead of using the canonical loop")
    elif "task_graph.note_tool_result" not in loop or "executor.run_tool" not in loop:
        fail("canonical loop does not connect executor results to Task Graph")
    elif "task_graph.completion_decision" not in loop:
        fail("Task Graph completion gate is not wired into the canonical loop")
    else:
        ok("Task Graph records canonical executor results and owns no tool runner")


def check_acceptance_fixtures_not_in_production() -> None:
    """Acceptance-only tools must never become product registry contracts."""
    forbidden = (
        "acceptance_fixture_verified_step",
        "acceptance_fixture_external_action",
        'domain="acceptance_fixture"',
        "domain='acceptance_fixture'",
    )
    hits: list[str] = []
    for path in APP.rglob("*.py"):
        source = _read(path)
        if any(value in source for value in forbidden):
            hits.append(str(path.relative_to(ROOT)))
    if hits:
        fail(f"acceptance fixture tools leaked into production source: {hits}")
    else:
        ok("acceptance fixture tools exist only under scripts/tests")


def check_sources_have_no_stray_control_characters() -> None:
    """A control character that was meant to be an escape sequence.

    Editing through a layer that unescapes one level turns a written escape into the
    character itself. It has happened four times in one session: a carriage return cut
    a launcher comment in half and left a bare command, and a backspace ended up inside
    a compiled regex, which then silently matched nothing while looking perfectly
    correct in an editor. Tabs, newlines and CRLF are fine; nothing else below 0x20 is.

    The original text of this check follows, since the CR case is still the clearest
    illustration.

    A lone CR inside a launcher line silently truncates it.

    Editing these files through a layer that unescapes one level turns a written
    backslash-r into a real carriage return. That happened to install_voice_engine.ps1:
    the tail of a comment became a bare `untime.` command, and with
    $ErrorActionPreference = "Stop" the installer died on line 10 before doing
    anything. It looked fine in an editor, and normalising the line endings
    afterwards hid the split instead of repairing it.

    PowerShell and cmd accept CRLF, so only a CR that is NOT part of CRLF is a
    fault. App sources are checked too: the same slip once shipped a literal
    control character into every reply.
    """
    cr, crlf, tab, nl = bytes([13]), bytes([13, 10]), bytes([9]), bytes([10])
    allowed = {tab[0], nl[0], cr[0]}
    suspect: list[str] = []
    targets = []
    for pattern in ("*.ps1", "*.bat", "*.cmd", "*.vbs"):
        targets += list(ROOT.glob(pattern))
        targets += list((ROOT / "scripts").rglob(pattern))
    targets += list(APP.rglob("*.py"))
    targets += list((ROOT / "scripts").rglob("*.py"))
    for path in targets:
        if "staging" in path.parts:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if raw.replace(crlf, b'').count(cr):
            suspect.append(f"{path.relative_to(ROOT)}: lone carriage return")
            continue
        stray = sorted({byte for byte in raw if byte < 32 and byte not in allowed})
        if stray:
            names = ', '.join(f'0x{byte:02x}' for byte in stray)
            suspect.append(f"{path.relative_to(ROOT)}: control character {names}")
    if suspect:
        fail(f"stray control characters in source: {sorted(set(suspect))}")
    else:
        ok(f"no stray control characters in launchers or sources ({len(targets)} files)")


def check_engines_install_where_the_runtime_looks() -> None:
    """An installer that writes somewhere the app never reads is not an installer.

    setup_kws_wakeword.py installed the spotter under ROOT/'runtime' while kws_bridge
    resolved paths.DATA_ROOT. Those coincide in a dev tree and nowhere else, so
    wake-on-name could not work on a single installed copy, and the same mistake sat
    in the MeloTTS and Whisper installers. It looks correct in review because both
    halves are individually reasonable; only comparing them shows the gap.
    """
    import re

    setup_target = re.compile(r"^ENGINE = (.+?)$", re.M)
    bridge_rel = re.compile(r"^_ENGINE_REL = Path\(\"voice_engines\"\) / \"([a-z_]+)\"", re.M)

    installs: dict[str, str] = {}
    problems: list[str] = []
    for path in sorted((ROOT / "scripts").glob("setup_*.py")):
        source = _read(path)
        found = setup_target.search(source)
        if not found:
            continue
        target = found.group(1).strip()
        name = re.search(r"\"([a-z_]+)\"\s*$", target)
        if "paths.DATA_ROOT" not in target:
            problems.append(
                f"{path.name} installs to {target} — the runtime reads paths.DATA_ROOT")
        if name:
            installs[name.group(1)] = path.name

    for path in sorted(APP.rglob("*_bridge.py")):
        source = _read(path)
        found = bridge_rel.search(source)
        if not found:
            continue
        engine = found.group(1)
        if engine in installs:
            continue
        # A bridge that can run without the isolated engine (a documented fallback)
        # is not stranded; one that cannot is a feature nothing can ever install.
        if "sys.executable" in source or "find_spec(" in source:
            continue
        problems.append(
            f"{path.name} needs voice_engines/{engine} and no setup script installs it")

    if problems:
        fail("engine install target disagrees with the runtime: " + "; ".join(problems))
    else:
        ok(f"voice engines install where the runtime reads them ({len(installs)} installers)")


def check_structured_events_have_a_listener() -> None:
    """An event carrying a data payload needs a client that reads that payload.

    speaking_preview was emitted by the loop from the day it was written and no client
    ever listened, so replies were only ever spoken after the whole turn finished — the
    feature existed on one side and was dead on the other. Events that carry only a
    message are safe: the UI has a generic fallback that displays them.
    """
    import re

    emit_with_data = re.compile(r"emit\(\s*progress_bus\.([A-Z_]+)[^)]*?data=", re.S)
    emitted: set[str] = set()
    for path in APP.rglob("*.py"):
        for name in emit_with_data.findall(_read(path)):
            emitted.add(name)

    bus = _read(APP / "agent" / "progress_bus.py")
    clients = "".join(
        _read(ROOT / "app" / "static" / name) for name in ("app.js", "mobile.js"))

    deaf: list[str] = []
    for constant in sorted(emitted):
        literal = re.search(rf"^{constant} = \"([a-z_]+)\"", bus, re.M)
        if not literal:
            continue
        value = literal.group(1)
        # Not just 「the name appears somewhere」 — a comment or a status table would
        # satisfy that while the payload still went unread. Require the handler to
        # reach into ev.data near the place it matches the event.
        consumed = False
        for match in re.finditer(re.escape(f'"{value}"'), clients):
            window = clients[match.end():match.end() + 240]
            if "ev.data" in window or ".data" in window:
                consumed = True
                break
        if not consumed:
            deaf.append(value)

    if deaf:
        fail(f"events carry data that no client reads: {deaf}")
    else:
        ok(f"every data-carrying progress event has a listener ({len(emitted)} events)")


def check_replies_do_not_blame_the_user() -> None:
    """A failure reply must say what is missing, not hand the problem back.

    「換個說法再試一次」 is banned, and response_formatter scrubs it from model
    output - but a phrase written INTO a reply in the source was never checked.
    Two had survived that way: the teach-skill failure and the weather tool's
    unknown-location message. Scrubbing catches what the model writes; only this
    catches what we write.
    """
    banned = ("換個說法", "重新描述一次", "我會繼續處理", "稍後通知你")
    for path in sorted(ROOT.joinpath("app").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rows = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for number, line in enumerate(rows, 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            near = " ".join(rows[max(0, number - 3):number])
            reaches_user = any(marker in near for marker in (
                "_reply(", "results.fail(", "friendly_message", "error_message"))
            if not reaches_user:
                continue
            for phrase in banned:
                # The scrubber's own table lists these; that file is where they belong.
                if phrase in line and "response_formatter" not in str(path):
                    fail(f"reply blames the user: {path.name}:{number} {phrase}")


def main() -> int:
    print("== 小言AI architecture health check ==")
    for fn in (check_browser_tools_no_worker, check_default_runtime_not_bundled,
               check_runtime_boundary, check_single_runtime_router,
               check_shared_chat_turn_core, check_single_voice_acceptance_decision,
               check_single_stt_provider_registry,
               check_local_file_route_precedes_web,
               check_supervisor_owns_api_lifecycle,
               check_find_candidates_wired, check_single_perception_entry,
               check_perception_gate_wired,
               check_canonical_modules_active,
               check_single_route_owner_per_intent,
               check_deterministic_provider_gate,
               check_step_side_effect_idempotency,
               check_task_graph_uses_canonical_executor,
               check_acceptance_fixtures_not_in_production,
               check_sources_have_no_stray_control_characters,
               check_engines_install_where_the_runtime_looks,
               check_structured_events_have_a_listener,
               check_no_forbidden_patterns, check_fallthrough_not_read_as_decision,
               check_replies_do_not_blame_the_user,
               check_one_routine_execution_engine,
               check_extension_and_cft_optional):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            fail(f"{fn.__name__} crashed: {type(e).__name__}: {e}")
    print(f"\nforbidden_count = {len(problems)}")
    if problems:
        print("RESULT: FAIL")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
