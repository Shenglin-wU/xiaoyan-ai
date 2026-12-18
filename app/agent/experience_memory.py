"""Operation experience memory — 小言 learns from its own real runs.

After each visual action we record (situation → action → outcome). Before choosing an
action we consult past experience for SIMILAR situations and bias AWAY from what failed
last time, TOWARD what worked. This is learning, not a hardcoded rule: only generic
features (page_type / element role / coarse position / task stage) are stored — never a
site selector, never an account. Persisted to disk so what it learns survives a restart.

Shape:
  situation = {page_type, stage, ...}         # where we were
  action    = {role|type, position}           # what kind of thing we acted on
  outcome   = "expanded" / "drifted_off_profile" / "clicked_image" / ...  (generic)

A per-(situation,action) aggregate (success/fail/last) drives `prior()` in [-1, 1];
`advise()` reorders candidate actions by that prior so a previously-failing kind sinks.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.agent.experience_memory")

# Generic outcome taxonomy (NOT site-specific). Anything else is treated as neutral.
SUCCESS_OUTCOMES = {
    "expanded", "read_posts", "content_read", "entered_profile", "opened",
    "played", "ok", "opened_not_yet_playing", "user_confirmed",
    # strategy-level outcomes (note_strategy); unambiguous in any context
    "completed", "reached_result",
}
FAILURE_OUTCOMES = {
    "drifted_off_profile", "drifted_off_profile_discarded", "navigated_off_profile",
    "entered_story", "clicked_image", "no_effect", "dead_video", "no_text",
    "empty_vision_response", "no_posts_found", "verification_failed",
    # human feedback: 小言 thought it succeeded but the user said it was wrong.
    "user_rejected",
    # strategy-level failures: an approach that timed out or was refused
    # is a fact about the approach, whatever it was being used for.
    "timeout", "blocked", "unreachable", "source_unusable", "refused",
}

_LOCK = threading.RLock()
_CACHE: dict[str, Any] = {"data": None}
_MAX_STATS = 1000   # cap distinct situation+action keys (prune least-used)
_MAX_LOG = 3000     # cap the raw observable log


def _dir() -> Path:
    d = paths.DATA_ROOT / "experience"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _store_path() -> Path:
    return _dir() / "experience.json"


def _log_path() -> Path:
    return _dir() / "experience_log.jsonl"


def reset_cache() -> None:
    """Drop the in-memory cache so the next read reloads from disk (restart / tests)."""
    _CACHE["data"] = None


def _load() -> dict:
    if _CACHE["data"] is not None:
        return _CACHE["data"]
    data = {"version": 1, "stats": {}}
    try:
        p = _store_path()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8")) or data
    except Exception:  # noqa: BLE001
        pass
    data.setdefault("stats", {})
    _CACHE["data"] = data
    return data


def _save(data: dict) -> None:
    try:
        _store_path().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        logger.warning("experience save failed: %s", e)


# ── situation / action normalization (generic features only) ─────────────────
def position_bucket(*, point=None, bounds=None, frame_size=None) -> str:
    """Coarse, resolution-independent position bucket (e.g. 'tr', 'cm') from a point or
    bounds, as a fraction of the frame. '?' when unknown. Generic — no pixel constants
    leak into the experience key."""
    x = y = None
    if bounds and len(bounds) == 4:
        x, y = (bounds[0] + bounds[2]) / 2.0, (bounds[1] + bounds[3]) / 2.0
    elif point and len(point) >= 2:
        x, y = point[0], point[1]
    if x is None:
        return "?"
    w, h = (frame_size or (0, 0))
    if w and h:
        fx, fy = x / w, y / h
    else:
        return "?"
    col = "l" if fx < 0.33 else ("r" if fx > 0.66 else "c")
    row = "t" if fy < 0.33 else ("b" if fy > 0.66 else "m")
    return row + col


def situation_key(situation: Optional[dict]) -> str:
    s = situation or {}
    return f"{str(s.get('page_type') or '?').lower()}|{str(s.get('stage') or '?').lower()}"


def action_key(action: Optional[dict]) -> str:
    a = action or {}
    role = str(a.get("role") or a.get("type") or "?").lower()
    return f"{role}|{str(a.get('position') or '?').lower()}"


def _key(situation, action) -> str:
    return situation_key(situation) + "##" + action_key(action)


def classify_success(outcome: str) -> Optional[bool]:
    o = (outcome or "").lower()
    if o in SUCCESS_OUTCOMES:
        return True
    if o in FAILURE_OUTCOMES:
        return False
    return None


# ── record / query ───────────────────────────────────────────────────────────
def record(situation: dict, action: dict, outcome: str) -> None:
    """Persist one experience. Never raises (learning must not break the operation)."""
    try:
        succ = classify_success(outcome)
        with _LOCK:
            data = _load()
            stats = data["stats"]
            k = _key(situation, action)
            s = stats.get(k) or {"success": 0, "fail": 0, "n": 0,
                                 "last_outcome": "", "last_success": None}
            s["n"] += 1
            s["last_outcome"] = outcome
            if succ is True:
                s["success"] += 1
                s["last_success"] = True
            elif succ is False:
                s["fail"] += 1
                s["last_success"] = False
            stats[k] = s
            if len(stats) > _MAX_STATS:   # prune least-used keys (bounded growth)
                for kk in sorted(stats, key=lambda x: stats[x]["n"])[:len(stats) - _MAX_STATS]:
                    stats.pop(kk, None)
            _save(data)
        if succ is True:                  # remember this win for possible human flip
            _note_success(situation, action)
        _append_log({"situation": situation, "action": action,
                     "outcome": outcome, "success": succ})
    except Exception as e:  # noqa: BLE001
        logger.warning("experience record failed: %s", e)


# ── task batches + human feedback (flip 'success' to 'failure' when the user says
#    a finished task was actually wrong) ────────────────────────────────────────
class ExperienceSession:
    """Single source for the feedback session state (S5). Was four module globals
    (_SEQ / _TASK / _TASK_LOG / _PENDING); now one object. Pure state container — the
    module-level functions below keep the SAME public API and delegate here, so callers
    and flip_task's behavior are byte-for-byte unchanged."""

    def __init__(self) -> None:
        self.seq = 0
        self.current_token: Optional[str] = None      # the task currently recorded into
        self.task_log: dict[str, list] = {}           # token -> [(situation, action)] wins
        self.pending: dict[str, str] = {}             # conversation_id -> token awaiting feedback

    def reset(self) -> None:
        self.seq = 0
        self.current_token = None
        self.task_log.clear()
        self.pending.clear()


