# Application image: ingest, retrieval, validation, evaluation, the HTTP API and the ingest worker.
# The embedding model (fastembed) is not installed here; `docker compose up` runs the
# smoke check with a deterministic test embedder.  Add ".[embed]" for real embeddings.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.11-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/fra
COPY pyproject.toml ./
RUN pip install --no-cache-dir "pydantic>=2.6" "numpy>=1.26" "psycopg[binary]>=3.1" "psycopg-pool>=3.2" "pdfplumber>=0.11" \
        "beautifulsoup4>=4.12" "lxml>=5" "fastapi>=0.110" "uvicorn>=0.29" "python-multipart>=0.0.9" "langgraph>=0.2"

# optional extras, e.g. --build-arg EXTRA_PIP="fastembed>=0.4" for vector retrieval
ARG EXTRA_PIP=""
RUN if [ -n "$EXTRA_PIP" ]; then pip install --no-cache-dir $EXTRA_PIP; fi

# with fastembed: put the model in the image, so that a container that starts from zero does not download it
ENV FASTEMBED_CACHE_PATH=/srv/fra/models
RUN if python -c "import fastembed" 2>/dev/null; then \
      python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='BAAI/bge-small-en-v1.5')"; fi

COPY app ./app
COPY eval ./eval
COPY scripts ./scripts
COPY corpus ./corpus
COPY loadtest ./loadtest
COPY --from=web /web/dist ./web/dist
ENV PYTHONPATH=/srv/fra PYTHONUNBUFFERED=1

CMD ["python", "scripts/smoke.py"]
