"""Conservative EN/ES text observation, not document authority or a parser gate."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal

SourceLanguage = Literal["en", "es", "und"]

# Common grammatical words, not currency codes, party names, or that project's terms.
_ENGLISH = frozenset(
    [
        "the",
        "of",
        "and",
        "shall",
        "within",
        "from",
        "with",
        "for",
        "this",
        "between",
        "before",
        "after",
        "by",
        "under",
    ]
)
_SPANISH = frozenset(
    [
        "el",
        "la",
        "los",
        "las",
        "de",
        "del",
        "y",
        "deberá",
        "dentro",
        "desde",
        "con",
        "para",
        "este",
        "entre",
        "antes",
        "después",
        "por",
        "según",
    ]
)
_WORDS = re.compile(r"[^\W\d_]+")


def observe_source_language(blocks: Iterable[str]) -> SourceLanguage:
    """Return und for sparse, mixed or unsupported text. Never alter the source."""
    en = es = 0
    english_seen: set[str] = set()
    spanish_seen: set[str] = set()
    for block in blocks:
        for match in _WORDS.finditer(block.casefold()):
            word = match.group()
            if word in _ENGLISH:
                en += 1
                english_seen.add(word)
            elif word in _SPANISH:
                es += 1
                spanish_seen.add(word)
    if len(english_seen) >= 4 and en >= 8 and en >= 4 * es:
        return "en"
    if len(spanish_seen) >= 4 and es >= 8 and es >= 4 * en:
        return "es"
    return "und"
