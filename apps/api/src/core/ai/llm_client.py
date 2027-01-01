"""
C2Pro - LLM Client Wrapper

Wrapper robusto para Claude API (Anthropic) con:
- Retry con exponential backoff
- Logging estructurado completo
- Cost tracking automático
- Pre-execution token counting and cost estimation
- Rate limit handling
- Circuit breaker pattern (using centralized resilience infrastructure)
- Error recovery

Version: 1.2.0
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from threading import Event
from typing import Any, cast
from uuid import UUID, uuid4

import anthropic
import structlog
from anthropic import Anthropic, DefaultHttpxClient
from anthropic.types import Message

from src.config import settings
from src.core.ai.document_egress import (
    document_wire_guard,
    has_document_egress_scope,
    require_document_egress_context,
    require_live_customer_evidence,
)
from src.core.ai.document_egress_policy import EgressBlocked
from src.core.ai.langsmith_client import LangSmithClient
from src.core.ai.model_router import ModelRouter, ModelTier
from src.core.ai.prompt_cache import (
    get_flash_cache_service,
)
from src.core.ai.token_counter import get_token_counter
from src.core.ai.usage_logger import AIUsageLogger
from src.core.observability import (
    record_ai_cache_hit,
    record_ai_cache_miss,
    record_ai_cache_size,
)
from src.core.observability.langsmith_decorator import traced_llm_call
from src.core.resilience import CircuitBreaker, CircuitBreakerConfig, CircuitBreakerRegistry
from src.core.resilience.config import get_circuit_breaker_settings

logger = structlog.get_logger()

# Shielded generations must retain their revocation lock until the SDK thread stops.
_PENDING_DOCUMENT_DISPATCHES: set[asyncio.Task[Any]] = set()


def _finish_document_dispatch(task: asyncio.Task[Any]) -> None:
    _PENDING_DOCUMENT_DISPATCHES.discard(task)
    if not task.cancelled():
        task.exception()

# Application layers handle provider failures through these boundary aliases,
# keeping Anthropic SDK imports confined to this client implementation.
ProviderAPIError = anthropic.APIError
ProviderRateLimitError = anthropic.RateLimitError

# ===========================================
# CONSTANTS
# ===========================================

# Retry configuration
DEFAULT_MAX_RETRIES = 3
DEFAULT_INITIAL_RETRY_DELAY = 1.0  # seconds
DEFAULT_MAX_RETRY_DELAY = 32.0  # seconds
DEFAULT_BACKOFF_MULTIPLIER = 2.0

# Timeout configuration
DEFAULT_TIMEOUT_SECONDS = 120.0

# Circuit breaker configuration
CIRCUIT_BREAKER_FAILURE_THRESHOLD = 5
CIRCUIT_BREAKER_RECOVERY_TIMEOUT = 60.0  # seconds


# ===========================================
# ERROR TYPES
# ===========================================


class LLMPartialGenerationError(ValueError):
    """A billed full-source generation failed before complete structured output.

    Preserve measured token/cost facts; never retry the whole contract
    automatically after a continuation already consumed resources.
    """

    def __init__(
        self,
        reason: str,
        *,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        actual_provider: str | None = None,
    ) -> None:
        super().__init__(reason)
        self.model = model
        self.actual_provider = actual_provider
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cost_usd = cost_usd


class LLMErrorType(StrEnum):
    """Tipos de errores del LLM."""

    RATE_LIMIT = "rate_limit"  # 429: Too many requests
    AUTHENTICATION = "authentication"  # 401: Invalid API key
    INVALID_REQUEST = "invalid_request"  # 400: Bad request
    NOT_FOUND = "not_found"  # 404: Model not found
    SERVER_ERROR = "server_error"  # 500+: Anthropic server error
    TIMEOUT = "timeout"  # Request timeout
    CONNECTION = "connection"  # Network error
    UNKNOWN = "unknown"  # Unknown error


# ===========================================
# DATA STRUCTURES
# ===========================================


@dataclass
class LLMRequest:
    """
    Request para el LLM client.

    Encapsula todos los parámetros de una llamada a Claude API.
    """

    model: str
    messages: list[dict[str, Any]]
    system: str | None = None
    max_tokens: int = 4096
    temperature: float = 0.0
    top_p: float | None = None
    top_k: int | None = None
    stop_sequences: list[str] | None = None
    metadata: dict[str, Any] | None = None

    # Request tracking
    request_id: str | None = None
    tenant_id: UUID | None = None
    project_id: UUID | None = None
    task_type: str | None = None
    bypass_cache: bool = False
    tools: list[dict[str, Any]] | None = None
    tool_choice: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.request_id is None:
            self.request_id = str(uuid4())


@dataclass
class LLMResponse:
    """
    Response del LLM client.

    Incluye la respuesta completa más metadata de ejecución.
    """

    content: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float

    # Execution metadata
    request_id: str
    execution_time_ms: float
    retries: int
    cached: bool = False

    # Raw response (opcional)
    raw_response: Message | None = None
    continuations: int = 0


@dataclass
class RetryAttempt:
    """Metadata de un intento de retry."""

    attempt: int
    error_type: LLMErrorType
    error_message: str
    delay_seconds: float
    timestamp: float


# ===========================================
# LLM CLIENT WRAPPER
# ===========================================


class LLMClient:
    """
    Wrapper robusto para Claude API con retry, logging, y cost tracking.

    Características:
    - Retry automático con exponential backoff
    - Logging estructurado de cada request/retry
    - Cost tracking por llamada
    - Rate limit handling inteligente
    - Circuit breaker para proteger contra failures
    - Timeout configurable

    Uso:
        client = LLMClient(api_key=settings.anthropic_api_key)

        request = LLMRequest(
            model="claude-sonnet-4-20250514",
            messages=[{"role": "user", "content": "Hello"}],
            tenant_id=tenant_id,
        )

        response = await client.generate(request)
        print(f"Response: {response.content}")
        print(f"Cost: ${response.cost_usd:.6f}")
        print(f"Retries: {response.retries}")
    """

    def __init__(
        self,
        api_key: str | None = None,
        max_retries: int = DEFAULT_MAX_RETRIES,
        initial_retry_delay: float = DEFAULT_INITIAL_RETRY_DELAY,
        max_retry_delay: float = DEFAULT_MAX_RETRY_DELAY,
        backoff_multiplier: float = DEFAULT_BACKOFF_MULTIPLIER,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        enable_circuit_breaker: bool = True,
    ):
        """
        Inicializa el LLM Client.

        Args:
            api_key: API key de Anthropic (si None, usa settings)
            max_retries: Máximo número de reintentos
            initial_retry_delay: Delay inicial para retry (segundos)
            max_retry_delay: Delay máximo para retry (segundos)
            backoff_multiplier: Multiplicador para exponential backoff
            timeout_seconds: Timeout por request (segundos)
            enable_circuit_breaker: Habilitar circuit breaker
        """
        self.api_key = api_key or settings.anthropic_api_key
        if not self.api_key:
            raise ValueError("Anthropic API key not configured")

        self.max_retries = max_retries
        self.initial_retry_delay = initial_retry_delay
        self.max_retry_delay = max_retry_delay
        self.backoff_multiplier = backoff_multiplier
        self.timeout_seconds = timeout_seconds

        # C2Pro owns retry policy, observability, and circuit-breaker accounting.
        # Disable the Anthropic SDK retry loop to avoid nested retry authorities.
        self.client = Anthropic(
            api_key=self.api_key,
            timeout=timeout_seconds,
            max_retries=0,
            http_client=DefaultHttpxClient(follow_redirects=False, trust_env=False),
        )
        self.model_router = ModelRouter()

        # Observability clients
        self.langsmith_client = LangSmithClient()
        self.usage_logger = AIUsageLogger()
        self.flash_cache = get_flash_cache_service()

        # Circuit breaker (using centralized resilience infrastructure)
        self.circuit_breaker = self._init_circuit_breaker() if enable_circuit_breaker else None

        # Statistics
        self.total_requests = 0
        self.total_retries = 0
        self.total_cost_usd = 0.0

        logger.info(
            "llm_client_initialized",
            max_retries=max_retries,
            timeout_seconds=timeout_seconds,
            circuit_breaker_enabled=enable_circuit_breaker,
        )

    def _init_circuit_breaker(self) -> CircuitBreaker | None:
        """Initialize circuit breaker using centralized resilience infrastructure."""
        cb_settings = get_circuit_breaker_settings()
        if not cb_settings.enable_circuit_breakers:
            return None

        # Use the centralized registry with Anthropic-specific excluded exceptions
        return CircuitBreakerRegistry.register(
            CircuitBreakerConfig(
                service_name="anthropic_llm",
                failure_threshold=cb_settings.anthropic_failure_threshold,
                recovery_timeout=cb_settings.anthropic_recovery_timeout,
                # Don't trip circuit on client errors (auth, validation)
                excluded_exceptions=(
                    anthropic.AuthenticationError,
                    anthropic.BadRequestError,
                    anthropic.NotFoundError,
                ),
            )
        )

    # ===========================================
    # MAIN METHOD
    # ===========================================

    @traced_llm_call(task_type="llm_generation")
    async def generate(self, request: LLMRequest) -> LLMResponse:
        """
        Genera respuesta del LLM con retry automático.

        Args:
            request: LLMRequest con parámetros

        Returns:
            LLMResponse con resultado

        Raises:
            anthropic.APIError: Si todos los reintentos fallan
            RuntimeError: Si circuit breaker está abierto
        """
        require_document_egress_context()
        start_time = time.perf_counter()

        # Check circuit breaker
        if self.circuit_breaker and not self.circuit_breaker.can_execute_sync():
            raise RuntimeError(
                f"Circuit breaker is {self.circuit_breaker.state.value}, rejecting request"
            )

        # Track request
        self.total_requests += 1

        # TS-AI-FLASH-001: Check flash cache first
        tenant_id_str = str(request.tenant_id) if request.tenant_id else ""
        cache_enabled = not has_document_egress_scope() and not request.bypass_cache and request.tool_choice is None
        cached_entry = None
        if cache_enabled:
            cached_entry = await self.flash_cache.get(
                model_id=request.model,
                system_prompt=request.system,
                messages=request.messages,
                tools=request.tools,
                temperature=request.temperature,
            )

        if cached_entry:
            # Cache hit - return cached response
            self.flash_cache._hits += 1
            record_ai_cache_hit(tenant_id_str, request.model)
            record_ai_cache_size(self.flash_cache.size)

            logger.info(
                "llm_cache_hit",
                request_id=request.request_id,
                model=request.model,
                original_cost_usd=cached_entry.cost_usd,
            )

            return LLMResponse(
                content=cached_entry.content,
                model=cached_entry.model,
                input_tokens=cached_entry.input_tokens,
                output_tokens=cached_entry.output_tokens,
                cost_usd=0.0,  # No cost for cached response
                request_id=cached_entry.request_id,
                execution_time_ms=0.0,  # Instant return
                retries=0,
                cached=True,
            )

        # Explicit full-document runs bypass old caches, not a cache miss.
        if cache_enabled:
            record_ai_cache_miss(tenant_id_str, request.model)

        # Pre-execution token counting and cost estimation
        token_counter = get_token_counter()
        pre_estimate = token_counter.estimate_request(
            model=request.model,
            messages=request.messages,
            system=request.system,
            max_tokens=request.max_tokens,
        )

        logger.info(
            "llm_request_started",
            request_id=request.request_id,
            tenant_id=str(request.tenant_id) if request.tenant_id else None,
            model=request.model,
            task_type=request.task_type,
            max_retries=self.max_retries,
            # Pre-execution estimates
            estimated_input_tokens=pre_estimate.input_tokens,
            estimated_output_tokens=pre_estimate.estimated_output_tokens,
            estimated_cost_usd=pre_estimate.total_cost_usd,
            context_usage_percent=pre_estimate.context_usage_percent,
        )

        # Log warnings if context usage is high
        if pre_estimate.warnings:
            logger.warning(
                "llm_request_warnings",
                request_id=request.request_id,
                warnings=pre_estimate.warnings,
            )

        retry_attempts: list[RetryAttempt] = []
        last_error: Exception | None = None

        # Retry loop
        for attempt in range(self.max_retries + 1):
            try:
                # Execute API call
                # Build API call kwargs, excluding None values for top_p and top_k
                api_kwargs: dict[str, Any] = {
                    "model": request.model,
                    "max_tokens": request.max_tokens,
                    "temperature": request.temperature,
                    "stop_sequences": request.stop_sequences or [],
                    "system": request.system or "",
                    "messages": request.messages,
                }
                if request.top_p is not None:
                    api_kwargs["top_p"] = request.top_p
                if request.top_k is not None:
                    api_kwargs["top_k"] = request.top_k
                if request.tools is not None:
                    api_kwargs["tools"] = request.tools
                if request.tool_choice is not None:
                    api_kwargs["tool_choice"] = request.tool_choice

                (
                    raw_response,
                    content,
                    total_input_tokens,
                    total_output_tokens,
                    continuation_count,
                ) = await self._dispatch_provider_generation(api_kwargs, request)

                # Success!
                execution_time_ms = (time.perf_counter() - start_time) * 1000

                # N4 uses the observed provider model and its exact configured
                # tariff; never substitute the requested model or a tier price.
                observed_model = request.model
                if (request.metadata or {}).get("n4_incremental_window") is True:
                    observed_model, cost_usd = self._n4_observed_cost(
                        raw_response, total_input_tokens, total_output_tokens,
                    )
                else:
                    cost_usd = self._calculate_cost(
                        model=request.model,
                        input_tokens=total_input_tokens,
                        output_tokens=total_output_tokens,
                    )

                # Update statistics
                self.total_cost_usd += cost_usd
                if attempt > 0:
                    self.total_retries += attempt

                # Record success in circuit breaker
                if self.circuit_breaker:
                    self.circuit_breaker.record_success_sync()

                # Calculate estimation accuracy
                input_accuracy = (
                    (
                        1
                        - abs(total_input_tokens - pre_estimate.input_tokens)
                        / max(total_input_tokens, 1)
                    )
                    * 100
                    if pre_estimate.input_tokens > 0
                    else 0
                )

                logger.info(
                    "llm_request_success",
                    request_id=request.request_id or str(uuid4()),
                    tenant_id=str(request.tenant_id) if request.tenant_id else None,
                    model=observed_model,
                    requested_model=request.model,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    cost_usd=cost_usd,
                    execution_time_ms=round(execution_time_ms, 2),
                    retries=attempt,
                    continuations=continuation_count,
                    stop_reason=getattr(raw_response, "stop_reason", None),
                    circuit_breaker_state=self.circuit_breaker.state.value
                    if self.circuit_breaker
                    else None,
                    # Pre-execution estimation vs actual
                    estimated_input_tokens=pre_estimate.input_tokens,
                    estimated_cost_usd=pre_estimate.total_cost_usd,
                    input_estimation_accuracy_pct=round(input_accuracy, 1),
                )

                # TS-AI-FLASH-001: Cache the response for future use
                if cache_enabled:
                    await self.flash_cache.set(
                        model_id=request.model,
                        system_prompt=request.system,
                        messages=request.messages,
                        tools=request.tools,
                        temperature=request.temperature,
                        content=content,
                        input_tokens=total_input_tokens,
                        output_tokens=total_output_tokens,
                        cost_usd=cost_usd,
                        execution_time_ms=execution_time_ms,
                        request_id=request.request_id or str(uuid4()),
                    )
                if cache_enabled:
                    record_ai_cache_size(self.flash_cache.size)

                return LLMResponse(
                    content=content,
                    model=observed_model,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    cost_usd=cost_usd,
                    request_id=request.request_id or str(uuid4()),
                    execution_time_ms=round(execution_time_ms, 2),
                    retries=attempt,
                    raw_response=raw_response,
                    continuations=continuation_count,
                )

            except EgressBlocked:
                raise
            except Exception as e:
                last_error = e
                error_type = self._classify_error(e)

                if isinstance(e, LLMPartialGenerationError):
                    # A completed partial provider turn is billable even if
                    # the final JSON is unusable. Never report zero usage.
                    self.total_cost_usd += e.cost_usd
                    logger.error(
                        "llm_full_document_partial_billed",
                        request_id=request.request_id,
                        model=e.model,
                        input_tokens=e.input_tokens,
                        output_tokens=e.output_tokens,
                        cost_usd=e.cost_usd,
                    )

                logger.warning(
                    "llm_request_attempt_failed",
                    request_id=request.request_id or str(uuid4()),
                    tenant_id=str(request.tenant_id) if request.tenant_id else None,
                    attempt=attempt + 1,
                    max_retries=self.max_retries + 1,
                    error_type=error_type.value,
                    error=type(e).__name__ if has_document_egress_scope() else str(e),
                )

                # Retry attempts belong to one logical LLM request. Circuit-breaker
                # accounting happens once: on eventual success or final failure.
                # Check if we should retry
                if attempt >= self.max_retries:
                    break  # No more retries

                # A full-source provider call may already have billed work even
                # if its stream disconnects. Never replay it automatically.
                if (request.metadata or {}).get("full_source_analysis"):
                    break
                if isinstance(e, LLMPartialGenerationError):
                    break

                if not self._should_retry(error_type, e):
                    logger.error(
                        "llm_request_non_retryable_error",
                        request_id=request.request_id or str(uuid4()),
                        error_type=error_type.value,
                        error=type(e).__name__ if has_document_egress_scope() else str(e),
                    )
                    break  # Non-retryable error

                # Calculate retry delay (exponential backoff)
                delay = self._calculate_retry_delay(attempt, error_type, e)

                retry_attempts.append(
                    RetryAttempt(
                        attempt=attempt + 1,
                        error_type=error_type,
                        error_message=type(e).__name__ if has_document_egress_scope() else str(e),
                        delay_seconds=delay,
                        timestamp=time.time(),
                    )
                )

                logger.info(
                    "llm_request_retrying",
                    request_id=request.request_id or str(uuid4()),
                    attempt=attempt + 1,
                    delay_seconds=round(delay, 2),
                    error_type=error_type.value,
                )

                # Wait before retry (non-blocking)
                await asyncio.sleep(delay)

        # All retries exhausted or a non-retryable error stopped the loop.
        # Count this as one logical circuit-breaker failure, irrespective of
        # how many internal retry attempts were made.
        if self.circuit_breaker and last_error is not None:
            breaker_error = self._circuit_breaker_accounting_error(last_error)
            self.circuit_breaker.record_failure_sync(breaker_error)

        execution_time_ms = (time.perf_counter() - start_time) * 1000

        logger.error(
            "llm_request_failed",
            request_id=request.request_id,
            tenant_id=str(request.tenant_id) if request.tenant_id else None,
            model=request.model,
            total_attempts=len(retry_attempts) + 1,
            execution_time_ms=round(execution_time_ms, 2),
            final_error=type(last_error).__name__ if has_document_egress_scope() else str(last_error),
            circuit_breaker_state=self.circuit_breaker.state.value
            if self.circuit_breaker
            else None,
        )

        # Re-raise last error
        if last_error:
            raise last_error
        else:
            raise RuntimeError("LLM request failed with unknown error")

    # ===========================================
    # HELPER METHODS
    # ===========================================

    async def _dispatch_provider_generation(
        self, api_kwargs: dict[str, Any], request: LLMRequest,
    ) -> tuple[Message, str, int, int, int]:
        require_document_egress_context()
        endpoint = str(self.client.base_url).rstrip("/") + "/v1/messages"
        stop_after_current_call = Event()

        async def guarded_generation() -> tuple[Message, str, int, int, int]:
            async with document_wire_guard(
                endpoint=endpoint, model=request.model, credential=self.client.api_key or "",
            ) as deadline:
                return await asyncio.to_thread(
                    self._complete_provider_generation, api_kwargs, request,
                    stop_after_current_call=stop_after_current_call,
                    customer_evidence_deadline=deadline,
                )

        task = asyncio.create_task(guarded_generation())
        _PENDING_DOCUMENT_DISPATCHES.add(task)
        task.add_done_callback(_finish_document_dispatch)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # The synchronous HTTP call may still be sending. The independent
            # task owns the lock and no further continuation may start.
            stop_after_current_call.set()
            raise

    def _provider_message(self, api_kwargs: dict[str, Any]) -> Message:
        """Use SSE for high-capacity generations (SDK HTTP timeout requirement)."""
        if int(api_kwargs["max_tokens"]) > 20_000:
            with self.client.messages.stream(**api_kwargs) as stream:
                return cast(Message, stream.get_final_message())
        return cast(Message, self.client.messages.create(**api_kwargs))

    def _n4_observed_cost(
        self, response: Message, input_tokens: int, output_tokens: int,
    ) -> tuple[str, float]:
        observed = getattr(response, "model", None)
        if not isinstance(observed, str) or not 2 <= len(observed) <= 128 or not observed.strip():
            observed = "unverified"
        config = self.model_router.get_model_by_name(observed) if observed != "unverified" else None
        if config is None or any(
            not math.isfinite(rate) or rate <= 0
            for rate in (config.cost_per_1m_input, config.cost_per_1m_output)
        ):
            from src.core.ai.direct_provider_fallback import ProviderUsageUnknown

            raise ProviderUsageUnknown(
                "Anthropic observed model has no verified N4 tariff",
                model=observed, actual_provider="anthropic",
                input_tokens=input_tokens, output_tokens=output_tokens,
                provider_request_id=getattr(response, "id", None),
            )
        return observed, self.model_router.estimate_cost(config, input_tokens, output_tokens)

    def _partial_generation_error(
        self,
        request: LLMRequest,
        reason: str,
        input_tokens: int,
        output_tokens: int,
    ) -> LLMPartialGenerationError:
        return LLMPartialGenerationError(
            reason,
            model=request.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=self._calculate_cost(
                model=request.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ),
        )

    def _complete_provider_generation(
        self,
        api_kwargs: dict[str, Any],
        request: LLMRequest,
        *,
        stop_after_current_call: Event | None = None,
        customer_evidence_deadline: datetime | None = None,
    ) -> tuple[Message, str, int, int, int]:
        """Continue a full-document response without dropping prior output.

        Continuations are provider-bound, not an arbitrary contract-content cap.
        All fragments are parsed together only after an explicit end_turn.
        When the provider cannot finish, the caller fails closed and never caches
        or stores a partial extraction as a successful one.
        """
        metadata = request.metadata or {}
        full_source = bool(metadata.get("full_source_analysis"))
        # Optional FINANCIAL guard for caller-authorized provider segments.
        # Ordinary full-source review retains historical continuation behavior;
        # governed escrow calls must explicitly set max_provider_segments.
        max_segments = metadata.get("max_provider_segments")
        if max_segments is not None and (
            type(max_segments) is not int or not 1 <= max_segments <= 8
        ):
            raise ValueError("max_provider_segments must be an integer from 1 to 8")
        original_messages = list(api_kwargs["messages"])
        fragments: list[str] = []
        input_tokens = 0
        output_tokens = 0
        continuations = 0

        while True:
            try:
                if stop_after_current_call is not None and stop_after_current_call.is_set():
                    raise EgressBlocked()
                require_live_customer_evidence(customer_evidence_deadline)
                response = self._provider_message(api_kwargs)
            except Exception as exc:
                if input_tokens or output_tokens:
                    raise self._partial_generation_error(
                        request,
                        "LLM continuation failed after billable response",
                        input_tokens,
                        output_tokens,
                    ) from exc
                raise
            stop = getattr(response, "stop_reason", None)
            if stop == "max_tokens" and not full_source:
                usage = getattr(response, "usage", None)
                input_count = getattr(usage, "input_tokens", None)
                output_count = getattr(usage, "output_tokens", None)
                if (
                    type(input_count) is not int
                    or type(output_count) is not int
                    or input_count < 0
                    or output_count < 0
                ):
                    # A failed provider turn may be billable; never invent usage
                    # or cost when the provider did not supply a valid receipt.
                    raise ValueError(
                        "LLM output incomplete: stop_reason=max_tokens (usage unavailable)"
                    )
                if metadata.get("n4_incremental_window") is True:
                    observed_model, cost = self._n4_observed_cost(response, input_count, output_count)
                    raise LLMPartialGenerationError(
                        "LLM output incomplete: stop_reason=max_tokens",
                        model=observed_model, input_tokens=input_count,
                        output_tokens=output_count, cost_usd=cost, actual_provider="anthropic",
                    )
                raise self._partial_generation_error(
                    request,
                    "LLM output incomplete: stop_reason=max_tokens",
                    input_count,
                    output_count,
                )
            if full_source and stop not in {"max_tokens", "end_turn"}:
                if getattr(response, "usage", None):
                    input_tokens += response.usage.input_tokens
                    output_tokens += response.usage.output_tokens
                raise self._partial_generation_error(
                    request,
                    f"Full-document generation incomplete: stop_reason={stop}",
                    input_tokens,
                    output_tokens,
                )
            if stop in {"max_tokens", "end_turn"}:
                usage = response.usage
                input_tokens += usage.input_tokens
                output_tokens += usage.output_tokens
                part = self._extract_content(response)
            else:
                # Non-exhaustive legacy tool calling still receives its original
                # response; we never reinterpret tool-use or refusals as text.
                return (
                    response,
                    self._extract_content(response),
                    (response.usage.input_tokens),
                    response.usage.output_tokens,
                    0,
                )

            if stop == "end_turn":
                return (
                    response,
                    "".join(fragments) + part,
                    input_tokens,
                    output_tokens,
                    continuations,
                )

            if not part:
                raise self._partial_generation_error(
                    request,
                    "LLM output incomplete: empty continuation fragment",
                    input_tokens,
                    output_tokens,
                )
            fragments.append(part)
            continuations += 1
            if max_segments is not None and continuations >= max_segments:
                # This segment was billable; record its real token usage.
                # Never place another paid provider call outside the escrow
                # segment policy. No partial JSON may be presented as success.
                raise self._partial_generation_error(
                    request,
                    "Governed AI output incomplete: provider segment budget exhausted",
                    input_tokens,
                    output_tokens,
                )

            # True provider capacity, not a keyword/paragraph/content cap.
            # If the conversation cannot accommodate the completed generation,
            # report the incomplete result instead of silently accepting it.
            from src.core.ai.model_capabilities import full_document_capacity

            context_cap, _ = full_document_capacity(request.model)
            if response.usage.input_tokens + response.usage.output_tokens >= context_cap:
                raise self._partial_generation_error(
                    request,
                    "LLM output incomplete: provider context exhausted",
                    input_tokens,
                    output_tokens,
                )

            assembled = "".join(fragments)
            api_kwargs = {
                **api_kwargs,
                "messages": [
                    *original_messages,
                    {"role": "assistant", "content": assembled},
                    {
                        "role": "user",
                        "content": (
                            "Continue exactly from the final character of your previous "
                            "JSON response. Do not restart, repeat, omit, or add Markdown. "
                            "Finish the same JSON object containing every required item."
                        ),
                    },
                ],
            }
            logger.warning(
                "llm_full_document_continuation",
                request_id=request.request_id,
                model=request.model,
                continuation=continuations,
                generated_output_tokens=output_tokens,
                # Estimated billed usage; no source text is logged.
                estimated_cost_usd=self._calculate_cost(
                    model=request.model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                ),
            )

    def _extract_content(self, message: Message) -> str:
        """Extrae contenido de texto de la respuesta."""
        content: list[str] = []
        for block in message.content:
            if getattr(block, "type", None) == "tool_use":
                tool_input = getattr(block, "input", None)
                if not isinstance(tool_input, dict):
                    raise ValueError("LLM tool_use input must be a JSON object")
                content.append(json.dumps(tool_input))
            elif hasattr(block, "text"):
                content.append(block.text)
        return "".join(content)

    @staticmethod
    def _error_chain(error: Exception) -> list[Exception]:
        """Return an exception and its explicit causes without looping forever."""
        chain: list[Exception] = []
        current: BaseException | None = error
        seen: set[int] = set()

        while isinstance(current, Exception) and id(current) not in seen:
            seen.add(id(current))
            chain.append(current)
            current = current.__cause__

        return chain

    def _circuit_breaker_accounting_error(self, error: Exception) -> Exception:
        """Preserve breaker exclusions when middleware wraps provider client errors."""
        if self.circuit_breaker is None:
            return error

        excluded = self.circuit_breaker.config.excluded_exceptions
        if not excluded:
            return error

        for current in self._error_chain(error):
            if isinstance(current, excluded):
                return current

        return error

    def _classify_error(self, error: Exception) -> LLMErrorType:
        """Classify a provider error, including explicitly wrapped causes."""
        for current in self._error_chain(error):
            if isinstance(current, anthropic.RateLimitError):
                return LLMErrorType.RATE_LIMIT
            if isinstance(current, anthropic.AuthenticationError):
                return LLMErrorType.AUTHENTICATION
            if isinstance(current, anthropic.BadRequestError):
                return LLMErrorType.INVALID_REQUEST
            if isinstance(current, anthropic.NotFoundError):
                return LLMErrorType.NOT_FOUND
            if isinstance(current, anthropic.InternalServerError):
                return LLMErrorType.SERVER_ERROR
            if isinstance(current, anthropic.APITimeoutError):
                return LLMErrorType.TIMEOUT
            if isinstance(current, anthropic.APIConnectionError):
                return LLMErrorType.CONNECTION

        return LLMErrorType.UNKNOWN

    @staticmethod
    def _response_should_retry(response: Any) -> bool:
        """Apply the pinned Anthropic SDK retry policy to one HTTP response."""
        should_retry_header = response.headers.get("x-should-retry")
        if should_retry_header == "true":
            return True
        if should_retry_header == "false":
            return False

        return response.status_code in {408, 409, 429} or response.status_code >= 500

    def _provider_retry_context(
        self,
        error: Exception,
    ) -> tuple[bool | None, anthropic.APIStatusError | None]:
        """Return provider retry decision and the response-bearing status error."""
        for current in self._error_chain(error):
            if isinstance(current, anthropic.RetryableError):
                return True, None
            if isinstance(current, anthropic.APIStatusError):
                return self._response_should_retry(current.response), current
            if isinstance(current, anthropic.APIConnectionError):
                return True, None

        return None, None

    def _should_retry(
        self,
        error_type: LLMErrorType,
        error: Exception | None = None,
    ) -> bool:
        """Determine retryability with provider directives taking precedence."""
        if error is not None:
            provider_directive, _ = self._provider_retry_context(error)
            if provider_directive is not None:
                return provider_directive

        retryable_errors = {
            LLMErrorType.RATE_LIMIT,
            LLMErrorType.SERVER_ERROR,
            LLMErrorType.TIMEOUT,
            LLMErrorType.CONNECTION,
        }
        return error_type in retryable_errors

    @staticmethod
    def _reasonable_retry_delay(seconds: float | None) -> float | None:
        """Keep only finite provider delays in the SDK-supported 0-60 second window."""
        if seconds is None or not math.isfinite(seconds) or not 0 < seconds <= 60:
            return None
        return seconds

    @classmethod
    def _parse_retry_after_ms(cls, raw_value: str | None) -> float | None:
        """Parse Anthropic's retry-after-ms extension."""
        if raw_value is None:
            return None
        try:
            parsed_seconds = float(raw_value) / 1000.0
        except (TypeError, ValueError):
            return None
        return cls._reasonable_retry_delay(parsed_seconds)

    @classmethod
    def _parse_retry_after(cls, raw_value: str | None) -> float | None:
        """Parse Retry-After as seconds or an HTTP date."""
        if raw_value is None:
            return None

        try:
            parsed_seconds = float(raw_value)
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(str(raw_value))
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=UTC)
                parsed_seconds = (retry_at - datetime.now(UTC)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                return None

        return cls._reasonable_retry_delay(parsed_seconds)

    def _provider_retry_after_seconds(self, error: Exception) -> float | None:
        """Parse reasonable provider retry delay hints from the retrying status error."""
        should_retry, status_error = self._provider_retry_context(error)
        if should_retry is not True or status_error is None:
            return None

        headers = status_error.response.headers
        retry_after_ms = self._parse_retry_after_ms(headers.get("retry-after-ms"))
        if retry_after_ms is not None:
            return retry_after_ms

        return self._parse_retry_after(headers.get("retry-after"))

    def _calculate_retry_delay(
        self,
        attempt: int,
        error_type: LLMErrorType,
        error: Exception | None = None,
    ) -> float:
        """
        Calculate the next retry delay.

        Provider Retry-After hints take precedence; otherwise use C2Pro's
        bounded exponential backoff with jitter.
        """
        if error is not None:
            provider_delay = self._provider_retry_after_seconds(error)
            if provider_delay is not None:
                return min(provider_delay, self.max_retry_delay)

        base_delay = self.initial_retry_delay * (self.backoff_multiplier**attempt)

        if error_type == LLMErrorType.RATE_LIMIT:
            base_delay *= 2

        import random

        jitter = random.uniform(0.8, 1.2)
        return min(base_delay * jitter, self.max_retry_delay)

    def _calculate_cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """
        Calcula el costo de una llamada.
        """
        model_config = self.model_router.get_model_by_name(model)
        if model_config is None:
            lowered_model = model.lower()
            if "haiku" in lowered_model:
                model_config = self.model_router.get_model_by_tier(ModelTier.FLASH)
            elif "opus" in lowered_model:
                model_config = self.model_router.get_model_by_tier(ModelTier.POWERFUL)
            else:
                model_config = self.model_router.get_model_by_tier(ModelTier.STANDARD)
                logger.warning(
                    "llm_model_pricing_fallback", model=model, tier=ModelTier.STANDARD.value
                )

        return self.model_router.estimate_cost(model_config, input_tokens, output_tokens)

    # ===========================================
    # STATISTICS
    # ===========================================

    def get_statistics(self) -> dict[str, Any]:
        """Obtiene estadísticas del cliente."""
        avg_retries = self.total_retries / self.total_requests if self.total_requests > 0 else 0

        return {
            "total_requests": self.total_requests,
            "total_retries": self.total_retries,
            "total_cost_usd": round(self.total_cost_usd, 2),
            "avg_retries_per_request": round(avg_retries, 2),
            "circuit_breaker_state": self.circuit_breaker.state if self.circuit_breaker else None,
            "circuit_breaker_failures": self.circuit_breaker.failure_count
            if self.circuit_breaker
            else None,
        }


# ===========================================
# FACTORY FUNCTION
# ===========================================


def create_llm_client(
    api_key: str | None = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
    enable_circuit_breaker: bool = True,
) -> LLMClient:
    """
    Factory para crear LLMClient.

    Args:
        api_key: API key de Anthropic (si None, usa settings)
        max_retries: Máximo de reintentos
        enable_circuit_breaker: Habilitar circuit breaker

    Returns:
        LLMClient configurado
    """
    return LLMClient(
        api_key=api_key,
        max_retries=max_retries,
        enable_circuit_breaker=enable_circuit_breaker,
    )
