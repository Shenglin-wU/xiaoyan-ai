"""Model Router — the ONE place that decides which model serves which task class.

Goal (§9, §10 of the dev brief): stop using a single expensive model for every
step. Cheap/fast tasks (intent classification, entity extraction, short replies,
result summaries) go to a fast tier; hard reasoning (ambiguous multi-step tasks,
re-planning, complex research) goes to a reasoning tier; image/screen
understanding goes to a vision tier.

HARD RULE: model ids are NOT hard-coded anywhere else in the codebase. Every
caller that needs a concrete model asks this module. Providers expose only their
*default* via select_model(..., task_class="reasoning") so even their default
flows through here.

Selection inputs:
  - provider:   gemini | openai | claude
  - task_class: fast | reasoning | vision
  - mode:       auto | fast | quality | cost   (user-selectable, default auto)
  - per-tier model overrides from settings / env (optional)

The map is data, not logic, so adding a provider/model is a one-line edit.
"""

from __future__ import annotations

import os
from typing import Optional

FAST = "fast"
REASONING = "reasoning"
VISION = "vision"
TASK_CLASSES = (FAST, REASONING, VISION)

# Image-generation model ids. 小言 只用 Gemini:用 Gemini 原生生圖模型(generateContent 回 inline 圖)。
# flash-image 便宜快;免費層額度很少(可能 429),失敗時呼叫端回退本機 SVG。
_IMAGE_MODELS: dict[str, str] = {
    "gemini": "gemini-3.1-flash-image",
    # Pictures go to GPT when the owner set an OpenAI key (task_brains, 2026-11-09).
    # gpt-image-2 is the stable name on this key's model list (newer 2.5 / 2.6 entries are
    # dated variants).
    "openai": "gpt-image-2",
}

# Native audio generation via the Gemini API (same key). TTS is verified working;
# music (Lyria) is listed for the key but may need a paid tier / higher quota.
_TTS_MODELS: dict[str, str] = {
    "gemini": "gemini-3.1-flash-tts-preview",
}
_MUSIC_MODELS: dict[str, str] = {
    "gemini": "lyria-3-clip-preview",
}
_VIDEO_MODELS: dict[str, str] = {
    "gemini": "veo-3.1-fast-generate-preview",
}
# Live API (即時語音對話) — native audio dialog over a WebSocket (bidiGenerateContent).
# Half-duplex streaming voice; needs a paid/enabled key. Honest when unavailable.
_LIVE_MODELS: dict[str, str] = {
    "gemini": "gemini-3.1-flash-live-preview",
}

# Speech to text, best first (an id the account cannot use answers 400/404 and the
# next one is tried). Gemini used to transcribe through the FAST tier; once that became
# gemini-3.8-flash (p50 ~2.9 s) 32 of 46 utterances ran past the 2.1 s socket deadline
# and went to the slow second ear, so the local recogniser's guess was what got used
# (CER 22 % under room noise vs ~9 % from the cloud), and 9 of 20 noise clips came back
# as words (「好的，已經幫您調整音量」). Measured 2026-11-04 on 46 synthetic clips
# (fast speech + noisy) and 20 noise clips: 3.1-flash-lite p50 1.56 s, p90 1.8 s,
# CER 10 %, 0 failures, 0 of 20 noise clips heard as words; 3.5-flash CER 9 %, p50
# 1.7 s, but 4 of 20 noise clips became sentences.
_STT_MODELS: dict[str, tuple[str, ...]] = {
    "openai": ("gpt-4o-transcribe", "whisper-1"),
    "gemini": ("gemini-3.1-flash-lite", "gemini-3.5-flash"),
}


def stt_models(provider: str) -> tuple[str, ...]:
    """Transcription model ids for a provider, best first."""
    return _STT_MODELS.get((provider or "").strip().lower(), ())


AUTO = "auto"
MODE_FAST = "fast"
MODE_QUALITY = "quality"
MODE_COST = "cost"
MODES = (AUTO, MODE_FAST, MODE_QUALITY, MODE_COST)

