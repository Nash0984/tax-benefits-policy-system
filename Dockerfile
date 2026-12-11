# Container for the policy-system web app (Railway or any Docker host).
# Python 3.11 matches requires-python (>=3.11) and the project's declared runtime.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Tesseract OCR is the only system package the app calls (document_intelligence.py).
# PDF text and page rendering use the pypdf and pypdfium2 wheels, which bundle
# their own native code, so no poppler package is needed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install . \
    && useradd --system --no-create-home --uid 10001 appuser

# Run as an unprivileged user. The app only writes to memory and the database.
USER appuser

# Railway sets PORT. Fall back to 8000 for a plain `docker run`.
# One replica only: document review state lives in process memory.
EXPOSE 8000
CMD ["sh", "-c", "exec policy-system serve --seed-sql-dev --host 0.0.0.0 --port ${PORT:-8000}"]
