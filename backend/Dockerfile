# Build from the repository root: docker build -f backend/Dockerfile .
# Stage 1 builds the app. No VITE_API_URL, so the app calls the API on its own address.
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    RELATE_SNAPSHOT_FORMAT=json \
    DATA_DIR=/data/relate-data \
    KEYS_DIR=/data/keys
WORKDIR /app

# Copy only runtime inputs. Never copy local .env, keys, imports or stores.
COPY backend/pyproject.toml /app/backend/pyproject.toml
COPY backend/app /app/backend/app
RUN python -m pip install --no-cache-dir ./backend
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/.cache/fastembed')"
COPY tasks.py /app/tasks.py
COPY seed /app/seed
COPY queries /app/queries
# backend/app/spa.py serves this folder when it holds an index.html.
COPY --from=web /web/dist /app/frontend/dist

# The persistent mount must remain writable by uid 10001 after mounting.
RUN useradd --uid 10001 --create-home appuser && mkdir -p /data && chown -R appuser:appuser /data /app
USER 10001:10001
EXPOSE 8000
# Ready means every store answers. Docker marks the container unhealthy but does not restart it.
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/readyz' % os.environ.get('PORT', '8000'), timeout=4)"
CMD ["python", "tasks.py", "serve"]
