# ===========================================
# C2PRO Backend - Multi-Stage Dockerfile
# ===========================================
#
# Build:
#   docker build -t c2pro-api .
#
# Run:
#   docker run -p 8000:8000 --env-file .env c2pro-api
#
# Multi-stage build reduces final image size by ~50%
# - Builder stage: installs dependencies with build tools
# - Runtime stage: minimal image with only runtime requirements

# ===========================================
# Stage 1: Builder
# ===========================================
# Railway passes this explicit build ARG; the default remains production.
ARG C2PRO_DOCKER_TARGET=production
FROM python:3.11-slim AS builder

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Create virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

 # Install Python dependencies
 COPY requirements.txt constraints.txt .
 RUN pip install --no-cache-dir --upgrade pip && \
     pip install --no-cache-dir --only-binary=:all: -r requirements.txt -c constraints.txt

# SEC-002: Spanish spaCy NER model for src.core.privacy.anonymizer's Presidio
# PERSON/LOCATION/PHONE_NUMBER recognizers (GATE 8, AnthropicWrapper). Pinned
# to wheel URL because `spacy download` generates a malformed URL with spacy 3.7.x.
# Travels with the `COPY --from=builder /opt/venv` below.
RUN pip install --no-cache-dir \
    https://github.com/explosion/spacy-models/releases/download/es_core_news_md-3.7.0/es_core_news_md-3.7.0-py3-none-any.whl

# Review tokenizer vocabulary baked at build time: tiktoken otherwise downloads
# o200k_base on first use (requests.get without timeout, blocking the event loop).
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache
RUN mkdir -p "$TIKTOKEN_CACHE_DIR" && \
    python -c "import tiktoken; tiktoken.get_encoding('o200k_base')" && \
    chmod -R a+rX "$TIKTOKEN_CACHE_DIR"

# ===========================================
# Stage 2: Runtime
# ===========================================
FROM python:3.11-slim AS runtime-base

# Metadata
LABEL maintainer="C2Pro Team <dev@c2pro.app>"
LABEL description="C2Pro Backend API"
LABEL version="1.0.0"

# Environment
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PATH="/opt/venv/bin:$PATH" \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache

# Install runtime dependencies only (no build tools)
# Includes Tesseract OCR for scanned PDF text extraction
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5 \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

# Create non-root user
RUN groupadd --gid 1000 appgroup && \
    useradd --uid 1000 --gid appgroup --shell /bin/bash --create-home appuser

# Working directory
WORKDIR /app

# Copy virtual environment from builder
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/tiktoken-cache /opt/tiktoken-cache

# Copy only production runtime surfaces. COPY defaults to root:root here,
# keeping runtime code/config immutable to the non-root app user.
# Requirements/constraints were consumed in the builder and the resulting
# virtualenv is copied above.
COPY src/ ./src/
COPY alembic/ ./alembic/
COPY alembic.ini ./alembic.ini
COPY scripts/ ./scripts/
COPY start.sh ./start.sh
RUN sed -i 's/\r$//' /app/start.sh /app/scripts/*.sh

# Create uploads directory with proper ownership for non-root user
RUN mkdir -p /app/uploads && chown appuser:appgroup /app/uploads

# Switch to non-root user
USER appuser

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD sh -c 'curl -f http://localhost:${PORT:-8000}/health || exit 1'

# Default image role is API-only. Railway worker and scheduler services reuse
# this image with explicit run_worker.sh / run_scheduler.sh start commands.
CMD ["bash", "scripts/run_api.sh"]


# Governed UAT may invoke owner/admin bootstrap tools explicitly. Existing
# pilot images are unchanged; future UAT deployments must select --target uat.
FROM runtime-base AS uat

# Default image is production. Admin-only bootstrap scripts and the UAT
# launcher must never be shipped to production containers. The CI production
# image smoke gate asserts their absence rather than relaxing the check.
FROM runtime-base AS production
USER root
RUN rm -f /app/scripts/admin_ops_bootstrap.py \
          /app/scripts/checkpoint_bootstrap.py \
          /app/scripts/run_uat_api.sh
USER appuser

# Select the existing UAT stage only for explicitly configured pilot builds.
FROM ${C2PRO_DOCKER_TARGET} AS selected-runtime
