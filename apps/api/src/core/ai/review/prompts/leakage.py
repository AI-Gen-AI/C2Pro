"""Oracle-leakage detector shared by the CI test and the private evaluation check.

An oracle item of ``n`` or more words leaks when it shares a run of ``n`` consecutive
normalised words with the prompt material; a shorter item of 3+ words leaks when it
appears whole (``short_item_leaks``). Callers report only item indexes, never oracle text.
"""

from __future__ import annotations

import re
import unicodedata

DEFAULT_NGRAM = 6
_BARE_NUMBER = re.compile(r"^[\d.,]+$")
_FIGURE = re.compile(r"[\d%€$]")
# Enumeration values shared by any review schema and oracle; never answers on their own.
ENUMERATION_VALUES = frozenset(
    {
        "si",
        "no",
        "sí",
        "yes",
        "n/a",
        "na",
        "critica",
        "crítica",
        "critico",
        "crítico",
        "alta",
        "media",
        "baja",
        "ninguna",
        "critical",
        "high",
        "medium",
        "low",
        "legal",
        "time",
        "budget",
        "technical",
        "scope",
        "quality",
        "riesgo",
        "incoherencia",
        "ausencia",
        "risk",
        "inconsistency",
        "absence",
        "conforme",
        "con_riesgo",
        "ausente",
        "presente",
    }
)


def _words(text: str) -> list[str]:
    tokens = re.findall(r"[\w%€$.,]+", unicodedata.normalize("NFKC", text).lower())
    return [t for t in (tok.strip(".,") for tok in tokens) if t]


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
    oracle_texts: list[str],
    prompt_texts: list[str],
    allowed: set[str],
    n: int = DEFAULT_NGRAM,
) -> list[int]:
    """Items shorter than ``n`` words leak if they appear whole in the prompt material.

    Exempt: allowed taxonomy labels (playbook control ids and names), shared enumeration
    values (SI/NO, severities, dimensions, statuses) and bare numbers (page or clause
    numbers) and lone words without a digit or currency/percent sign, which would match
    any prose. Checked: every 2-5 word phrase (names, clause titles) and any short figure
    with a unit ("10 %", "$5,000").
    """
    haystack = [f" {_normalised(t)} " for t in prompt_texts]
    exempt = {_normalised(a) for a in allowed} | set(ENUMERATION_VALUES)
    leaked: list[int] = []
    for idx, text in enumerate(oracle_texts):
        norm = _normalised(text)
        words = norm.split()
        if not words or len(words) >= n or norm in exempt or _BARE_NUMBER.match(norm):
            continue
        if len(words) == 1 and not _FIGURE.search(norm):
            continue  # a lone common word matches any prose; lone figures are still checked
        if any(f" {norm} " in h for h in haystack):
            leaked.append(idx)
    return leaked