# Per-provider model ids by tier. The ONLY place these strings live.
# 小言 只用 Gemini。
_MODELS: dict[str, dict[str, str]] = {
    "openai": {
        FAST: "gpt-5.6-luna",
        REASONING: "gpt-5.6-terra",
        VISION: "gpt-5.6-terra",
        "quality": "gpt-5.6",
    },
    "claude": {
        FAST: "claude-haiku-4-5-20251001",
        REASONING: "claude-sonnet-5",
        VISION: "claude-sonnet-5",
        "quality": "claude-opus-5",
    },
    "gemini": {
        # Upgraded to the Gemini 3 line — far fewer confabulations than 2.5. Real-tested callable
        # with the user's key: 3.1-pro-preview works (3-pro-preview returns 404), 3.5-flash works.
        FAST: "gemini-3.5-flash",
        # Measured 2026-10-05 on twelve asks that route here (plans, drafts, advice,
        # research), judged blind by another model: 3.8-flash scored the same as
        # 3.1-pro (4.0 / 4.0 and 3.37 / 3.30) at a third of the time (median 3.5-3.9 s
        # against 9-11 s, slowest 7 s against 25 s), for less. The quality mode keeps Pro.
        REASONING: "gemini-3.8-flash",
        # Vision uses flash: faster and far less prone to a "thinking" pass eating the
        # whole token budget and returning no final text (the brain may stay on pro).
        VISION: "gemini-3.5-flash",
        "quality": "gemini-3.1-pro-preview",
    },
    "openrouter": {
        FAST: "openrouter/auto",
        REASONING: "openrouter/auto",
        VISION: "openrouter/auto",
        "quality": "openrouter/auto",
    },
}

# USD per million tokens (input, output), by model id. Prices live here because this
# module is the only place concrete model ids are allowed - a second table keyed by
# model name elsewhere would be exactly the duplication that rule prevents.
#
# These are list prices and they change. A spend figure derived from them is an
# ESTIMATE and must be reported as one; the provider's own console is the record.
_PRICES_USD_PER_MTOK: dict[str, tuple[float, float]] = {
    "gpt-5.6": (5.0, 25.0),
    "gpt-5.6-terra": (2.0, 10.0),
    "gpt-5.6-luna": (1.0, 5.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-4-5-20251001": (1.0, 5.0),
    "gemini-3.1-pro-preview": (2.0, 10.0),
    "gemini-3.5-flash": (0.30, 2.50),
    # Read off Google's official pricing page (aistudio.google.com/docs/pricing) on
    # 2026-11-16: Standard paid tier, output price includes thinking tokens.
    "gemini-3.5-flash-lite": (0.30, 2.50),
    # Introductory price to 2026-12-31; 1.50 / 7.50 from 2027-01-01.
    "gemini-3.8-flash": (0.75, 3.75),
}


def price_per_mtok(model: str) -> tuple[float, float] | None:
    """List price (input, output) in USD per million tokens, or None if unknown.

    None is the honest answer for a model we have no published price for; the caller
    must say so rather than treat it as free."""
    return _PRICES_USD_PER_MTOK.get(str(model or "").strip())


# How a mode remaps a requested task class to an effective tier.
#   auto    : honour the requested class
#   fast    : push everything cheap unless vision is required
#   quality : push reasoning work to the strongest model
#   cost    : same as fast (cheapest viable)
def _effective_tier(task_class: str, mode: str, provider: str) -> str:
    tc = task_class if task_class in TASK_CLASSES else REASONING
    if tc == VISION:
        return VISION  # vision is a capability requirement, never downgraded
    if mode in (MODE_FAST, MODE_COST):
        return FAST
    if mode == MODE_QUALITY:
        # use the strongest available tier if the provider declares one
        return "quality" if "quality" in _MODELS.get(provider, {}) else REASONING
    return tc  # auto


def _override(provider: str, tier: str) -> Optional[str]:
    """Optional per-tier override from env (XIAOYAN_MODEL_<PROVIDER>_<TIER>)."""
    env_key = f"XIAOYAN_MODEL_{provider.upper()}_{tier.upper()}"
    val = os.environ.get(env_key, "").strip()
    return val or None


def select_model(provider: str, task_class: str = REASONING, *, mode: str = AUTO,
                 overrides: Optional[dict] = None) -> Optional[str]:
    """Return the concrete model id for (provider, task_class, mode), or None.

    overrides: optional {tier: model_id} from user settings, highest priority
    after env. None is returned only for an unknown provider — callers then fall
    back to the provider's own constructor default.
    """
    provider = (provider or "").lower()
    table = _MODELS.get(provider)
    if not table:
        return None
    mode = mode if mode in MODES else AUTO
    tier = _effective_tier(task_class, mode, provider)
    env = _override(provider, tier)
    if env:
        return env
    if overrides and overrides.get(tier):
        return overrides[tier]
    pinned = table.get(tier) or table.get(REASONING)
    # A pinned id is a guess about what the provider still serves. model_availability
    # holds what actually answered a real call, so a retirement stops being fatal and a
    # newer model that was verified gets used. No cache and no network means no verdict,
    # and the pinned default is returned exactly as before.
    return _resolve(provider, tier, pinned)


def _resolve(provider: str, tier: str, pinned: Optional[str]) -> Optional[str]:
    """The verified model for this tier, or the pinned id when nothing is known.

    Imported inside the function on purpose: model_availability reads the database,
    and this module is imported by nearly everything, including code paths that must
    not pull the database in at import time.
    """
    try:
        from app.agent import model_availability

        return model_availability.resolve(provider, tier, pinned or "") or pinned
    except Exception:  # noqa: BLE001 - model selection must never fail on a cache read
        return pinned


# Short one-shot TEXT helper jobs - rank a handful of headlines, turn a topic into
# search words, say a fixed reply in 小言's words, a spoken acknowledgement. No tools,
# a few hundred tokens, and someone is waiting for each. Not the FAST tier: that tier
# is the brain for simple turns and follows the newest model that proved it can call
# tools (3.8-flash), which thinks before answering. Measured 2026-10-24: headline
# ranking 6.6 s -> 1.4 s, topic words 3.1 s -> 1.3 s, the reworded reply 2.0 s -> 1.4 s,
# same picks; the whole news list ~12 s -> ~4.5 s.
# Speech to text is NOT moved here: on the same day 3.5-flash was ~1 s faster per clip
# but once heard 「小言起床」 as 「設鬧鐘早上六點」 - an invented command - in 30 clips,
# where 3.8-flash only misheard words.
_LIGHT_MODELS: dict[str, str] = {
    "gemini": "gemini-3.5-flash",
}


def light_model(provider: str) -> Optional[str]:
    """The model for a short helper job; the FAST tier when there is none to use."""
    provider = (provider or "").lower()
    env = _override(provider, "light")
    if env:
        return env
    pinned = _LIGHT_MODELS.get(provider)
    if pinned:
        try:
            from app.agent import model_availability

            if pinned not in set(model_availability.unusable(provider)):
                return pinned
        except Exception:  # noqa: BLE001 - not knowing keeps the measured choice
            return pinned
    return select_model(provider, FAST)


def default_model(provider: str) -> Optional[str]:
    """The provider's canonical reasoning-tier model (the agent-loop brain)."""
    return select_model(provider, REASONING, mode=AUTO)


def image_model(provider: str = "openai") -> Optional[str]:
    """The image-generation model id for a provider (env-overridable)."""
    env = os.environ.get(f"XIAOYAN_IMAGE_MODEL_{(provider or '').upper()}", "").strip()
    return env or _IMAGE_MODELS.get((provider or "").lower())


# Free-tier models, in the order a FREE key walks them when one runs out - for the
# minute or for the day. Measured with a real free key (2026-10-10): each model has its
# OWN allowance, 5 requests a minute and 20 a day on gemini-3.8-flash, so a free key that
# stops at the first spent model is used up after a few tasks; walking these six gives
# about 120 a day and ~30 a minute. Each answered a tool call with that free key;
# gemini-2.5-flash / 3.6-flash-lite / 3.8-flash-lite / 2.5-flash-lite answered 404, and
# gemini-flash-latest is 3.8-flash under another name (same allowance).
FREE_TIER_CHAIN = {
    "gemini": ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3-flash-preview",
               "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
               # The last resort when every Gemini model above is spent: Google's open Gemma 4
               # on the same key, with a far larger free daily allowance (a user, 2026-11-02:
               # 「想剪另一部，小言就罷工」). Measured: both call tools correctly, 1.4 s a round
               # with minimal thinking; a picture took 120 s, so helpers never walk here.
               "gemma-4-31b-it", "gemma-4-26b-a4b-it"),
}

