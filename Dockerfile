# Build stage
FROM python:3.13-slim-bullseye AS builder

# Install system build dependencies
RUN apt-get update && apt-get install -y \
    --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# Set working directory
WORKDIR /app

# Copy dependency files
COPY pyproject.toml uv.lock* ./

# Install dependencies in virtual environment
ENV UV_CACHE_DIR=/tmp/uv-cache
RUN uv sync --frozen --no-cache --no-dev

RUN uv pip install "uvicorn[standard]"

# 설치 확인
RUN uv pip list | grep uvicorn
RUN /app/.venv/bin/python -c "import uvicorn; print('uvicorn imported successfully')"

# Production stage
FROM python:3.13-slim-bullseye AS production

# Install runtime dependencies only
RUN apt-get update && apt-get install -y \
    --no-install-recommends \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid appuser --shell /bin/bash --create-home appuser

# Set working directory
WORKDIR /app

# Copy virtual environment from builder stage
COPY --from=builder /app/.venv /app/.venv

# 🔧 핵심: 권한 수정 (root로 실행)
RUN chown -R appuser:appuser /app/.venv && \
    chmod -R 755 /app/.venv && \
    chmod +x /app/.venv/bin/*

# Copy application code
COPY . .

# Create necessary directories and set permissions
RUN mkdir -p /app/logs /app/data && \
    chown -R appuser:appuser /app

# Switch to non-root user (권한 수정 후)
USER appuser

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=UTC \
    PATH="/app/.venv/bin:$PATH" \
    WORKERS=1 \
    LOG_LEVEL=info

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:80/health_check || exit 1

# Expose port
EXPOSE 80

# 이제 appuser가 실행 가능
CMD ["python", "-m", "uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "80", \
     "--workers", "1", \
     "--access-log", \
     "--log-level", "info"]
