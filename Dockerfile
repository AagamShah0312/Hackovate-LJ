# Production image for the Smart Bus Optimization API.
#
# Builds and runs the service that Render deploys (and what `docker compose up`
# starts as the `api` service). Serves the JSON API and, when web/ is present,
# the static dashboard at /.
#
#   docker build -t smart-bus-api .
#   docker run --rm -p 8000:8000 smart-bus-api

# syntax=docker/dockerfile:1

FROM python:3.12-slim AS base

# Byte-compiled .pyc files and buffered stdout both make container logs worse.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    DATA_DIR=/app/data

WORKDIR /app

# Install dependencies before copying source so this layer is cached across
# code-only changes.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY data/ ./data/
COPY web/ ./web/

# Run as an unprivileged user: the service is internet-facing.
RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# WEB_CONCURRENCY is set by Render based on the instance size.
CMD ["sh", "-c", "exec uvicorn src.api:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers \"${WEB_CONCURRENCY:-1}\""]
