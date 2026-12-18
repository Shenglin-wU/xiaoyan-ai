"""The ONE Universal Tool Registry.

Single source of truth for tool schemas, routes, and dispatch. There is no
second registry and no name-based action guessing — every tool maps to its
handler explicitly via a ToolSpec. Only tools whose full contract holds are
exposed to the LLM.
"""

from __future__ import annotations

from typing import Optional

from app.logging_setup import get_logger
from app.tools import results
from app.tools.contracts import ToolSpec
from app.tools.results import ToolResult

logger = get_logger("app.tools.registry")

_REGISTRY: dict[str, ToolSpec] = {}
_LOADED = False


def register(spec: ToolSpec) -> None:
    if spec.name in _REGISTRY:
        raise ValueError(f"Duplicate tool registration: {spec.name}")
    _REGISTRY[spec.name] = spec


def ensure_loaded() -> None:
    """Import every tool module exactly once so it self-registers."""
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    # Phase 1 stable. Importing registers the specs.
    from app.tools import browser as _browser  # noqa: F401
    # Phase 2: local computer control (file / clipboard / desktop). Each tool is
    # only EXPOSED once its contract (incl. manifest evidence) holds.
    from app.tools import files as _files  # noqa: F401
    from app.tools import documents as _documents  # noqa: F401
    from app.tools import doc_qa as _doc_qa  # noqa: F401
    from app.tools import invoices as _invoices  # noqa: F401
    from app.tools import signin_wait as _signin_wait  # noqa: F401
    from app.tools import watch as _watch  # noqa: F401
    from app.tools import work_journal as _work_journal  # noqa: F401
    from app.tools import learned as _learned  # noqa: F401
    from app.tools import background as _background  # noqa: F401
    from app.tools import office_live as _office_live  # noqa: F401
    from app.tools import social as _social  # noqa: F401
    from app.tools import assignments as _assignments  # noqa: F401
    from app.tools import mail as _mail  # noqa: F401
    from app.tools import helpers as _helpers  # noqa: F401
    from app.tools import offline_voice as _offline_voice  # noqa: F401
    from app.tools import phone as _phone  # noqa: F401
    from app.tools import office as _office  # noqa: F401
    from app.tools import code_exec as _code_exec  # noqa: F401
    from app.tools import media as _media  # noqa: F401
    from app.tools import safety_advice as _safety_advice  # noqa: F401
    from app.tools import audio as _audio  # noqa: F401
    from app.tools import taiwan_data as _taiwan_data  # noqa: F401
    from app.tools import clipboard as _clipboard  # noqa: F401
    from app.tools import desktop as _desktop  # noqa: F401
    from app.tools import desktop_look as _desktop_look  # noqa: F401
    from app.tools import analysis as _analysis  # noqa: F401
    from app.tools import tables as _tables  # noqa: F401
    from app.tools import style as _style  # noqa: F401
    from app.tools import image_read as _image_read  # noqa: F401
    from app.tools import skills as _skills  # noqa: F401
    from app.tools import weather as _weather  # noqa: F401
    from app.tools import calendar_tool as _calendar_tool  # noqa: F401
    from app.tools import briefing as _briefing  # noqa: F401
    from app.tools import apps as _apps  # noqa: F401
    from app.tools import sheet_tools as _sheet_tools  # noqa: F401
    from app.tools import recall as _recall  # noqa: F401
    from app.tools import prefill as _prefill  # noqa: F401
    from app.tools import ask_ai as _ask_ai  # noqa: F401
    from app.tools import money_tw as _money_tw  # noqa: F401
    from app.tools import pdf_print as _pdf_print  # noqa: F401
    from app.tools import power as _power  # noqa: F401
    from app.tools import screen_air as _screen_air  # noqa: F401
    from app.tools import startup_apps as _startup_apps  # noqa: F401
    from app.tools import disk_space as _disk_space  # noqa: F401
    from app.tools import security as _security  # noqa: F401
    from app.tools import web_create as _web_create  # noqa: F401
    from app.tools import stock_quote as _stock_quote  # noqa: F401
    from app.tools import income_tax_tool as _income_tax_tool  # noqa: F401
    from app.tools import voice_switch as _voice_switch  # noqa: F401
    from app.tools import conversation_fresh as _conversation_fresh  # noqa: F401
    from app.tools import video as _video  # noqa: F401
    from app.tools import video_produce as _video_produce  # noqa: F401
    from app.tools import image_tools as _image_tools  # noqa: F401
    from app.tools import image_create as _image_create  # noqa: F401
    from app.tools import qr_code as _qr_code  # noqa: F401
    from app.tools import chart_tool as _chart_tool  # noqa: F401
    from app.tools import tw_holidays as _tw_holidays  # noqa: F401
    from app.tools import fuel_price as _fuel_price  # noqa: F401
    from app.tools import video_shorts as _video_shorts  # noqa: F401
    from app.tools import cutout_engine as _cutout_engine  # noqa: F401
    from app.tools import stock_key as _stock_key  # noqa: F401
    from app.tools import schedule as _schedule  # noqa: F401
    from app.tools import music as _music  # noqa: F401
    from app.tools import tool_request as _tool_request  # noqa: F401
    from app.tools import diagnostics as _diagnostics  # noqa: F401
    from app.tools import file_work as _file_work  # noqa: F401
    from app.tools import file_changes as _file_changes  # noqa: F401
    from app.tools import memory as _memory  # noqa: F401
    from app.tools import desktop_save as _desktop_save  # noqa: F401
    from app.tools import reminders as _reminders  # noqa: F401
    from app.tools import web_search as _web_search  # noqa: F401
    from app.tools import web_fetch as _web_fetch  # noqa: F401
    from app.tools import environment as _environment  # noqa: F401


