"""Oracle-leakage detector shared by the CI test and the private evaluation check.

An oracle item leaks when it shares a run of ``n`` consecutive normalised words with
the prompt material (or, if shorter than ``n`` words, appears whole). Callers report
only item indexes, never oracle text.
"""

from __future__ import annotations

import re
import unicodedata

DEFAULT_NGRAM = 6


def _words(text: str) -> list[str]:
    return re.findall(r"[\w%€$.,]+", unicodedata.normalize("NFKC", text).lower())


def _ngrams(words: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def leaked_items(
    oracle_texts: list[str], prompt_texts: list[str], n: int = DEFAULT_NGRAM
) -> list[int]:
    prompt_words = [_words(t) for t in prompt_texts]
    leaked: list[int] = []
    for idx, text in enumerate(oracle_texts):
        words = _words(text)
        if not words:
            continue
        size = min(n, len(words))
        grams = _ngrams(words, size)
        if any(grams & _ngrams(pw, size) for pw in prompt_words):
            leaked.append(idx)
    return leaked
