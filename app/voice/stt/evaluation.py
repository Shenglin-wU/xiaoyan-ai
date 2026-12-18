"""Text-only CER/WER helpers for real microphone STT evidence."""

from __future__ import annotations

import re
from typing import Sequence


def edit_distance(expected: Sequence[str], actual: Sequence[str]) -> int:
    previous = list(range(len(actual) + 1))
    for row, left in enumerate(expected, 1):
        current = [row]
        for col, right in enumerate(actual, 1):
            current.append(min(
                current[-1] + 1,
                previous[col] + 1,
                previous[col - 1] + (left != right),
            ))
        previous = current
    return previous[-1]


def _characters(value: str) -> list[str]:
    return list(re.sub(r"[^a-z0-9\u3400-\u9fff]+", "", (value or "").lower()))


def _words(value: str) -> list[str]:
    # Chinese characters are individual tokens; adjacent Latin text is a word.
    return re.findall(r"[\u3400-\u9fff]|[a-z0-9]+", (value or "").lower())


def error_rates(expected: str, actual: str) -> dict:
    chars_expected, chars_actual = _characters(expected), _characters(actual)
    words_expected, words_actual = _words(expected), _words(actual)
    return {
        "cer": round(edit_distance(chars_expected, chars_actual) /
                     max(1, len(chars_expected)), 4),
        "wer": round(edit_distance(words_expected, words_actual) /
                     max(1, len(words_expected)), 4),
    }
