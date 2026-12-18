"""The ONE skill registry (Phase 0 skeleton).

Single source of truth for SkillSpecs, mirroring the tool registry's discipline:
an unverified skill (`enabled=False`) is registered but never returned as a
selection candidate. There is no second registry.

Phase 0 registers NO skills — `ensure_loaded()` is intentionally empty until a
real skill module is added (Phase 1). The router and tests can still register
specs explicitly, which keeps this fully testable without changing any behaviour.
"""

from __future__ import annotations

from typing import Callable, Optional

from app.agent.skills.spec import SkillSpec
from app.logging_setup import get_logger

logger = get_logger("app.agent.skills.registry")

# A skill executor: (message, conversation_id) -> envelope dict | None. None means
# "not handled after all" so the caller falls back to the existing waterfall.
Executor = Callable[[str, str], Optional[dict]]

_REGISTRY: dict[str, SkillSpec] = {}
_EXECUTORS: dict[str, Executor] = {}
_LOADED = False


def register(spec: SkillSpec) -> None:
    if spec.name in _REGISTRY:
        raise ValueError(f"Duplicate skill registration: {spec.name}")
    _REGISTRY[spec.name] = spec


def register_executor(name: str, fn: Executor) -> None:
    """Bind a deterministic skill's named handler (Steps.handler) to its callable.

    Kept separate from the SkillSpec so the spec stays a pure declarative manual
    and handler names stay stable.
    """
    _EXECUTORS[name] = fn


def get_executor(name: str) -> Optional[Executor]:
    ensure_loaded()
    return _EXECUTORS.get(name)


def executor_for(spec: SkillSpec) -> Optional[Executor]:
    """The callable that runs a deterministic skill, or None."""
    if spec is None:
        return None
    return get_executor(spec.steps.handler)


