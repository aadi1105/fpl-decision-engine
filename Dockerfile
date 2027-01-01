# FPL 2026/27 Decision Engine — Multi-Stage Production Image (React + FastAPI + SQLite)

# Stage 1: Build and verify the React + TypeScript + Vite production bundle
FROM node:22-slim AS web-builder

WORKDIR /app/web

COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
RUN npm run typecheck && npm run test && npm run build

# Stage 2: Production Python + FastAPI + ML runtime serving React static assets and REST APIs
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATABASE_URL=sqlite:////app/data/fpl_engine.db \
    ENABLE_OFFLINE_PRICE_FALLBACK=false

WORKDIR /app

# LightGBM requires the OpenMP runtime library (libgomp1) on Debian slim images
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Install runtime and saved-model inference dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Create non-root runtime user and persistent SQLite / demo data directories
RUN groupadd --gid 10001 appgroup \
    && useradd --uid 10001 --gid appgroup --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/data /app/demo_data \
    && chown -R appuser:appgroup /app/data /app/demo_data

# Copy FastAPI backend (includes backend/ml/models/), root models/, synthetic demo fixtures, and built React dist/
COPY --chown=appuser:appgroup backend/ ./backend/
COPY --chown=appuser:appgroup models/ ./models/
COPY --chown=appuser:appgroup tests/fixtures/ ./tests/fixtures/
COPY --from=web-builder --chown=appuser:appgroup /app/web/dist/ ./web/dist/

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1

CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
