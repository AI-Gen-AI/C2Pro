"""
C2Pro - Application Configuration

Configuración centralizada usando Pydantic Settings.
Soporta múltiples ambientes (dev, staging, prod).
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal, Self
from urllib.parse import urlsplit, urlunsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """
    Configuración global de la aplicación.

    Las variables se cargan desde:
    1. Variables de entorno
    2. Archivo .env
    3. Valores por defecto
    """

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore"
    )

    def __init__(self, **values: Any) -> None:
        """Initialize settings through Pydantic's configured environment sources."""
        super().__init__(**values)

    # ===========================================
    # GENERAL
    # ===========================================

    app_name: str = "C2Pro API"
    app_version: str = "1.0.0"
    environment: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = Field(default=False, description="Modo debug")

    # API Settings
    api_v1_prefix: str = "/api/v1"

    # CORS
    cors_origins: list[str] = Field(
        default=["http://localhost:3000", "http://localhost:3001"],
        description="Orígenes permitidos para CORS",
    )
    cors_credentials: bool = True
    cors_methods: list[str] = ["*"]
    cors_headers: list[str] = ["*"]

    # ===========================================
    # DATABASE (Supabase PostgreSQL)
    # ===========================================

    database_url: str = Field(
        ...,
        validation_alias=AliasChoices("TEST_DATABASE_URL", "DATABASE_URL"),
        description="PostgreSQL connection URL (asyncpg)",
    )

    # Connection pool
    db_pool_size: int = Field(default=5, ge=1, le=20)
    db_max_overflow: int = Field(default=10, ge=0, le=50)
    db_pool_pre_ping: bool = True
    db_pool_timeout: int = Field(default=30, ge=5, le=60, description="Pool connection timeout")
    db_pool_recycle: int = Field(
        default=1800, ge=300, description="Recycle connections after N seconds"
    )
    db_echo: bool = Field(default=False, description="Log SQL queries")

    # LangGraph checkpoint runtime DSN (Option-C C2: checkpoint role boundary).
    #
    # TRANSITIONAL: when unset, the checkpointer falls back to `database_url`
    # (src/analysis/adapters/graph/workflow.py logs this fallback explicitly at
    # checkpointer build time — it is never silent). This setting exists so a
    # future dedicated `c2pro_checkpoint` credential (C3 cutover) can be wired
    # in per environment without another code change; until that credential
    # exists, the fallback is expected and safe (today's runtime role already
    # owns the checkpoint tables). Remove the fallback once every environment
    # sets CHECKPOINT_DATABASE_URL.
    checkpoint_database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("CHECKPOINT_DATABASE_URL"),
        description=(
            "Dedicated PostgreSQL DSN for LangGraph checkpoint runtime access "
            "(the restricted c2pro_checkpoint role). TRANSITIONAL fallback to "
            "database_url when unset -- see checkpoint_database_url_async."
        ),
    )

    # Cross-tenant admin operations DSN (C2.5: admin role boundary).
    #
    # NO FALLBACK: missing/invalid credential must fail closed.
    # Points to a LOGIN principal that is a MEMBER OF c2pro_admin_ops capability role.
    # The capability role is NOLOGIN, NOSUPERUSER, NOBYPASSRLS, NOCREATEROLE, non-owner.
    # Do not fallback to DATABASE_URL or owner credential.
    admin_ops_database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("ADMIN_OPS_DATABASE_URL"),
        description=(
            "Dedicated PostgreSQL DSN for cross-tenant admin operations "
            "(the c2pro_admin_ops capability role via LOGIN principal member). "
            "REQUIRED for admin DLQ endpoints — no fallback."
        ),
    )

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        """Valida que la URL de base de datos sea PostgreSQL."""
        if v.startswith(("sqlite://", "sqlite+aiosqlite://")):
            return v
        if not v.startswith(("postgresql://", "postgresql+asyncpg://")):
            raise ValueError("database_url must start with postgresql:// or postgresql+asyncpg://")
        return v

    # ===========================================
    # SECURITY
    # ===========================================

    # JWT (Supabase)
    supabase_url: str | None = Field(default=None, description="Supabase project URL")
    supabase_anon_key: str | None = Field(default=None, description="Supabase anon/public key")
    supabase_service_role_key: str | None = Field(
        default=None, description="Supabase service role key (admin)"
    )

    # JWT Settings
    jwt_secret_key: str = Field(..., description="Secret key for JWT signing")
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=60 * 24, ge=1)  # 24 horas
    jwt_refresh_token_expire_days: int = Field(default=30, ge=1)

    # Password hashing
    bcrypt_rounds: int = Field(default=12, ge=10, le=14)
    integration_api_keys: dict[str, str] = Field(
        default_factory=dict,
        validation_alias="INTEGRATION_API_KEYS",
        description="Mapping of integration API key to tenant_id",
    )
    auth_bootstrap_fallback_mode: Literal["deny", "non_production", "always"] = Field(
        default="non_production",
        validation_alias="AUTH_BOOTSTRAP_FALLBACK_MODE",
        description="Controls ORM fallback when auth_bootstrap SQL helpers fail",
    )
    auth_bootstrap_allow_fallback_emergency: bool = Field(
        default=False,
        validation_alias="AUTH_BOOTSTRAP_ALLOW_FALLBACK_EMERGENCY",
        description="EMERGENCY ONLY: Allow ORM fallback if SQL bootstrap fails. Set to true only during outages to restore access.",
    )
    auth_bootstrap_emit_metrics: bool = Field(
        default=True,
        validation_alias="AUTH_BOOTSTRAP_EMIT_METRICS",
        description="Emit structured telemetry for auth bootstrap resolution paths",
    )

    # C2.6 platform operator authorization boundary. These values are only
    # authorization configuration; they never enable the C2.5 database
    # credential or a persistent LOGIN principal.
    platform_operator_org_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("PLATFORM_OPERATOR_ORG_ID"),
        description="Exact Clerk organization ID permitted for platform operators",
    )
    platform_operator_user_ids: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias=AliasChoices("PLATFORM_OPERATOR_USER_IDS"),
        description="Optional exact CSV allowlist that can only narrow platform operators",
    )

    # ===========================================
    # CLERK (Authentication)
    # ===========================================

    clerk_secret_key: str | None = Field(
        default=None, description="Clerk secret key for JWT verification"
    )
    clerk_publishable_key: str | None = Field(
        default=None,
        validation_alias="NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY",
        description="Clerk publishable key",
    )
    clerk_jwks_url: str | None = Field(
        default=None, description="Clerk JWKS URL (auto-constructed if not provided)"
    )
    clerk_issuer: str | None = Field(default=None, description="Clerk JWT issuer for validation")
    secret_channel_token: SecretStr | None = Field(
        default=None,
        validation_alias="SECRET_CHANNEL_TOKEN",
        description="Shared token required to access secure frontend secret channel",
    )
    secret_channel_backend: Literal["env_json", "aws_secrets_manager", "vault_kv"] = Field(
        default="env_json",
        validation_alias="SECRET_CHANNEL_BACKEND",
        description="Backend used to resolve frontend-safe secret bundles",
    )
    secret_channel_bundle_ref: str | None = Field(
        default=None,
        validation_alias="SECRET_CHANNEL_BUNDLE_REF",
        description="Bundle reference (JSON payload, AWS secret id, or Vault mount:path)",
    )
    secret_channel_aws_region: str | None = Field(
        default=None,
        validation_alias="SECRET_CHANNEL_AWS_REGION",
        description="AWS region used by Secrets Manager backend",
    )
    secret_channel_vault_url: str | None = Field(
        default=None,
        validation_alias="SECRET_CHANNEL_VAULT_URL",
        description="Vault URL for KV secret channel backend",
    )
    secret_channel_vault_token: SecretStr | None = Field(
        default=None,
        validation_alias="SECRET_CHANNEL_VAULT_TOKEN",
        description="Vault token used to read KV secrets",
    )

    # ===========================================
    # CACHE (Redis/Upstash)
    # ===========================================

    redis_url: str | None = Field(
        default=None, description="Redis connection URL (redis:// or rediss://)"
    )

    # Celery may use a dedicated Redis (broker + result backend) separate from the
    # application Redis above. Prefer these explicit URLs; both fall back to
    # redis_url when unset so dev/test/CI keep working with a single Redis.
    celery_broker_url: str | None = Field(
        default=None,
        validation_alias="CELERY_BROKER_URL",
        description="Celery broker URL; falls back to redis_url when unset.",
    )
    celery_result_backend_url: str | None = Field(
        default=None,
        validation_alias="CELERY_RESULT_BACKEND_URL",
        description="Celery result backend URL; falls back to redis_url when unset.",
    )

    cache_ttl_default: int = Field(default=300, ge=0, description="TTL por defecto en segundos")
    cache_ttl_ai_response: int = Field(default=3600, ge=0, description="TTL para respuestas AI")

    # ===========================================
    # STORAGE (Cloudflare R2)
    # ===========================================

    storage_provider: Literal["r2", "s3", "local"] = "r2"

    # Cloudflare R2 / AWS S3
    r2_account_id: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: str | None = None
    r2_bucket_name: str = "c2pro-documents"
    r2_endpoint_url: str | None = None  # Auto-construido si no se provee

    # Local storage (desarrollo)
    local_storage_path: str = str(Path(__file__).resolve().parents[2] / "storage")

    @property
    def storage_endpoint(self) -> str:
        """Construye el endpoint de R2 automáticamente."""
        if self.r2_endpoint_url:
            return self.r2_endpoint_url
        if self.r2_account_id:
            return f"https://{self.r2_account_id}.r2.cloudflarestorage.com"
        return ""

    # ===========================================
    # AI (Claude API - Anthropic)
    # ===========================================

    anthropic_api_key: str | None = Field(default=None, description="Anthropic API key para Claude")
    openai_api_key: str | None = Field(
        default=None, description="OpenAI API key para embeddings/RAG"
    )

    # Model selection
    ai_model_default: str = "claude-sonnet-4-20250514"  # Sonnet 4 por defecto
    ai_model_fast: str = "claude-haiku-4-5"  # Haiku 4.5 for fast tasks (replaces haiku-4-20250514)
    ai_model_powerful: str = "claude-opus-4-20250514"  # Opus 4 for complex tasks (Phase 2+)

    # Budget control
    ai_budget_monthly_default: float = Field(default=50.0, ge=0)  # USD por tenant
    ai_budget_warning_threshold: float = 0.8  # Alertar al 80%

    # Timeouts
    ai_timeout_seconds: int = Field(default=120, ge=10, le=600)
    ai_max_retries: int = Field(default=3, ge=0, le=5)

    # Token limits — raised to 8192 to match the standard tier
    # in model_routing.yaml. The previous 4096 default silently clamped
    # complex_extraction (configured as 8192 in YAML) down to 4096,
    # causing risk_extraction to hit the limit mid-JSON on dense contracts.
    ai_max_tokens_output: int = Field(default=8192, ge=100, le=8192)

    # Cache
    ai_use_cache: bool = True
    ai_cache_ttl: int = Field(default=3600, ge=0)  # 1 hora
    ai_mock: bool = Field(default=False, validation_alias="C2PRO_AI_MOCK")
    # Deterministic embeddings for the P0b acceptance journey. The journey has to
    # persist REAL RAG chunks -- that is the seam that failed in production -- so
    # only the provider network call is replaced, never the chunking or the write.
    embeddings_mock: bool = Field(default=False, validation_alias="C2PRO_EMBEDDINGS_MOCK")
    rag_embeddings_local: bool = Field(default=False, validation_alias="C2PRO_RAG_EMBEDDINGS_LOCAL")
    # Operator override that routes past the HITL gate. A run that skips the
    # interrupt still leaves a PROPOSED (untrusted) candidate, but one with no
    # resumable interrupt -- no canonical approval can ever reach it. Forbidden
    # in production (Lane C / C3b-1).
    skip_hitl: bool = Field(default=False, validation_alias="C2PRO_SKIP_HITL")

    # ===========================================
    # DOCUMENT PROCESSING
    # ===========================================

    # File upload limits
    max_upload_size_mb: int = Field(default=50, ge=1, le=200)
    allowed_document_types: list[str] = [".pdf", ".docx", ".xlsx", ".xls", ".bc3"]

    # PDF processing
    pdf_max_pages: int = Field(default=500, ge=1)

    # Excel processing
    excel_max_rows: int = Field(default=10000, ge=100)

    # ===========================================
    # OBSERVABILITY
    # ===========================================

    # Sentry
    sentry_dsn: str | None = Field(default=None, description="Sentry DSN para error tracking")
    sentry_environment: str | None = None
    sentry_traces_sample_rate: float = Field(default=0.1, ge=0, le=1)

    # Operational alerts: shared secret the pilot watchdog presents to read
    # GET /health/telemetry. Unset means the endpoint answers 404 and no
    # traffic aggregate is exposed.
    ops_telemetry_token: str | None = Field(default=None, validation_alias="OPS_TELEMETRY_TOKEN")

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_json: bool = Field(default=True, description="Log en formato JSON")

    # ===========================================
    # EMAIL
    # ===========================================

    email_from: str = Field(default="C2Pro <noreply@c2pro.app>", validation_alias="EMAIL_FROM")

    # ===========================================
    # RATE LIMITING
    # ===========================================

    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = Field(default=60, ge=1)
    rate_limit_per_hour: int = Field(default=1000, ge=1)
    rate_limit_user_per_min: int = Field(
        default=20, ge=1, validation_alias="RATE_LIMIT_USER_PER_MIN"
    )
    rate_limit_tenant_per_min: int = Field(
        default=60, ge=1, validation_alias="RATE_LIMIT_TENANT_PER_MIN"
    )

    # ===========================================
    # CELERY
    # ===========================================

    celery_task_always_eager: bool = Field(
        default=False, validation_alias="CELERY_TASK_ALWAYS_EAGER"
    )

    # ===========================================
    # BUDGET ALERTS (FINOPS)
    # ===========================================

    budget_alert_admin_emails: list[str] = Field(
        default_factory=list, validation_alias="BUDGET_ALERT_ADMIN_EMAILS"
    )
    budget_alert_webhook_url: str | None = Field(
        default=None, validation_alias="BUDGET_ALERT_WEBHOOK_URL"
    )

    smtp_host: str | None = Field(default=None, validation_alias="SMTP_HOST")
    smtp_port: int = Field(default=587, validation_alias="SMTP_PORT")
    smtp_username: str | None = Field(default=None, validation_alias="SMTP_USERNAME")
    smtp_password: str | None = Field(default=None, validation_alias="SMTP_PASSWORD")
    smtp_use_tls: bool = Field(default=True, validation_alias="SMTP_USE_TLS")
    smtp_from: str | None = Field(default=None, validation_alias="SMTP_FROM")

    # ===========================================
    # FEATURES FLAGS (MVP - Fase 1)
    # ===========================================

    feature_coherence_analysis: bool = True
    feature_wbs_generation: bool = True
    feature_bom_generation: bool = True
    feature_stakeholder_extraction: bool = True  # NUEVO v2.3.0
    feature_raci_generation: bool = False  # Fase 2
    feature_rfq_generation: bool = False  # Fase 2
    feature_expediting_vision: bool = False  # Fase 3

    # C2Pro v3.0 Project Intelligence Overlay (ADR-013→021) — all default OFF;
    # enable per-phase via canary. Resolved by require_feature()/getattr(settings, …).
    feature_v3_spine: bool = Field(default=False, validation_alias="FEATURE_V3_SPINE")
    feature_v3_coherence_llm: bool = Field(
        default=False, validation_alias="FEATURE_V3_COHERENCE_LLM"
    )  # ADR-013/017
    feature_v3_project_state: bool = Field(
        default=False, validation_alias="FEATURE_V3_PROJECT_STATE"
    )  # ADR-014
    feature_v3_temporal: bool = Field(
        default=False, validation_alias="FEATURE_V3_TEMPORAL"
    )  # ADR-015
    feature_v3_change_impact: bool = Field(
        default=False, validation_alias="FEATURE_V3_CHANGE_IMPACT"
    )  # ADR-016
    feature_v3_change_semantic_llm: bool = Field(
        default=False,
        validation_alias="FEATURE_V3_CHANGE_SEMANTIC_LLM",
    )  # ADR-016 L2
    feature_v3_project_graph: bool = Field(
        default=False, validation_alias="FEATURE_V3_PROJECT_GRAPH"
    )  # ADR-017
    project_graph_debounce_ttl_seconds: int = Field(
        default=300,
        ge=1,
        validation_alias="PROJECT_GRAPH_DEBOUNCE_TTL_SECONDS",
    )
    project_graph_tenant_concurrency_limit: int = Field(
        default=2,
        ge=1,
        validation_alias="PROJECT_GRAPH_TENANT_CONCURRENCY_LIMIT",
    )
    project_graph_requeue_countdown_seconds: int = Field(
        default=60,
        ge=1,
        validation_alias="PROJECT_GRAPH_REQUEUE_COUNTDOWN_SECONDS",
    )
    feature_v3_health: bool = Field(default=False, validation_alias="FEATURE_V3_HEALTH")  # ADR-018
    feature_v3_action_review: bool = Field(
        default=False, validation_alias="FEATURE_V3_ACTION_REVIEW"
    )  # ADR-019/020
    feature_v3_briefing: bool = Field(
        default=False, validation_alias="FEATURE_V3_BRIEFING"
    )  # ADR-021

    # ECOA v2 (ADR-009) — Phase 1 (compatibility) + Phase 2 (shadow mode).
    # Per-tenant override is deferred — single global toggle for now.
    coherence_v2_enabled: bool = Field(default=False, validation_alias="COHERENCE_V2_ENABLED")
    coherence_v2_shadow_mode: bool = Field(
        default=True, validation_alias="COHERENCE_V2_SHADOW_MODE"
    )

    # ===========================================
    # COMPUTED PROPERTIES
    # ===========================================

    @property
    def is_production(self) -> bool:
        """Verifica si está en producción."""
        return self.environment == "production"

    @property
    def is_development(self) -> bool:
        """Verifica si está en desarrollo."""
        return self.environment == "development"

    @property
    def local_auth_enabled(self) -> bool:
        """Si el backend sirve su propia autenticación (registro y login propios, JWT local).

        Sólo en desarrollo y pruebas, y sólo si el entorno se declaró de forma explícita: sin
        declarar, cuenta como cerrado. En el resto de entornos la identidad la resuelve el
        proveedor externo y estos endpoints no se sirven.
        """
        if "environment" not in self.model_fields_set:
            return False
        return self.environment in {"development", "test"}

    @property
    def max_upload_size_bytes(self) -> int:
        """Tamaño máximo de upload en bytes."""
        return self.max_upload_size_mb * 1024 * 1024

    @staticmethod
    def _normalize_asyncpg_dsn(url: str) -> str:
        """Normaliza un DSN postgresql:// a postgresql+asyncpg:// para asyncpg."""
        if url.startswith("postgresql://") and not url.startswith("postgresql+asyncpg://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url

    @property
    def database_url_async(self) -> str:
        """URL de base de datos para asyncpg."""
        return self._normalize_asyncpg_dsn(self.database_url)

    @property
    def checkpoint_database_url_is_fallback(self) -> bool:
        """True when no dedicated CHECKPOINT_DATABASE_URL is configured (TRANSITIONAL)."""
        return not self.checkpoint_database_url

    @property
    def checkpoint_database_url_async(self) -> str:
        """LangGraph checkpoint runtime DSN, normalized like database_url_async.

        TRANSITIONAL: falls back to database_url_async when checkpoint_database_url
        is unset. Callers that care about the distinction should check
        checkpoint_database_url_is_fallback and log it (see
        src/analysis/adapters/graph/workflow.py::_build_checkpointer) --
        this property itself does not log, since it may be read more than
        once per process.
        """
        url = self.checkpoint_database_url or self.database_url
        return self._normalize_asyncpg_dsn(url)

    @property
    def admin_ops_database_url_async(self) -> str:
        """Cross-tenant admin operations DSN, normalized for asyncpg.

        NO FALLBACK: raises if ADMIN_OPS_DATABASE_URL is not configured.
        This enforces fail-closed for cross-tenant admin operations (C2.5).
        """
        url = self.admin_ops_database_url
        if not url:
            raise RuntimeError(
                "ADMIN_OPS_DATABASE_URL is not configured. "
                "Cross-tenant admin operations require a dedicated credential "
                "(the c2pro_admin_ops capability role via LOGIN principal member). "
                "No fallback to DATABASE_URL or owner credential is permitted."
            )
        return self._normalize_asyncpg_dsn(url)

    # ===========================================
    # VALIDATION
    # ===========================================

    # Complex settings contract (#667). From env/.env, list/dict fields are
    # JSON-decoded by pydantic-settings BEFORE these mode="before" validators
    # run: a raw CSV or empty value fails there with SettingsError and never
    # reaches C2Pro code. The string branches below serve direct constructor
    # input only. A value of the wrong shape fails closed instead of being
    # coerced to empty. PLATFORM_OPERATOR_USER_IDS is the deliberate CSV
    # exception (NoDecode) and is handled separately.

    @staticmethod
    def _string_list_input(v: Any, name: str) -> list[str]:
        """Return the raw items of a list setting (JSON array, or CSV constructor string)."""
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return []
            if not stripped.startswith(("[", "{")):
                return v.split(",")
            v = json.loads(stripped)
        if not isinstance(v, list):
            raise ValueError(f"{name} must be a JSON array of strings")
        return [str(item) for item in v]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        """Normalize CORS origins (env: JSON array only; constructor: list or CSV/JSON string)."""
        return cls._expand_cors_origin_variants(cls._string_list_input(v, "CORS_ORIGINS"))

    @staticmethod
    def _expand_cors_origin_variants(origins: list[str]) -> list[str]:
        expanded: list[str] = []

        for origin in origins:
            normalized_origin = origin.strip()
            if not normalized_origin:
                continue

            for candidate in (normalized_origin, Settings._paired_c2pro_origin(normalized_origin)):
                if candidate and candidate not in expanded:
                    expanded.append(candidate)

        return expanded

    C2PRO_ORIGIN: ClassVar[str] = "c2pro.io"
    C2PRO_WWW_ORIGIN: ClassVar[str] = "www.c2pro.io"

    @staticmethod
    def _paired_c2pro_origin(origin: str) -> str | None:
        parts = urlsplit(origin)
        hostname = parts.hostname
        if hostname not in {Settings.C2PRO_ORIGIN, Settings.C2PRO_WWW_ORIGIN}:
            return None

        paired_hostname = (
            Settings.C2PRO_WWW_ORIGIN
            if hostname == Settings.C2PRO_ORIGIN
            else Settings.C2PRO_ORIGIN
        )
        netloc = paired_hostname
        if parts.port:
            netloc = f"{paired_hostname}:{parts.port}"

        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))

    @field_validator("integration_api_keys", mode="before")
    @classmethod
    def parse_integration_api_keys(cls, v: Any) -> dict[str, str]:
        """Normalize API key -> tenant_id (env: JSON object only; constructor: dict or JSON string)."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return {}
        if isinstance(v, str):
            v = json.loads(v)
        if not isinstance(v, dict):
            raise ValueError(
                "INTEGRATION_API_KEYS must be a JSON object mapping API key to tenant_id"
            )
        return {str(key): str(value) for key, value in v.items()}

    @model_validator(mode="after")
    def validate_security_posture(self) -> Self:
        self._validate_production_mocks()
        self._validate_supabase_credentials()
        self._validate_cors_origins()
        self._validate_auth_bootstrap_fallback()
        return self

    def _validate_production_mocks(self) -> None:
        if self.environment == "production" and self.ai_mock:
            raise ValueError("C2PRO_AI_MOCK cannot be enabled in production")

        if self.environment == "production" and self.embeddings_mock:
            raise ValueError("C2PRO_EMBEDDINGS_MOCK cannot be enabled in production")

        if self.environment == "production" and self.skip_hitl:
            raise ValueError("C2PRO_SKIP_HITL cannot be enabled in production")

    def _validate_supabase_credentials(self) -> None:
        if self.environment == "test":
            if self.supabase_url is None:
                self.supabase_url = "https://test.supabase.local"
            if self.supabase_anon_key is None:
                self.supabase_anon_key = "test-anon-key"
            if self.supabase_service_role_key is None:
                self.supabase_service_role_key = "test-service-role-key"
        elif any(
            value is None
            for value in (
                self.supabase_url,
                self.supabase_anon_key,
                self.supabase_service_role_key,
            )
        ):
            raise ValueError(
                "supabase_url, supabase_anon_key, and supabase_service_role_key are required outside test"
            )

    def _validate_cors_origins(self) -> None:
        if self.environment not in {"production", "staging"}:
            return

        if any(origin == "*" for origin in self.cors_origins):
            raise ValueError("wildcard CORS is not allowed outside development/test")

        localhost_markers = ("localhost", "127.0.0.1")
        if any(
            any(marker in origin for marker in localhost_markers) for origin in self.cors_origins
        ):
            raise ValueError("localhost origins are not allowed outside development/test")

    def _validate_auth_bootstrap_fallback(self) -> None:
        if (
            self.environment in {"production", "staging"}
            and self.auth_bootstrap_fallback_mode == "non_production"
        ):
            self.auth_bootstrap_fallback_mode = "deny"

    @field_validator("ai_budget_monthly_default")
    @classmethod
    def validate_budget(cls, v: float) -> float:
        """Valida que el budget sea positivo."""
        if v < 0:
            raise ValueError("ai_budget_monthly_default must be >= 0")
        return v

    @field_validator("budget_alert_admin_emails", mode="before")
    @classmethod
    def parse_budget_alert_admin_emails(cls, v: Any) -> list[str]:
        """Normalize admin emails (env: JSON array only; constructor: list or CSV/JSON string)."""
        emails = cls._string_list_input(v, "BUDGET_ALERT_ADMIN_EMAILS")
        return [email.strip() for email in emails if email.strip()]

    @field_validator("platform_operator_user_ids", mode="before")
    @classmethod
    def parse_platform_operator_user_ids(cls, v: Any) -> list[str]:
        """Accept only the documented comma-separated immutable Clerk user IDs."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return []
        # Pydantic validates the default_factory output too. Accept that one
        # empty internal representation without accepting a JSON/list env form.
        if isinstance(v, list) and not v:
            return []
        if not isinstance(v, str):
            raise ValueError("PLATFORM_OPERATOR_USER_IDS must be a CSV of Clerk user IDs")

        user_ids: list[str] = []
        for raw_user_id in v.split(","):
            user_id = raw_user_id.strip()
            if not user_id:
                continue
            if not user_id.startswith("user_"):
                raise ValueError("PLATFORM_OPERATOR_USER_IDS must contain only Clerk user IDs")
            if user_id not in user_ids:
                user_ids.append(user_id)
        return user_ids


# ===========================================
# SINGLETON INSTANCE
# ===========================================


@lru_cache
def get_settings() -> Settings:
    """
    Obtiene la instancia singleton de settings.

    Uso:
        from src.config import settings

        print(settings.app_name)
        print(settings.database_url)
    """
    return Settings()


# Export singleton
settings = get_settings()


# ===========================================
# ENVIRONMENT-SPECIFIC CONFIGS
# ===========================================


class DevelopmentSettings(Settings):
    """Configuración para desarrollo."""

    environment: Literal["development"] = "development"
    debug: bool = True
    db_echo: bool = True
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "DEBUG"


class ProductionSettings(Settings):
    """Configuración para producción."""

    environment: Literal["production"] = "production"
    debug: bool = False
    db_echo: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "WARNING"

    # Security: CORS más restrictivo
    cors_credentials: bool = True

    # Performance: cache más agresivo
    cache_ttl_default: int = 600
    cache_ttl_ai_response: int = 7200


class StagingSettings(Settings):
    """Configuración para staging."""

    environment: Literal["staging"] = "staging"
    debug: bool = False
    db_echo: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
