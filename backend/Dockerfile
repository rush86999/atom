# Source: https://docs.docker.com/build/cache/backends/gha/
# Multi-stage build with layer caching optimization

FROM python:3.11-slim as builder

# Build arguments for optional dependencies
ARG ENABLE_DOCLING=false
ARG ENVIRONMENT=production

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/backend

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements FIRST (before source code)
# This layer is cached unless requirements.txt changes
COPY requirements.txt requirements-testing.txt requirements-docling.txt* ./

# CPU-only torch preinstall (Linux x86_64/aarch64); default/other arches use the regular install
ARG ATOM_TORCH_BUILD=default

# Use BuildKit cache mount for pip cache
# --mount=type=cache caches pip downloads across builds
RUN --mount=type=cache,target=/root/.cache/pip \
    set -eu; \
    pip install --no-cache-dir --upgrade pip; \
    case "$ATOM_TORCH_BUILD" in \
        default) ;; \
        cpu) \
            case "$(uname -s)/$(uname -m)" in \
                Linux/x86_64|Linux/aarch64) \
                    torch_req="$(awk '/^torch>=/ { n++; line=$0 } END { if (n != 1) exit 1; print line }' requirements.txt)" || { \
                        echo "ERROR: expected exactly one torch>= line in requirements.txt" >&2; exit 1; \
                    }; \
                    python -m pip install --no-cache-dir --only-binary=:all: --no-deps \
                        --index-url https://download.pytorch.org/whl/cpu "$torch_req" || { \
                        echo "ERROR: failed to download CPU torch" >&2; exit 1; \
                    } ;; \
                *) ;; \
            esac ;; \
        *) echo "ERROR: invalid ATOM_TORCH_BUILD='$ATOM_TORCH_BUILD' (expected default or cpu)" >&2; exit 1 ;; \
    esac; \
    pip install --no-cache-dir -r requirements.txt

# Optional: Test dependencies (separate layer)
RUN --mount=type=cache,target=/root/.cache/pip \
    if [ -f requirements-testing.txt ]; then \
        pip install --no-cache-dir -r requirements-testing.txt; \
    fi

# Optional: Docling dependencies (separate layer, only if enabled)
RUN if [ "$ENABLE_DOCLING" = "true" ] && [ -f requirements-docling.txt ]; then \
        pip install --no-cache-dir -r requirements-docling.txt; \
    fi

# Copy source code AFTER dependencies
# This layer is rebuilt on every code change (but dependencies remain cached)
COPY . .

# Create non-root user
RUN useradd -m -u 1000 atomuser && \
    chown -R atomuser:atomuser /app

# Production stage
FROM python:3.11-slim as production

# Create non-root user in production stage
RUN useradd -m -u 1000 atomuser

# Copy Python dependencies from builder stage
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy application code from builder stage
COPY --from=builder --chown=atomuser:atomuser /app /app

# Docker initializes named volumes from these runtime-owned directories.
RUN mkdir -p /app/backend/data /app/backend/scheduler-data && \
    chown atomuser:atomuser /app/backend/data /app/backend/scheduler-data

# Set working directory and user.
# WORKDIR is /app/backend so uvicorn finds main_api_app:app there.
# PYTHONPATH includes /app (for `backend.api.*` imports) and /app/backend
# (for bare imports like `advanced_workflow_orchestrator`).
WORKDIR /app/backend
ENV PYTHONPATH=/app:/app/backend
# Shared app data volume for the workflow catalog.
ENV ATOM_WORKFLOW_CATALOG_DIR=/app/backend/data
USER atomuser

# Health check — uses /health (dependency-aware: checks DB, Redis, vector store)
# instead of /alive (always returns 200, can't detect outages).
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request,sys; r=urllib.request.urlopen('http://localhost:8000/health'); sys.exit(0 if r.status==200 else 1)" || exit 1

# Expose port
EXPOSE 8000

# Run the full-featured app (all 80+ routers, middleware, background workers).
# main_api_app:app is the production launcher; minimal_app:app is a minimal dev fallback.
CMD ["uvicorn", "main_api_app:app", "--host", "0.0.0.0", "--port", "8000"]
