"""Review tokenizer: explicit model mapping, process cache, off-loop, no network."""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import textwrap
import threading
from decimal import Decimal
from unittest.mock import patch

import httpx
import pytest
import tiktoken
from pydantic import BaseModel

from src.core.ai.review import providers, token_counter
from src.core.ai.review.contracts import ReviewRoute
from src.core.ai.review.providers import OpenAIReviewProvider


@pytest.fixture(autouse=True)
def _clear_caches():
    token_counter.openai_encoding.cache_clear()
    token_counter._encoding_by_name.cache_clear()
    yield
    token_counter.openai_encoding.cache_clear()
    token_counter._encoding_by_name.cache_clear()


def test_unknown_gpt6_model_maps_without_keyerror_or_warning(caplog):
    with patch.object(tiktoken, "encoding_for_model", side_effect=KeyError("x")) as efm:
        with caplog.at_level(logging.WARNING, logger=token_counter.__name__):
            enc = token_counter.openai_encoding("gpt-6.2-sol")
    assert enc.name == "o200k_base"
    efm.assert_not_called()  # mapped explicitly; the KeyError path is never taken
    assert not [r for r in caplog.records if r.getMessage() == "review_tokenizer_fallback"]


def test_unmapped_model_falls_back_and_warns_only_once(caplog):
    with caplog.at_level(logging.WARNING, logger=token_counter.__name__):
        for _ in range(3):
            assert token_counter.openai_encoding("acme-unknown-1").name == "o200k_base"
    warnings = [r for r in caplog.records if r.getMessage() == "review_tokenizer_fallback"]
    assert len(warnings) == 1


def test_encoding_object_is_cached_per_process():
    with patch.object(tiktoken, "get_encoding", wraps=tiktoken.get_encoding) as ge:
        a = token_counter.openai_encoding("gpt-6.2-sol")
        b = token_counter.openai_encoding("gpt-6.2-sol")
        c = token_counter.openai_encoding("gpt-6.9-other")
    assert a is b is c
    assert ge.call_count == 1


def test_count_openai_input_counts_actual_messages():
    request = {
        "input": [{"role": "system", "content": "hola"}, {"role": "user", "content": "mundo"}],
        "text": {"format": {"type": "json_schema", "name": "r", "strict": True, "schema": {}}},
    }
    assert token_counter.count_openai_input("gpt-6.2-sol", request) > 8


class _Out(BaseModel):
    answer: str


@pytest.mark.asyncio
async def test_count_tokens_runs_in_worker_thread_not_event_loop():
    route = ReviewRoute(
        provider="openai", model="gpt-6.2-sol", context_tokens=100_000, output_tokens=1000,
        input_usd_m=Decimal(1), output_usd_m=Decimal(1),
    )
    seen: dict[str, int] = {}

    def fake_count(model, request):
        seen["thread"] = threading.get_ident()
        return 123

    async with httpx.AsyncClient() as client:
        provider = OpenAIReviewProvider(client, route)
        with patch.object(providers, "count_openai_input", fake_count):
            n = await provider.count_tokens(
                system_prompt="s", user_prompt="u", output_schema=_Out,
                model="gpt-6.2-sol", max_output_tokens=32,
            )
    assert n == 123
    assert seen["thread"] != threading.get_ident()


@pytest.mark.asyncio
async def test_event_loop_stays_responsive_while_counting():
    route = ReviewRoute(
        provider="openai", model="gpt-6.2-sol", context_tokens=100_000, output_tokens=1000,
        input_usd_m=Decimal(1), output_usd_m=Decimal(1),
    )
    release = threading.Event()

    def blocking_count(model, request):
        release.wait(5)
        return 1

    async with httpx.AsyncClient() as client:
        provider = OpenAIReviewProvider(client, route)
        with patch.object(providers, "count_openai_input", blocking_count):
            task = asyncio.create_task(provider.count_tokens(
                system_prompt="s", user_prompt="u", output_schema=_Out,
                model="gpt-6.2-sol", max_output_tokens=32,
            ))
            await asyncio.sleep(0.05)  # loop is free to run other work
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(task), timeout=0.05)
            release.set()
            assert await task == 1


def test_populated_cache_dir_needs_no_network(tmp_path):
    """With TIKTOKEN_CACHE_DIR populated, a fresh process opens no socket."""
    env = {**os.environ, "TIKTOKEN_CACHE_DIR": str(tmp_path)}
    warm = subprocess.run(  # populate (may use network in CI; this is the "image build" step)
        [sys.executable, "-c", "import tiktoken;tiktoken.get_encoding('o200k_base')"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    if warm.returncode != 0 or not any(tmp_path.iterdir()):
        pytest.skip("cannot populate tiktoken cache offline in this environment")
    code = textwrap.dedent("""
        import socket
        def boom(*a, **k): raise AssertionError("network attempted")
        socket.socket.connect = boom
        socket.create_connection = boom
        socket.getaddrinfo = boom
        from src.core.ai.review.token_counter import openai_encoding
        assert openai_encoding("gpt-6.2-sol").name == "o200k_base"
        print("OK")
    """)
    run = subprocess.run(
        [sys.executable, "-c", code], env={**env, "PYTHONPATH": os.getcwd()},
        capture_output=True, text=True, timeout=120,
    )
    assert run.returncode == 0 and "OK" in run.stdout, run.stderr
