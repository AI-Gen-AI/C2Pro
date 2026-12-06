"""Oracle-leakage detector shared by the CI test and the private evaluation check.

An oracle item of ``n`` or more words leaks when it shares a run of ``n`` consecutive
normalised words with the prompt material; a shorter item of 3+ words leaks when it
appears whole (``short_item_leaks``). Callers report only item indexes, never oracle text.
"""

from __future__ import annotations

import re
import unicodedata

DEFAULT_NGRAM = 6
MIN_SHORT_WORDS = 3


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
        if len(words) < n:
            continue  # short items: see short_item_leaks
        grams = _ngrams(words, n)
        if any(grams & _ngrams(pw, n) for pw in prompt_words):
            leaked.append(idx)
    return leaked


def _normalised(text: str) -> str:
    return " ".join(_words(text))


def short_item_leaks(
    oracle_texts: list[str], prompt_texts: list[str], allowed: set[str], n: int = DEFAULT_NGRAM
) -> list[int]:
    """Items of ``MIN_SHORT_WORDS``..``n-1`` words leak if they appear whole in the prompt
    material, unless they are an allowed taxonomy label (e.g. a playbook control name).

    One- and two-word values (SI/NO, a dimension, a control id, a page number, a column
    header) are enumerations shared by design and cannot carry an answer on their own.
    """
    haystack = [f" {_normalised(t)} " for t in prompt_texts]
    allowed_norm = {_normalised(a) for a in allowed}
    leaked: list[int] = []
    for idx, text in enumerate(oracle_texts):
        norm = _normalised(text)
        words = norm.split()
        if len(words) < MIN_SHORT_WORDS or len(words) >= n or norm in allowed_norm:
            continue
        if any(f" {norm} " in h for h in haystack):
            leaked.append(idx)
    return leaked
