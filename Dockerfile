# uv installs the exact versions and hashes recorded in uv.lock.
FROM ghcr.io/astral-sh/uv:0.11.32 AS uv

FROM python:3.12-slim

# Two glibc malloc arenas: the server answers pages on many threads, and one arena per thread
# kept the memory of a burst long after it ended (a burst of 320 chat pages peaked at 622 MB
# with the default and 407 MB with two arenas).
ENV MALLOC_ARENA_MAX=2
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 tesseract-ocr \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash appuser

COPY --from=uv /uv /usr/local/bin/uv

# Third-party packages first, from the lock file only (--locked stops the build if uv.lock is
# out of date with pyproject.toml), so this layer is reused until the lock changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --no-build

COPY src ./src
COPY migrations ./migrations
COPY conformance ./conformance
COPY rules-jawn ./rules-jawn

# The project installs in editable mode so the code runs from /app/src. The code finds the
# SQL files in /app/migrations from its own location; a copy in site-packages could not.
# Dependencies are already installed from wheels above; this builds only this repository's project.
RUN uv sync --locked --no-dev && chown -R appuser:appuser /app  # NOSONAR S8541: builds only this repository's own project

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python3", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/healthz', timeout=3)"]

CMD ["sh", "-c", "exec policy-system serve --host 0.0.0.0 --port ${PORT:-8080}"]
