"""Model-specific input token counting, independent from core.ai.token_counter."""
from __future__ import annotations

import json
import logging
from typing import Any

import tiktoken

_log = logging.getLogger(__name__)


def openai_encoding(model: str) -> tiktoken.Encoding:
    modern = model.startswith(("gpt-4o", "gpt-4.1", "gpt-5"))
    try:
        encoding = tiktoken.encoding_for_model(model)
    except KeyError:
        # The route/model must have been explicitly configured by Ops.
        _log.warning("review_tokenizer_fallback", extra={
            "model": model, "encoding": "o200k_base",
        })
        return tiktoken.get_encoding("o200k_base")
    if modern and encoding.name != "o200k_base":
        return tiktoken.get_encoding("o200k_base")
    return encoding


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