# Models the brain may fall back to but the helpers (footage watching, speech, screen
# reading - mostly pictures and sound) do not.
BRAIN_ONLY_PREFIXES = ("gemma-",)


def brain_only(model: str) -> bool:
    return str(model or "").startswith(BRAIN_ONLY_PREFIXES)


# How a model is asked to think - a choice of speed against depth, made HERE with the other
# model ids (it was a 「"flash" in the name」 inside the provider and a 「"3.5" in the name」
# inside a helper). Whether a model ACCEPTS the setting is not a matter of its name: that
# is learned from its own refusal and kept (model_facts).
#   OFF      answer without a thinking pass: measured ~0.7 s against ~2.9 s on a simple call
#   MINIMAL  Gemma 4 refuses a budget and thinks 5-11 s a round without a level; at the
#            minimal level a round takes ~1.4 s (2026-11-02)
#   BOUNDED  the deep models keep a bounded budget, so thinking cannot starve the answer
THINK_OFF, THINK_MINIMAL, THINK_BOUNDED = "off", "minimal", "bounded"
_THINK_OFF_FAMILIES = {"gemini": ("-flash",)}          # every Flash and Flash-Lite release


def thinking_mode(provider: str, model: str) -> str:
    """THINK_OFF / THINK_MINIMAL / THINK_BOUNDED for this model."""
    model = str(model or "").lower()
    if brain_only(model):
        return THINK_MINIMAL
    if any(family in model for family in _THINK_OFF_FAMILIES.get((provider or "").lower(), ())):
        return THINK_OFF
    return THINK_BOUNDED