def ensure_loaded() -> None:
    """Import every skill module exactly once so it self-registers.

    Each phase adds exactly one `from app.agent.skills import <name>  # noqa: F401`.
    """
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    # Register skills EXPLICITLY here (not via import side-effects): Python caches
    # modules, so after a test reset a re-import would be a no-op and nothing would
    # re-register. ensure_loaded only runs against a cleared registry (production:
    # once; tests: after _reset_for_tests clears), so register() never duplicates.
    # Phase 1: pasted-posts style learning (the first real skill).
    from app.agent.skills import style_learning_from_paste as _paste

    register(_paste.SKILL)
    register_executor(_paste.HANDLER, _paste.run)
    # Phase 2: routine/standing reminders (top tier, tool-based).
    from app.agent.skills import routine_reminder as _routine

    register(_routine.SKILL)
    register_executor(_routine.HANDLER, _routine.run)
    # Phase: user-taught skills — teach 小言 a named skill in chat (generate draft →
    # confirm → install via app/skills). Self-contained run() (returns its own envelope).
    from app.agent.skills import teach_skill as _teach

    register(_teach.SKILL)
    register_executor(_teach.HANDLER, _teach.run)
    # contract_watch — read the dates out of a contract, show them with the line each
    # came from, and book reminders only after the owner has checked the list.
    from app.agent.skills import contract_watch as _contract

    register(_contract.SKILL)
    register_executor(_contract.HANDLER, _contract.run)
    # loan_calc — mortgage arithmetic in Python. 「1250萬的房子，貸八成、利率2.1%、
    # 30年，月付多少？」 used to come back as 「隨時聽候您的吩咐」, and the down-payment
    # question was answered by the model doing the sum in its head.
    from app.agent.skills import loan_calc as _loan

    register(_loan.SKILL)
    register_executor(_loan.HANDLER, _loan.run)
    # Composition: name a sequence of things 小言 already does, then say the name.
    # Runs each step through the SAME agent path, so it adds no tools and no
    # permissions — it is the blocks, in order, not a second execution engine.
    from app.agent.skills import flow_command as _flow

    register(_flow.SKILL)
    register_executor(_flow.HANDLER, _flow.run)
    # Phase 2: post-understanding (tier-2) task skills. Eligibility lives in the
    # specs; execution stays in router (full context), so no (message,conv)
    # executor is registered for these — the router gates its in-place checks on
    # `is_eligible`.
    from app.agent.skills import social_draft_preview as _draft
    from app.agent.skills import style_learning_from_profile as _profile

    register(_profile.SKILL)
    register(_draft.SKILL)
    # Phase 3: tool-type skills that do NOT seize the computer (local image render).
    from app.agent.skills import social_image_asset as _image

    register(_image.SKILL)
    # Phase 3: tool-type, network/browser-backed official data query (execution stays
    # in router._run_real_price_query; this only owns the selection decision).
    from app.agent.skills import real_price_query as _realprice

    register(_realprice.SKILL)
    # Phase 4: general tool-type skills (anyone can use, do NOT seize the computer).
    # calculate — local aggregate statistics over the numbers in the message; its
    # `run` is self-contained, so the router calls it on a tier-2 gate (no executor
    # registration needed — the router imports the module directly, like the other
    # tier-2 skills whose execution lives outside the registry).
    from app.agent.skills import calculate as _calc

    register(_calc.SKILL)
    # read_document — read a Word/Excel/PDF/CSV/text file (named by path) through the
    # qualified file_read_document tool. Self-contained `run`; router calls it on a
    # tier-2 gate.
    from app.agent.skills import read_document as _readdoc

    register(_readdoc.SKILL)
    # make_table — turn pasted delimited rows into a downloadable CSV/Excel artifact
    # through the qualified make_table tool. Self-contained `run`; tier-2 gate.
    from app.agent.skills import make_table as _maketable

    register(_maketable.SKILL)
    # Phase 5 (security-first): deterministic find/list-files. User-triggered only;
    # lists completely, filters the blacklist per node, stops before reading content.
    from app.agent.skills import file_browse as _filebrowse

    register(_filebrowse.SKILL)
    # YouTube play — 「播 X」opens YouTube by URL (search results or a given link),
    # never visual clicking. Self-contained `run`; router dispatches on a tier-2 gate.
    from app.agent.skills import youtube_play as _ytplay

    register(_ytplay.SKILL)
    # read_webpage — read a PUBLIC url's text in the BACKGROUND by HTTP (no visual,
    # no login), SSRF + injection-safe; summarise. Self-contained run; tier-2 gate.
    from app.agent.skills import read_webpage as _readweb

    register(_readweb.SKILL)


def all_specs() -> list[SkillSpec]:
    ensure_loaded()
    return list(_REGISTRY.values())


def get(name: str) -> Optional[SkillSpec]:
    ensure_loaded()
    return _REGISTRY.get(name)


def enabled_specs() -> list[SkillSpec]:
    """Skills that are verified/enabled (the only ones eligible for selection)."""
    return [s for s in all_specs() if s.enabled]


def tier_specs(tier: int) -> list[SkillSpec]:
    """Enabled skills in a given dispatch tier (1 = pre-understanding top dispatch,
    2 = post-understanding). Keeps a tier-2 skill from leaking into the top stage."""
    return [s for s in enabled_specs() if s.tier == tier]


def eligible_skills(message: str, context: Optional[dict] = None,
                    *, candidates: Optional[list[SkillSpec]] = None) -> list[SkillSpec]:
    """Candidates whose preconditions hold for this message+context.

    `candidates` lets a caller (or a test) scope the pool; default = all enabled
    skills in the registry.
    """
    pool = candidates if candidates is not None else enabled_specs()
    return [s for s in pool if s.is_eligible(message, context)]


def _reset_for_tests(*, autoload: bool = False) -> None:
    """Clear the registry (tests only — keeps suites isolated).

    Default `autoload=False` leaves the registry empty AND suppresses the
    self-registering import, so unit tests that register their own fixture skills
    are not polluted by the real skills. Pass `autoload=True` to load the real
    registered skills (for tests that exercise an actual skill).
    """
    global _LOADED
    _REGISTRY.clear()
    _EXECUTORS.clear()
    _LOADED = not autoload
    if autoload:
        ensure_loaded()
