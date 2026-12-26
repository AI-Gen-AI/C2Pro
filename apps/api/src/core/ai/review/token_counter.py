"""Model-specific input token counting, independent from core.ai.token_counter."""
from __future__ import annotations

import functools
import json
import logging
from typing import Any

import tiktoken

_log = logging.getLogger(__name__)

# Config-driven model-prefix -> encoding map for review models that tiktoken
# does not know yet. Longest/first prefix wins. Ops-configured routes only.
REVIEW_TOKENIZER_ENCODINGS: tuple[tuple[str, str], ...] = (
    ("gpt-6", "o200k_base"),
    ("gpt-5", "o200k_base"),
    ("gpt-4.1", "o200k_base"),
    ("gpt-4o", "o200k_base"),
    ("o1", "o200k_base"),
    ("o3", "o200k_base"),
    ("o4", "o200k_base"),
)
DEFAULT_REVIEW_ENCODING = "o200k_base"


@functools.cache
def _encoding_by_name(name: str) -> tiktoken.Encoding:
    """Load once per process; tiktoken reads TIKTOKEN_CACHE_DIR (baked in image)."""
    return tiktoken.get_encoding(name)


@functools.cache
def openai_encoding(model: str) -> tiktoken.Encoding:
    """Resolve and cache the encoding for a model: no KeyError, no per-run warning."""
    for prefix, name in REVIEW_TOKENIZER_ENCODINGS:
        if model.startswith(prefix):
            return _encoding_by_name(name)
    try:
        return tiktoken.encoding_for_model(model)
    except KeyError:
        # Unmapped model: warn once per process (result is cached), then fall back.
        _log.warning("review_tokenizer_fallback", extra={
            "model": model, "encoding": DEFAULT_REVIEW_ENCODING,
        })
        return _encoding_by_name(DEFAULT_REVIEW_ENCODING)


def count_openai_input(model: str, request: dict[str, Any]) -> int:
    """Tokenize the actual messages and structured format, not a char heuristic.

    Responses API framing is provider-owned. This local estimate requires
    calibration against a billed Gate 0 receipt.
    """
    encoder = openai_encoding(model)

    def encode(value: str) -> int:
        return len(encoder.encode(value, disallowed_special=()))

    messages = request["input"]
    schema = request["text"]["format"]
    return (
        sum(encode(item["role"]) + encode(item["content"]) + 4 for item in messages)
        + encode(json.dumps(schema, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
        + 4
    )