# Gemma 4 takes at most 16,000 input tokens a minute per model - measured on a paid
# Tier 2 key (quotaId GenerateContentPaidTierInputTokensPerModelPerMinute, quotaValue
# 16000); a free key gets no more. A film turn's first request was 24,600 tokens, so
# Gemma can only take the smaller turns; a request that cannot fit is not sent to it.
BRAIN_ONLY_INPUT_TOKENS = 15000


def fits_brain_only(request_bytes: int) -> bool:
    """Roughly: a token is ~3.5 bytes of this JSON (Chinese text 3 bytes a character,
    English schema text ~4 bytes a token)."""
    return request_bytes / 3.5 <= BRAIN_ONLY_INPUT_TOKENS


def free_tier_chain(provider: str = "gemini") -> tuple[str, ...]:
    """FREE_TIER_CHAIN plus the newer free models found and proven on this key (the weekly
    check, `model_availability.refresh_free_chain`), minus the ones it cannot call."""
    fixed = FREE_TIER_CHAIN.get(provider, ())
    try:
        from app.agent import model_availability

        return model_availability.free_chain(provider, fixed)
    except Exception:  # noqa: BLE001 - not knowing keeps the measured chain
        return fixed


def tts_model(provider: str = "gemini") -> Optional[str]:
    """The text-to-speech model id for a provider (env-overridable)."""
    env = os.environ.get(f"XIAOYAN_TTS_MODEL_{(provider or '').upper()}", "").strip()
    return env or _TTS_MODELS.get((provider or "").lower())


def music_model(provider: str = "gemini") -> Optional[str]:
    """The music-generation model id for a provider (env-overridable)."""
    env = os.environ.get(f"XIAOYAN_MUSIC_MODEL_{(provider or '').upper()}", "").strip()
    return env or _MUSIC_MODELS.get((provider or "").lower())


def video_model(provider: str = "gemini") -> Optional[str]:
    """The video-generation model id (Veo) for a provider (env-overridable)."""
    env = os.environ.get(f"XIAOYAN_VIDEO_MODEL_{(provider or '').upper()}", "").strip()
    return env or _VIDEO_MODELS.get((provider or "").lower())


def live_model(provider: str = "gemini") -> Optional[str]:
    """The Live API (即時語音) model id for a provider (env-overridable)."""
    env = os.environ.get(f"XIAOYAN_LIVE_MODEL_{(provider or '').upper()}", "").strip()
    return env or _LIVE_MODELS.get((provider or "").lower())


def classify_task(understanding: dict) -> str:
    """Map a Task Understanding object to a task class for the agent loop.

    Heuristic, honest: high ambiguity / multi-step / research → reasoning;
    a clear single-step low-risk request → fast. Vision is requested explicitly
    by the caller (a tool needing screen understanding), not inferred here.
    """
    if not understanding:
        return REASONING
    risk = understanding.get("risk_level", "low")
    confidence = float(understanding.get("confidence", 0.0) or 0.0)
    intent = understanding.get("intent", "")
    if understanding.get("clarification_required") or risk == "high":
        return REASONING
    if intent in ("research", "organize", "compose_document", "decision_support",
                  "creative_generation", "financial_guidance"):
        return REASONING
    # Clear, confident, simple single-step intents → fast tier is enough.
    if intent in ("open_app", "open_url", "screenshot", "list_folder",
                  "clipboard", "play_media", "open_result") and confidence >= 0.6:
        return FAST
    if confidence >= 0.75 and risk == "low":
        return FAST
    # 「你好」 was answered by the reasoning model. Its intent is chat_or_unknown — the
    # documented fall-through meaning 「nothing was recognised」 — and confidence 0.45, so
    # it missed both fast branches and landed on the heavy default. That is the
    # conversion this project forbids: a fall-through says we do not know, never that
    # the turn IS hard.
    #
    # Detecting 「we do not know」 with it is allowed, and that is all this does: an
    # unresolved intent is combined with a POSITIVE test — did anything identify real
    # work? — before deciding. Nothing recognised plus no work named plus low risk is
    # conversation, and conversation does not need the reasoning tier.
    from app.agent import fallthrough, task_semantics

    if (risk == "low" and fallthrough.intent_unresolved(understanding)
            and not task_semantics.names_real_work(understanding)):
        return FAST
    return REASONING


def is_reasoning_model(provider: str, model: str) -> bool:
    """Is this the provider's reasoning-tier model - the slow, deliberate one?"""
    if not model:
        return False
    tiers = _MODELS.get(provider, {})
    known = {tiers.get(REASONING), tiers.get("quality")}
    try:
        known.add(select_model(provider, REASONING))
    except Exception:  # noqa: BLE001 - selection reads settings; the pinned ids still answer
        pass
    return model in {m for m in known if m}
