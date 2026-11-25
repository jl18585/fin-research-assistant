# Application image: ingest, retrieval, validation, evaluation, the HTTP API and the ingest worker.
# The embedding model (fastembed) is not installed here; `docker compose up` runs the
# smoke check with a deterministic test embedder.  Add ".[embed]" for real embeddings.
FROM python:3.11-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/fra
COPY pyproject.toml ./
RUN pip install --no-cache-dir "pydantic>=2.6" "numpy>=1.26" "psycopg[binary]>=3.1" "pdfplumber>=0.11" \
        "beautifulsoup4>=4.12" "lxml>=5" "fastapi>=0.110" "uvicorn>=0.29" "python-multipart>=0.0.9"

# optional extras, e.g. --build-arg EXTRA_PIP="fastembed>=0.4" for vector retrieval
ARG EXTRA_PIP=""
RUN if [ -n "$EXTRA_PIP" ]; then pip install --no-cache-dir $EXTRA_PIP; fi

COPY app ./app
COPY eval ./eval
COPY scripts ./scripts
COPY corpus ./corpus
COPY loadtest ./loadtest
ENV PYTHONPATH=/srv/fra PYTHONUNBUFFERED=1

CMD ["python", "scripts/smoke.py"]