def all_specs() -> list[ToolSpec]:
    ensure_loaded()
    return list(_REGISTRY.values())


def get(name: str) -> Optional[ToolSpec]:
    ensure_loaded()
    return _REGISTRY.get(name)


def _schema_of(spec: ToolSpec) -> dict:
    return {
        "name": spec.name,
        "description": spec.description,
        "parameters_schema": spec.parameters_schema,
    }


def available_schemas(domains: Optional[list[str]] = None) -> list[dict]:
    """Schemas for tools that pass the full contract (exposed_to_llm=True)."""
    ensure_loaded()
    out = []
    for spec in _REGISTRY.values():
        if not spec.contract()["exposed_to_llm"]:
            continue
        if domains is not None and spec.domain not in domains:
            continue
        out.append(_schema_of(spec))
    return out


def exposed_tool_names() -> list[str]:
    """The audit of ~200 tool contracts takes 10-24 ms; inside one turn it is made once
    (the loop asked it again for every tool call it checked)."""
    from app.agent import turn_memo

    ensure_loaded()
    return list(turn_memo.once(
        "exposed_tools", len(_REGISTRY),
        lambda: [s.name for s in _REGISTRY.values() if s.contract()["exposed_to_llm"]], keep=True))


def all_tool_names() -> list[str]:
    """Every REGISTERED name, exposed or not.

    Used by the user-facing text scrub: a model can name a staged tool as easily
    as an exposed one, and either leaks implementation detail into a reply.
    """
    ensure_loaded()
    return list(_REGISTRY)


def dispatch(name: str, arguments: Optional[dict] = None) -> ToolResult:
    """Route a tool call to its handler via the explicit payload mapper.

    Execution is gated on the tool being a real, stable, wired tool — NOT on the
    manifest/capability gate, which governs LLM *exposure*, not execution. (The
    integration tests must be able to execute stable tools to produce the very
    evidence the exposure gate later requires.)
    """
    from app.tools.contracts import STABLE

    ensure_loaded()
    spec = _REGISTRY.get(name)
    if spec is None:
        return results.fail("unknown_tool", f"No such tool: {name}")
    if spec.state != STABLE:
        return results.fail("staged_not_wired",
                            f"Tool {name} is not enabled for execution (state={spec.state}).")
    if not callable(spec.handler):
        return results.fail("handler_missing", f"Tool {name} has no handler.")
    if not callable(spec.payload_mapper):
        return results.fail("handler_missing", f"Tool {name} has no explicit payload mapper.")
    try:
        payload = spec.payload_mapper(arguments or {}) if spec.payload_mapper else dict(arguments or {})
    except Exception as e:  # noqa: BLE001
        return results.fail("bad_arguments", f"{type(e).__name__}: {e}")
    try:
        result = spec.handler(payload)
    except Exception as e:  # noqa: BLE001
        return results.fail("handler_exception", f"{type(e).__name__}: {e}")
    finally:
        # A tool ran: what this turn read before it (skills, routines, settings) is asked
        # again rather than answered from the turn's memo.
        from app.agent import turn_memo

        turn_memo.forget()
    if getattr(result, "success", False):
        # The one place every call passes - the loop's and the fixed routes' alike - so
        # what the owner keeps asking 小言 to open is counted here (usage_habits).
        try:
            from app.agent import usage_habits

            usage_habits.note_tool(name, arguments, result)
        except Exception:  # noqa: BLE001 - a count never costs the call it counts
            pass
    return result


def validate_tool_contracts() -> list[dict]:
    """Audit every tool at startup; log exposure decisions and disable reasons."""
    ensure_loaded()
    report = []
    for spec in _REGISTRY.values():
        c = spec.contract()
        report.append(c)
        if c["exposed_to_llm"]:
            logger.info("tool EXPOSED  %-22s state=%s domain=%s", spec.name, spec.state, spec.domain)
        else:
            missing = [k for k in ("schema", "route", "handler", "capability", "integration_test")
                       if not c[k]]
            reason = (f"state={spec.state}" if spec.state != "stable"
                      else f"missing={','.join(missing) or 'none'}")
            logger.info("tool disabled %-22s (%s)", spec.name, reason)
    exposed = [c["tool"] for c in report if c["exposed_to_llm"]]
    logger.info("tool contract audit: %d registered, %d exposed to LLM (%s)",
                len(report), len(exposed), ", ".join(exposed) or "none")
    return report
