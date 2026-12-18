"""What a model has shown about itself, kept between runs.

Some things about a model are not in any list. Google's model list says every model
「thinks」 (`thinking: true` - gemini-3.5-flash-lite and Gemma 4 included), yet
gemini-3.5-flash-lite refuses a thinking BUDGET with a bare 400, and one OpenAI model
refuses tools unless `reasoning_effort` is 「none」. The only way to know is to be refused
once - and what was learned was kept in the memory of one process: every start of the
server, the orb and each helper paid the refused request again, and on OpenAI every tool
round paid it (the request body was rebuilt without the fix each time).

A fact is learned from the provider's own answer, written to the settings store, shared by
every process, and forgotten after KEEP_SECONDS so a model that changes is asked again.
No model id is named here: the facts are keyed by whatever id was asked.
"""

from __future__ import annotations

import threading
import time
from typing import Any

_SETTING = "model_facts"
KEEP_SECONDS = 30 * 24 * 3600
_RELOAD_SECONDS = 120.0            # another process may have learned something meanwhile

# Facts in use (the value is True unless said otherwise):
NO_THINKING_BUDGET = "no_thinking_budget"               # refuses generationConfig.thinkingConfig.thinkingBudget
TOOLS_NEED_REASONING_OFF = "tools_need_reasoning_off"   # tools only with reasoning_effort "none"

_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"data": {}, "at": 0.0}


def _read_store() -> dict:
    from app.db import database

    data = database.get_setting(_SETTING, None)
    return data if isinstance(data, dict) else {}


def _data(fresh: bool = False) -> dict:
    now = time.time()
    with _LOCK:
        if fresh or now - float(_CACHE["at"]) > _RELOAD_SECONDS:
            try:
                _CACHE["data"] = _read_store()
            except Exception:  # noqa: BLE001 - no store: what this process learned still counts
                pass
            _CACHE["at"] = now
        return _CACHE["data"]


def known(provider: str, model: str, fact: str, default: Any = None) -> Any:
    """The learned value of `fact` for this model, or `default` (never learned / too old)."""
    entry = ((_data().get(str(provider)) or {}).get(str(model)) or {}).get(fact)
    if not isinstance(entry, dict) or time.time() - float(entry.get("at") or 0) > KEEP_SECONDS:
        return default
    return entry.get("value", default)


def learn(provider: str, model: str, fact: str, value: Any = True) -> None:
    if not model:
        return
    data = dict(_data(fresh=True))
    models = dict(data.get(str(provider)) or {})
    facts = dict(models.get(str(model)) or {})
    facts[fact] = {"value": value, "at": time.time()}
    models[str(model)] = facts
    data[str(provider)] = models
    _store(data)


def forget(provider: str, model: str, fact: str) -> None:
    data = dict(_data(fresh=True))
    models = dict(data.get(str(provider)) or {})
    facts = dict(models.get(str(model)) or {})
    if fact not in facts:
        return
    facts.pop(fact, None)
    models[str(model)] = facts
    data[str(provider)] = models
    _store(data)


def _store(data: dict) -> None:
    with _LOCK:
        _CACHE["data"], _CACHE["at"] = data, time.time()
    try:
        from app.db import database

        database.set_setting(_SETTING, data)
    except Exception:  # noqa: BLE001 - kept for this process at least
        pass


def clear() -> None:
    """Forget everything (a different key was saved; tests)."""
    _store({})


class Learned:
    """The models that share one learned fact, used like a set of ids.

    A refusal is a GUESS at the fact until the same request, sent the other way, is
    answered: `try_out` holds it for this process and a few minutes, `confirm` keeps it
    (30 days, every process). It was kept at the refusal and taken back only when the very
    next answer was another 400 - a retry that met a used minute, a timeout or a stop left
    a Flash model asked with no thinking setting, by every process, for a month
    (review, 2026-11-11)."""

    TRIAL_S = 600.0

    def __init__(self, provider: str, fact: str) -> None:
        self.provider, self.fact = provider, fact
        self._trial: dict[str, float] = {}

    def __contains__(self, model: object) -> bool:
        name = str(model or "")
        return self._trial.get(name, 0.0) > time.time() or known(self.provider, name, self.fact) is True

    def add(self, model: str) -> None:
        self._trial.pop(str(model or ""), None)
        learn(self.provider, model, self.fact, True)

    def try_out(self, model: str) -> None:
        if model:
            self._trial[str(model)] = time.time() + self.TRIAL_S

    def confirm(self, model: str) -> None:
        if self._trial.pop(str(model or ""), None) is not None:
            learn(self.provider, model, self.fact, True)

    def discard(self, model: str) -> None:
        self._trial.pop(str(model or ""), None)
        forget(self.provider, model, self.fact)
