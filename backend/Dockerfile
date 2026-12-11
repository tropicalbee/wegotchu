# Build from the repository root: docker build -f backend/Dockerfile .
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

# The persistent mount must remain writable by uid 10001 after mounting.
RUN useradd --uid 10001 --create-home appuser && mkdir -p /data && chown -R appuser:appuser /data /app
USER 10001:10001
EXPOSE 8000
CMD ["python", "tasks.py", "serve"]
