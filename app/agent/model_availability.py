"""Which model ids actually answer today, as opposed to which ones we wrote down.

The model ids in ``model_router`` are pinned strings. That is deliberate -- one
place owns them -- but it means a provider retiring an id takes 小言 with it:
the call raises 404 and there is no second attempt. Measured on this machine, a
retired id fails as

    HTTP Error 404: models/... is not found for API version v1beta

with nothing catching it. Nobody's API key changes when a provider ships new
models; what breaks is the id we hardcoded against, and that will happen without
warning on a machine nobody is watching.

The other half is the opposite problem. This key could call gemini-3.7-flash and
gemini-3.8-flash while 小言 was pinned to 3.5, so it was running on older models
than it had access to.

**Being listed is not being callable.** gemini-3.6-flash appears in the provider's
own ListModels output on this key and returns HTTP 400 when actually called. So a
model counts as available only when a real call to it has come back -- listing is
a source of candidates, never of verdicts. This is the same rule the tool contract
gate applies to tools, for the same reason.

Everything here is cached and offline-safe. With no cache and no network, callers
get the pinned default and behave exactly as before.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

_SETTING = "model_availability"
# A day: long enough not to probe on every start, short enough that a retirement is
# picked up without anybody noticing it happened.
TTL_SECONDS = 24 * 60 * 60
# How often the model list is read and each tier re-proven. Weekly, not daily: the
# re-proof costs a few tiny calls per tier and the user asked for it to be weekly.
# Nothing waits on it - a retired model is caught at call time by note_call_failure
# and the next turn already picks another.
RECHECK_SECONDS = 7 * 24 * 60 * 60
# Least time between two re-checks that could not prove anything (offline, refused key).
RETRY_SECONDS = 6 * 60 * 60

# Ordered best-first. Each list contains the tier's pinned default, so a probe that
# finds nothing better lands back on today's behaviour and never on something worse.
PREFERENCES: dict[str, dict[str, tuple[str, ...]]] = {
    "gemini": {
        "fast": ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash",
                 "gemini-flash-latest"),
        # 3.8-flash measured against 3.1-pro on twelve asks that route here
        # (2026-10-05): same judged quality, a third of the time. Pro stays next.
        "reasoning": ("gemini-3.8-flash", "gemini-3.1-pro-preview", "gemini-pro-latest",
                      "gemini-3.5-flash"),
        # Not reordered on one sample: 3.8 answered a screenshot faster and with fewer
        # targets than 3.5, and fewer targets is not evidence of anything either way.
        # Newer goes first only where it was actually measured to be at least as good.
        "vision": ("gemini-3.5-flash", "gemini-3.8-flash", "gemini-flash-latest"),
    },
}


def _now() -> float:
    return time.time()


def _load() -> dict[str, Any]:
    from app.db import database

    data = database.get_setting(_SETTING, None)
    return data if isinstance(data, dict) else {}


def _save(data: dict[str, Any]) -> None:
    from app.db import database

    database.set_setting(_SETTING, data)


# Newer releases of the families already trusted, found in the provider's own model
# list. Only for the brain tiers: vision was measured and newer was not better there,
# so it stays as authored. The list only NOMINATES - a nominee still has to make a
# real tool call in refresh() before anything uses it.
_DISCOVERED_TIERS = ("fast", "reasoning")
_FAMILY = {"fast": re.compile(r"^gemini-([0-9]+(?:[.][0-9]+)*)-flash$"),
           "reasoning": re.compile(r"^gemini-([0-9]+(?:[.][0-9]+)*)-pro(?:-preview)?$")}


def _version(model_id: str, tier: str) -> tuple[int, ...] | None:
    match = _FAMILY[tier].match(model_id or "")
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def newer_than_known(provider: str, tier: str, listed_ids: list[str]) -> list[str]:
    """Listed ids of this tier's family that are newer than any id we already know.

    Newest first; at the same version a stable id goes before a -preview one. Variants
    (-lite, -image, -tts, -customtools) are not the same model and are never nominated.
    """
    if provider != "gemini" or tier not in _DISCOVERED_TIERS:
        return []
    known = [v for v in (_version(m, tier) for m in PREFERENCES.get(provider, {}).get(tier, ())) if v]
    best = max(known) if known else ()
    found = []
    for model_id in listed_ids or []:
        version = _version(model_id, tier)
        if version and version > best:
            found.append((version, not model_id.endswith("-preview"), model_id))
    return [model_id for _, _, model_id in sorted(found, reverse=True)]


def discovered(provider: str, tier: str) -> list[str]:
    """Nominees from the last cached model list. Offline: reads the cache only."""
    listing = (_load().get(provider) or {}).get("listed") or {}
    return newer_than_known(provider, tier, listing.get("ids") or [])


# The free-tier chain grows by itself (owner, 2026-10-27: 「我們的備用模型要增加 而且要小言
# 自動增加 只要發現Gemini 模型有新的就會主動抓取來做」). A free key's allowance is per model,
# so every model the key can call is another day's worth of requests - and the fixed chain
# in model_router was measured once (2026-10-10) and only ever shrank as Google retired ids.
# Newer Flash / Flash-Lite releases found in the weekly model list are each asked one tiny
# tool question; one that answers it is added, one that does not is left alone for a month.
_FREE_FAMILY = re.compile(r"^gemini-([0-9]+(?:[.][0-9]+)*)-flash(-lite)?(?:-preview)?$")
# Each probe is one request of the NEW model's own allowance; a handful a week at most.
FREE_PROBES_PER_CHECK = 3
FREE_REJECTED_SECONDS = 30 * 24 * 60 * 60
# Why a model came back as one this key cannot call (404, a free 「limit: 0」, 「not found」):
# such a model is left out of the free chain for a week, not re-asked every day.
_RETIRED_REASONS = ("not_callable_with_this_key", "retired_or_unknown")


def _free_family(model_id: str) -> tuple[str, tuple[int, ...]] | None:
    match = _FREE_FAMILY.match(model_id or "")
    if not match:
        return None
    return ("lite" if match.group(2) else "flash",
            tuple(int(part) for part in match.group(1).split(".")))


def free_nominees(fixed, listed_ids) -> list[str]:
    """Listed free Flash / Flash-Lite ids newer than any of their family in `fixed`.

    Newest first; at the same version Flash before Flash-Lite and a stable id before a
    -preview one. Aliases
    (-latest share another model's allowance) and variants (-tts, -image, -live, omni)
    are not new models and are never nominated.
    """
    best: dict[str, tuple[int, ...]] = {}
    for model in fixed or ():
        fam = _free_family(model)
        if fam and fam[1] > best.get(fam[0], ()):
            best[fam[0]] = fam[1]
    found = []
    for model in listed_ids or []:
        fam = _free_family(model)
        if fam and model not in (fixed or ()) and fam[1] > best.get(fam[0], ()):
            found.append((fam[1], fam[0] == "flash", not model.endswith("-preview"), model))
    return [model for *_, model in sorted(found, reverse=True)]


def free_chain(provider: str, fixed) -> tuple[str, ...]:
    """The free-tier chain this key walks: newer models found and proven on this key go
    first in their family (Flash before Flash-Lite, Gemma last), then the fixed ones; a
    model this key could not call (404 / 「limit: 0」) in the last week is left out."""
    fixed = tuple(fixed or ())
    entry = _load().get(provider) or {}
    now = _now()
    retired = {m for m, at in (entry.get("retired") or {}).items() if now - float(at or 0) <= RECHECK_SECONDS}
    found = [m for m in ((entry.get("free_found") or {}).get("models") or []) if _free_family(m)]
    if not found and not retired:
        return fixed
    new_flash = [m for m in found if _free_family(m)[0] == "flash" and m not in fixed]
    new_lite = [m for m in found if _free_family(m)[0] == "lite" and m not in fixed]
    out: list[str] = []
    for model in fixed:
        fam = _free_family(model)
        out += new_flash                                     # newest Flash before every other
        new_flash = []
        if new_lite and (fam is None or fam[0] == "lite"):   # newest Lite before the other Lites
            out += new_lite
            new_lite = []
        out.append(model)
    out += new_flash + new_lite
    return tuple(m for m in out if m not in retired)


def refresh_free_chain(provider: str = "gemini", *, fixed=None, probe_fn=None) -> dict[str, Any]:
    """Once a week: nominate newer free models from the provider's own list, ask each one
    a tool question (a few at most), keep the ones that answer. Nothing found, no key or
    no network: the chain stays what it was."""
    if provider != "gemini":
        return {}
    entry = _load().get(provider) or {}
    found_entry = entry.get("free_found") or {}
    if found_entry and _now() - float(found_entry.get("checked_at") or 0) <= RECHECK_SECONDS:
        return {"skipped": "checked_this_week"}
    if fixed is None:
        from app.agent import model_router

        fixed = model_router.FREE_TIER_CHAIN.get(provider, ())
    _refresh_listing(provider)
    data = _load()
    entry = data.setdefault(provider, {})
    listed = (entry.get("listed") or {}).get("ids")
    if not listed:
        return {"skipped": "no_model_list"}
    now = _now()
    rejected = {m: at for m, at in (entry.get("free_rejected") or {}).items()
                if now - float(at or 0) <= FREE_REJECTED_SECONDS}
    gone = set(unusable(provider))
    # A found model Google no longer lists, or that this key could not call since, is
    # dropped - not one that is merely busy or out of today's allowance at this moment
    # (it left the chain for a week; review, 2026-11-11).
    closed = _not_callable(provider)
    kept = [m for m in (found_entry.get("models") or []) if m in listed and m not in closed]
    outcome: dict[str, Any] = {"found": [], "rejected": [], "kept": list(kept)}
    probe_fn = probe_fn or (lambda model: probe_verdict(provider, model, needs_tools=True))
    asked = 0
    for model in free_nominees(fixed, listed):
        if model in kept or model in rejected or model in gone:
            continue
        if asked >= FREE_PROBES_PER_CHECK:
            break
        asked += 1
        verdict = probe_fn(model)
        if verdict:
            kept.append(model)
            outcome["found"].append(model)
        elif verdict is None:
            # Could not be asked just now (busy, this minute used, offline): no verdict,
            # so it is asked again at the next check instead of being set aside a month.
            outcome.setdefault("undecided", []).append(model)
        else:
            rejected[model] = now
            outcome["rejected"].append(model)
    data = _load()
    entry = data.setdefault(provider, {})
    order = {m: i for i, m in enumerate(free_nominees(fixed, kept))}
    entry["free_found"] = {"models": sorted(kept, key=lambda m: order.get(m, len(order))),
                           "checked_at": now}
    entry["free_rejected"] = rejected
    _save(data)
    if outcome["found"] or outcome["rejected"]:
        logger.info("free model chain checked provider=%s found=%s rejected=%s",
                    provider, outcome["found"], outcome["rejected"])
    return outcome


def forget_key(provider: str) -> None:
    """A different key was saved: what the old key could and could not call (spent
    allowances, refused models, free-key marks, models found for it) says nothing about
    the new one. The provider starts again from the pinned defaults."""
    data = _load()
    if provider in data:
        data.pop(provider, None)
        _save(data)
    for key in [k for k in _ANSWER_NOTED if k[0] == provider]:
        _ANSWER_NOTED.pop(key, None)


def weekly_check(provider: str) -> dict[str, Any]:
    """Re-prove each tier when the week's check is due, then grow the free chain. Costs one
    tiny call per tier plus a few for new free models, at most once a week."""
    from app.agent import model_router

    outcome: dict[str, Any] = {}
    tiers = ("fast", "reasoning", "vision")
    tried = float((_load().get(provider) or {}).get("tiers_tried_at") or 0)
    # A tier nothing could prove stays stale; asking again every hour would spend a free
    # key's requests on the same refusals. Six hours between tries, as before.
    if any(is_stale(provider, t) for t in tiers) and _now() - tried >= RETRY_SECONDS:
        data = _load()
        data.setdefault(provider, {})["tiers_tried_at"] = _now()
        _save(data)
        defaults = {t: model_router.select_model(provider, t) or "" for t in tiers}
        outcome = refresh(provider, tiers, defaults=defaults)
    free = refresh_free_chain(provider)
    if free.get("found") or free.get("rejected"):
        outcome["free_chain"] = free
    return outcome


def _refresh_listing(provider: str) -> None:
    """Fetch the provider's model list at most once a week. No key or no network: skip."""
    if provider != "gemini":
        return
    listing = (_load().get(provider) or {}).get("listed") or {}
    if listing and _now() - float(listing.get("at") or 0) <= RECHECK_SECONDS:
        return
    from app.providers import connectivity_probe

    ids = connectivity_probe.list_models(provider)
    if ids is None:
        return
    data = _load()
    data.setdefault(provider, {})["listed"] = {"ids": ids, "at": _now()}
    _save(data)


def candidates(provider: str, tier: str, default: str = "") -> list[str]:
    """Ordered ids to try for this tier. The pinned default is always among them.

    The authored order is kept as written. An earlier version moved the pinned
    default to the end so it would act as a last resort -- which demoted it even
    where it was deliberately the FIRST preference, and quietly switched the vision
    and reasoning tiers to models nothing had compared them against. A preference
    list means what it says; the default only needs adding when it is missing.
    """
    listed = list(PREFERENCES.get(provider, {}).get(tier, ()))
    if tier in _DISCOVERED_TIERS:
        listed = [m for m in discovered(provider, tier) if m not in listed] + listed
    if default and default not in listed:
        listed.append(default)
    return listed


def preferred(provider: str, tier: str) -> Optional[str]:
    """The cached verdict for this tier, or None when there is not one.

    None means 「nothing has been proven」 and the caller keeps its pinned default.
    It must never be read as 「no model works」.
    """
    entry = (_load().get(provider) or {}).get(tier) or {}
    model = str(entry.get("model") or "")
    if not model:
        return None
    # An old verdict is still the last model that actually answered. It used to be
    # dropped after a day, which put the tier back on the older pinned default and
    # kept it there until the next restart - and 小言 runs for days. Age decides when
    # to re-check (is_stale), not whether to trust; a real failure is what drops it.
    if model in set(unusable(provider)):
        return None
    return model


def is_stale(provider: str, tier: str) -> bool:
    """Has this tier gone a week without being re-proven (or never been proven)?

    A verdict proven against a different preference order is stale too: reordering a
    tier otherwise waited up to a week, and the old first choice kept answering.
    """
    entry = (_load().get(provider) or {}).get(tier) or {}
    if entry.get("model") and entry.get("order") != candidates(provider, tier):
        return True
    return not entry.get("model") or _now() - float(entry.get("checked_at") or 0) > RECHECK_SECONDS


def unusable(provider: str, *, include_busy: bool = True) -> list[str]:
    """Ids that have failed a real call and should not be tried again for now - and
    ids whose free daily allowance is used up until it resets. `include_busy=False`
    leaves out the quarter-hour busy spell: speech has two or three models and keeps
    its own rest of seconds, and one 503 seen by the brain (or one helper that timed
    out) took cloud recognition away for fifteen minutes (review, 2026-11-11)."""
    entry = _load().get(provider) or {}
    dead = entry.get("unusable") or {}
    spent = entry.get("spent_today") or {}
    busy = (entry.get("busy") or {}) if include_busy else {}
    out = [model for model, at in dead.items() if _now() - float(at or 0) <= TTL_SECONDS]
    out += [model for model, until in spent.items() if float(until or 0) > _now() and model not in out]
    out += [model for model, until in busy.items() if float(until or 0) > _now() and model not in out]
    # Another name for the same model shares its spent allowance and its busy spell: the
    # footage look started on gemini-flash-latest with 3.8-flash marked busy and waited
    # 90 s on it (free key, 2026-10-29).
    for alias, real in _SAME_MODEL.get(provider, {}).items():
        shared = any(float(d.get(real) or 0) > _now() for d in (spent, busy))
        if shared and alias not in out:
            out.append(alias)
    return out


# Names Google serves as another name for the same model (measured 2026-10-10:
# gemini-flash-latest answers as 3.8-flash and draws on the same allowance).
_SAME_MODEL: dict[str, dict[str, str]] = {"gemini": {"gemini-flash-latest": "gemini-3.8-flash"}}


# A model Google is too busy to serve right now (a free key's 3.8-flash held requests for
# 19-90 s and then answered 503 「high demand」, 2026-10-29): skipped for a while, then
# tried again - unlike a model that cannot be called at all.
BUSY_SECONDS = 15 * 60


def mark_busy(provider: str, model: str) -> None:
    model = str(model or "").strip()
    if not model:
        return
    data = _load()
    entry = data.setdefault(provider, {})
    entry.setdefault("busy", {})[model] = _now() + BUSY_SECONDS
    entry.setdefault("troubled", {})[model] = _now()
    log = [t for t in (entry.setdefault("trouble_log", {}).get(model) or [])
           if _now() - float(t) <= FREE_KEY_KEEP_SECONDS]
    entry["trouble_log"][model] = (log + [_now()])[-6:]
    _save(data)
    logger.info("model busy, skipped for a while provider=%s model=%s", provider, model)


# Which models answered lately and which held a request or said 「busy」: once a busy spell
# is over the chain's own order put the same models first again - a free key's 3.5-flash
# said 503, the walk went to 3.8-flash and then 3.7-flash, each held the round 75 s with
# nothing back, and the film turn ended 「想太久」 while 3-flash-preview answered a long tool
# call in 15 s (2026-10-29, measured). A walk now tries the ones that answered first.
ANSWERED_KEEP_SECONDS = 3 * 3600
TROUBLED_KEEP_SECONDS = 6 * 3600
_ANSWER_NOTED: dict[tuple[str, str], float] = {}


def mark_silent(provider: str, model: str) -> None:
    """A round waited on this model and it did not answer a one-word question either:
    busy for a while, and - on any key - not where the next turns start until it has
    answered again (start_model)."""
    model = str(model or "").strip()
    if not model:
        return
    mark_busy(provider, model)
    data = _load()
    data.setdefault(provider, {}).setdefault("silent", {})[model] = _now()
    _save(data)


def mark_answered(provider: str, model: str) -> None:
    """This model just answered. Written at most every two minutes per model."""
    model = str(model or "").strip()
    if not model or _now() - _ANSWER_NOTED.get((provider, model), 0.0) < 120:
        return
    _ANSWER_NOTED[(provider, model)] = _now()
    data = _load()
    entry = data.setdefault(provider, {})
    entry.setdefault("answered", {})[model] = _now()
    (entry.get("retired") or {}).pop(model, None)        # it answers again
    _save(data)


# On a free key a model that held requests again and again stays at the back even after
# it answers once in between: gemini-3.8-flash answered at 09:30, the next turn's walk put
# it first again and it held the round 20 s, then 3.7-flash 20 s more, while 3.6-flash
# answered in 2 s (accuracy benchmark, free key, 2026-11-09; the same two models held
# requests on 10-29 and 11-02).
REPEATED_TROUBLE = 2


def _troubled_often(entry: dict, model: str, now: float) -> bool:
    if not is_free_key_entry(entry, now):
        return False
    log = (entry.get("trouble_log") or {}).get(model) or []
    return sum(1 for t in log if now - float(t) <= FREE_KEY_KEEP_SECONDS) >= REPEATED_TROUBLE


def walk_order(provider: str, chain) -> list[str]:
    """`chain` with the models that answered lately first and the ones that were busy or
    held a request lately last (since their last answer, or - on a free key - again and
    again these last days); the chain's own order otherwise."""
    entry = _load().get(provider) or {}
    answered = entry.get("answered") or {}
    troubled = entry.get("troubled") or {}
    now = _now()

    def rank(model: str) -> int:
        ok = float(answered.get(model) or 0)
        bad = float(troubled.get(model) or 0)
        if bad and now - bad <= TROUBLED_KEEP_SECONDS and bad >= ok:
            return 2
        if _troubled_often(entry, model, now):
            return 2
        if ok and now - ok <= ANSWERED_KEEP_SECONDS:
            return 0
        return 1

    from app.agent import model_router

    models = list(chain)
    # A last-resort model (Gemma) stays last however lately it answered.
    return sorted(models, key=lambda m: (model_router.brain_only(m), rank(m), models.index(m)))


def _troubled_since_answer(entry: dict, model: str, now: float) -> bool:
    ok = float((entry.get("answered") or {}).get(model) or 0)
    bad = float((entry.get("troubled") or {}).get(model) or 0)
    return bool(bad and now - bad <= TROUBLED_KEEP_SECONDS and bad >= ok) or _troubled_often(entry, model, now)


# A free key, known from Google's own words (a free-tier quota in a 429). Its busy models
# hold a request for a minute or more where a paid key's answer in seconds; on two free
# keys (2026-10-29, 2026-11-02) gemini-3.8-flash and 3.7-flash did, while others answered.
FREE_KEY_KEEP_SECONDS = 3 * 24 * 3600


def mark_free_key(provider: str) -> None:
    data = _load()
    entry = data.setdefault(provider, {})
    if _now() - float(entry.get("free_key") or 0) < 3600:
        return
    entry["free_key"] = _now()
    _save(data)


def is_free_key(provider: str) -> bool:
    return is_free_key_entry(_load().get(provider) or {}, _now())


def is_free_key_entry(entry: dict, now: float) -> bool:
    return now - float(entry.get("free_key") or 0) <= FREE_KEY_KEEP_SECONDS


def start_model(provider: str, model: str, chain) -> str:
    """Where a free key's request starts: not on a model that held a request (or said
    busy) since it last answered, when another free model is there to ask. A paid key
    keeps its chosen model - one busy answer there is no reason to change brains."""
    entry = _load().get(provider) or {}
    now = _now()
    # ... nor, on any key, on one that did not answer a one-word question when a round
    # waited on it (mark_silent): that is not 「one busy answer」.
    silent = now - float((entry.get("silent") or {}).get(model) or 0) <= TROUBLED_KEEP_SECONDS
    if not is_free_key(provider) and not silent:
        return model
    if not _troubled_since_answer(entry, model, now):
        return model
    gone = set(unusable(provider))
    for m in walk_order(provider, chain):
        if m != model and m not in gone and not _troubled_since_answer(entry, m, now):
            return m
    return model


def next_daily_reset(now: Optional[float] = None) -> float:
    """When Google's free daily allowance comes back: midnight Pacific time (15:00 or
    16:00 in Taiwan). Without the time-zone database, midnight at UTC-7 - an hour
    early in winter costs one refused request, an hour late would cost an hour."""
    import datetime as dt

    now_dt = dt.datetime.fromtimestamp(now if now is not None else _now(), dt.timezone.utc)
    try:
        from zoneinfo import ZoneInfo

        pacific = now_dt.astimezone(ZoneInfo("America/Los_Angeles"))
        tomorrow = (pacific + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return tomorrow.timestamp()
    except Exception:  # noqa: BLE001 - no tz database on this machine
        local = now_dt - dt.timedelta(hours=7)
        nxt = (local + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return (nxt + dt.timedelta(hours=7)).timestamp()


def mark_spent_today(provider: str, model: str) -> None:
    """This model's free daily allowance is used up: skip it until the reset."""
    model = str(model or "").strip()
    if not model:
        return
    data = _load()
    data.setdefault(provider, {}).setdefault("spent_today", {})[model] = next_daily_reset()
    _save(data)
    logger.info("model daily allowance spent provider=%s model=%s", provider, model)


def spent_today(provider: str) -> list[str]:
    spent = (_load().get(provider) or {}).get("spent_today") or {}
    return [m for m, until in spent.items() if float(until or 0) > _now()]


def mark_unusable(provider: str, model: str, reason: str = "") -> None:
    """Record that this id did not answer, so the next selection skips it."""
    model = str(model or "").strip()
    if not model:
        return
    data = _load()
    entry = data.setdefault(provider, {})
    entry.setdefault("unusable", {})[model] = _now()
    if reason in _RETIRED_REASONS:
        entry.setdefault("retired", {})[model] = _now()
        found = entry.get("free_found") or {}
        if model in (found.get("models") or []):
            found["models"] = [m for m in found["models"] if m != model]
    for tier in list(entry.keys()):
        if isinstance(entry.get(tier), dict) and entry[tier].get("model") == model:
            entry[tier] = {}
    _save(data)
    logger.info("model marked unusable provider=%s model=%s reason=%s",
                provider, model, reason or "call_failed")


def remember(provider: str, tier: str, model: str) -> None:
    data = _load()
    data.setdefault(provider, {})[tier] = {"model": model, "checked_at": _now(),
                                           "order": candidates(provider, tier)}
    _save(data)


# A brain that answers 1+1 and cannot call a tool is no use to the agent loop -
# gpt-5.6-luna answered text and rejected every request that carried tools. The
# brain tiers are proven with a tool call; vision with an answer.
_PROBE_TOOL = {"name": "add_numbers", "description": "Add two integers and return the sum.",
               "parameters_schema": {"type": "object", "required": ["a", "b"], "properties": {
                   "a": {"type": "integer"}, "b": {"type": "integer"}}}}


def _not_callable(provider: str) -> set[str]:
    """Ids this key could not call at all (within the keeping time) - not busy, not spent."""
    dead = (_load().get(provider) or {}).get("unusable") or {}
    return {model for model, at in dead.items() if _now() - float(at or 0) <= TTL_SECONDS}


_COULD_NOT_ASK_STATUS = (408, 429, 500, 502, 503, 504, 529)


def _could_not_ask(exc: BaseException) -> bool:
    """The question never got a real answer from the model: a limit, a busy server, the
    network. That says nothing about what the model can do."""
    code = (getattr(exc, "code", None) or getattr(exc, "status_code", None)
            or getattr(getattr(exc, "response", None), "status_code", None))
    if code in _COULD_NOT_ASK_STATUS:
        return True
    name = type(exc).__name__.lower()
    return code is None and any(w in name for w in ("timeout", "connect", "network", "protocol",
                                                    "readerror", "oserror", "urlerror", "gaierror"))


def probe(provider_name: str, model: str, *, timeout_s: float = 20.0,
          needs_tools: bool = False) -> bool:
    """Ask the model one trivial question. Answering is the only evidence accepted."""
    return probe_verdict(provider_name, model, timeout_s=timeout_s, needs_tools=needs_tools) is True


def probe_verdict(provider_name: str, model: str, *, timeout_s: float = 20.0,
                  needs_tools: bool = False) -> Optional[bool]:
    """True: it answered. False: it was asked and did not do it. None: it could not be
    asked just now (busy, a limit, offline) - no evidence either way.

    With needs_tools the answer has to be a call to the offered tool.
    """
    try:
        from app.agent.providers.select import build_provider_for

        provider, _reason = build_provider_for(provider_name)
        if provider is None:
            return False
        provider.model = model
        provider._request_timeout_s = float(timeout_s)
        if hasattr(provider, "stay_on_model"):
            provider.stay_on_model = True
        if needs_tools:
            messages = provider.build_initial_messages(
                "You can call tools.", "Use the add_numbers tool to add 1 and 1.")
            response = provider.generate(messages, [_PROBE_TOOL])
            answered = bool(getattr(response, "tool_calls", None))
        else:
            messages = provider.build_initial_messages("Answer with one digit.", "1+1")
            response = provider.generate(messages, [])
            answered = bool(str(getattr(response, "text", "") or "").strip())
    except Exception as exc:  # noqa: BLE001 - a failed probe is a negative result
        logger.info("model probe failed provider=%s model=%s: %s",
                    provider_name, model, type(exc).__name__)
        return None if _could_not_ask(exc) else False
    # The Gemini provider walks to another free model when the one asked answers 404 or
    # 「limit: 0」 - the answer then came from that other model and proves nothing about
    # this one.
    if answered and getattr(provider, "model", model) != model:
        logger.info("model probe answered by another model provider=%s asked=%s answered=%s",
                    provider_name, model, getattr(provider, "model", ""))
        return False
    return answered


def refresh(provider_name: str, tiers: tuple[str, ...] = ("fast", "reasoning", "vision"),
            *, defaults: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """Find, for each tier, the first candidate that actually answers.

    Costs one tiny call per tier in the good case, because it stops at the first
    model that works. Never leaves a tier worse off: a tier where nothing answered
    is left without a verdict, and the caller keeps its pinned default.
    """
    defaults = defaults or {}
    _refresh_listing(provider_name)
    dead = set(unusable(provider_name))
    outcome: dict[str, Any] = {"provider": provider_name, "checked": {}, "failed": []}
    for tier in tiers:
        for model in candidates(provider_name, tier, defaults.get(tier, "")):
            if model in dead:
                continue
            brain = tier in _DISCOVERED_TIERS
            if probe(provider_name, model, needs_tools=brain):
                remember(provider_name, tier, model)
                outcome["checked"][tier] = model
                break
            # A brain that will not call a tool may still see fine; only a model that
            # did not answer at all is kept out of every tier.
            if not brain:
                mark_unusable(provider_name, model, "probe_no_answer")
            dead.add(model)
            outcome["failed"].append(model)
    return outcome


# What a provider says when the id no longer exists, as opposed to when the request
# was bad or the key ran out of quota. Only the first kind means 「try another model」.
_RETIRED_MARKERS = ("is not found for api version", "not_found", "model_not_found",
                    "is not supported for generatecontent", "does not exist",
                    "unknown model", "invalid model")


def looks_retired(error: BaseException | str) -> bool:
    """Is this failure the model being gone, rather than the request being wrong?

    Quota, auth and network failures must NOT mark a model unusable: a rate-limited
    model is a working model, and blacklisting it would turn a busy hour into a
    permanent downgrade.
    """
    text = str(error or "").lower()
    if any(word in text for word in ("quota", "rate limit", "429", "resource_exhausted",
                                     "permission", "api key", "unauthenticated", "401",
                                     "403", "timeout", "timed out")):
        return False
    return any(marker in text for marker in _RETIRED_MARKERS)


def resolve(provider: str, tier: str, pinned: str) -> str:
    """The id to actually use.

    In order: the verified verdict; else the pinned default while it still works;
    else the first candidate not known to be dead. The pinned default outranks an
    unprobed newer model on purpose -- newer is not the same as working, and this
    machine has a model that the provider lists and then refuses to run. A newer id
    is only promoted past it by refresh(), which has actually called it.

    This is also what makes a retirement survivable: marking the pinned id unusable
    would not be enough on its own, because selection would fall straight back to it.
    """
    verdict = preferred(provider, tier)
    if verdict:
        return verdict
    dead = set(unusable(provider))
    if pinned and pinned not in dead:
        return pinned
    for model in candidates(provider, tier, pinned):
        if model not in dead:
            return model
    return pinned


def note_call_failure(provider: str, model: str, error: BaseException | str) -> bool:
    """Record a model that answered with 「I do not exist」. Returns True if it did.

    Called from the one place the provider is invoked, so the NEXT turn already
    picks a different model instead of failing the same way until somebody notices.
    """
    if not looks_retired(error):
        return False
    mark_unusable(provider, model, "retired_or_unknown")
    return True