_SESSION = ExperienceSession()


def start_task() -> str:
    """Begin a task: success experiences recorded until end_task() are remembered as a
    batch, so a later human correction can flip exactly THIS task's wins to failures."""
    _SESSION.seq += 1
    tok = f"task_{_SESSION.seq}"
    _SESSION.current_token = tok
    _SESSION.task_log[tok] = []
    return tok


def end_task(token: Optional[str] = None) -> None:
    _SESSION.current_token = None


def _note_success(situation: dict, action: dict) -> None:
    tok = _SESSION.current_token
    if tok and tok in _SESSION.task_log:
        _SESSION.task_log[tok].append((situation, action))


def flip_task(token: str, *, positive: bool = False) -> int:
    """Apply human feedback to a finished task's recorded wins: record each as
    user_confirmed (reinforce) or user_rejected (flip the prior negative so the same
    approach is avoided next time). Returns how many experiences were updated."""
    entries = _SESSION.task_log.get(token) or []
    outcome = "user_confirmed" if positive else "user_rejected"
    for sit, act in entries:
        record(sit, act, outcome)
    return len(entries)


def set_pending(conversation_id: str, token: str) -> None:
    if conversation_id and token:
        _SESSION.pending[conversation_id] = token


def get_pending(conversation_id: str) -> Optional[str]:
    return _SESSION.pending.get(conversation_id)


def clear_pending(conversation_id: str) -> None:
    _SESSION.pending.pop(conversation_id, None)


def _append_log(entry: dict) -> None:
    try:
        with open(_log_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def stats(situation, action) -> dict:
    with _LOCK:
        return dict(_load()["stats"].get(_key(situation, action)) or
                    {"success": 0, "fail": 0, "n": 0, "last_outcome": "", "last_success": None})


def prior(situation, action) -> float:
    """Experience bias in [-1, 1]: >0 worked before, <0 failed before. A FRESH failure
    sinks it hard (so the just-failed approach is deprioritized next time)."""
    s = stats(situation, action)
    if s["n"] == 0:
        return 0.0
    rate = (s["success"] - s["fail"]) / s["n"]
    if s.get("last_success") is False:
        rate = min(rate, -0.5)
    elif s.get("last_success") is True and rate >= 0:
        rate = max(rate, 0.3)
    return max(-1.0, min(1.0, rate))


# Which approach worked on which kind of site. A separate key namespace from the
# click memory above, on purpose: that one is keyed page_type|stage##role|position
# and already holds real learned data from a live run, which a key change would
# throw away. These keys read site|task##strategy|- and cannot collide with it.
def strategy_situation(site: str, task: str) -> dict:
    return {"page_type": str(site or "?").lower(), "stage": str(task or "?").lower()}


def strategy_action(strategy: str) -> dict:
    return {"role": str(strategy or "?").lower(), "position": "-"}


def note_strategy(site: str, task: str, strategy: str, outcome: str) -> None:
    """Remember how an approach went on this kind of site."""
    record(strategy_situation(site, task), strategy_action(strategy), outcome)


def advise(situation: dict, candidates: list, *, action_of: Callable[[Any], dict]) -> list:
    """Stable-reorder candidates best-first by experience prior; previously-failing
    kinds sink. Ties keep the original order (no churn when there's no experience)."""
    scored = [(-prior(situation, action_of(c)), i, c) for i, c in enumerate(candidates)]
    scored.sort(key=lambda t: (t[0], t[1]))
    return [c for _, _, c in scored]


# ── observability ─────────────────────────────────────────────────────────────
def summary() -> list[dict]:
    """Per-(situation,action) aggregate, worst-first, for inspection."""
    with _LOCK:
        out = []
        for k, s in _load()["stats"].items():
            sit, act = k.split("##", 1)
            out.append({"situation": sit, "action": act, **s,
                        "prior": round((s["success"] - s["fail"]) / s["n"], 2) if s["n"] else 0.0})
    out.sort(key=lambda e: (e["prior"], -e["n"]))
    return out


def timeline(limit: int = 0) -> list[dict]:
    p = _log_path()
    if not p.exists():
        return []
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:  # noqa: BLE001
        return []
    return out[-limit:] if limit else out


def clear() -> None:
    with _LOCK:
        _CACHE["data"] = {"version": 1, "stats": {}}
        _SESSION.reset()
        try:
            _store_path().unlink(missing_ok=True)
            _log_path().unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
