"""Natural STT candidate ranking without inventing transcript text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Mapping

from app.voice import voice_lexicon


@dataclass(frozen=True)
class RankedTranscript:
    raw_transcript: str
    normalized_transcript: str
    correction_reason: str
    confidence: float
    language: str
    source: str


_SOCIAL_CONTEXT = re.compile(r"(?:Threads|脆文|貼文|社群|發文|怎麼發|怎麼寫)", re.I)
_SOCIAL_ENTITY = re.compile(r"(?:Threads|脆文)", re.I)


def _allowed_language(value: str) -> bool:
    language = str(value or "").lower()
    return not language or language.startswith("zh") or language.startswith("en")


def rank_candidates(
    candidates: Iterable[Mapping[str, object]],
    *,
    context_entities: Iterable[str] = (),
) -> RankedTranscript | None:
    """Select only from provider candidates; never synthesize a command.

    Domain normalization remains conservative. Semantic context changes the
    ordering only when the provider already returned the corresponding entity.
    """
    candidates = list(candidates)
    entity_context = " ".join(str(item) for item in context_entities)
    prepared = []
    for index, candidate in enumerate(candidates):
        raw = str(candidate.get("text") or candidate.get("content") or "").strip()
        language = str(candidate.get("language") or "")
        if not raw or not _allowed_language(language):
            continue
        normalized = voice_lexicon.normalize_stt_entities(raw).strip()
        if not normalized:
            continue
        confidence = max(0.0, min(1.0, float(candidate.get("confidence") or 0.0)))
        score = confidence
        combined_context = normalized + " " + entity_context
        if _SOCIAL_CONTEXT.search(combined_context) and _SOCIAL_ENTITY.search(normalized):
            score += 0.16
        if "被吻" in normalized and any(
            _SOCIAL_ENTITY.search(
                voice_lexicon.normalize_stt_entities(
                    str(other.get("text") or other.get("content") or "")
                )
            )
            for other in candidates
        ):
            score -= 0.08
        prepared.append((score, confidence, -index, raw, normalized, language,
                         str(candidate.get("source") or "")))
    if not prepared:
        return None
    prepared.sort(reverse=True)
    _score, confidence, neg_index, raw, normalized, language, source = prepared[0]
    reason = "provider_top_candidate"
    if neg_index != 0:
        reason = "semantic_context_rerank"
    elif normalized != raw:
        reason = "conservative_normalization"
    return RankedTranscript(raw, normalized, reason, confidence, language, source)
