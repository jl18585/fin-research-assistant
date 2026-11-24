# Application image: ingest, retrieval, validation and evaluation code.
# The embedding model (fastembed) is not installed here; `docker compose up` runs the
# smoke check with a deterministic test embedder.  Add ".[embed]" for real embeddings.
FROM python:3.11-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/fra
COPY pyproject.toml ./
RUN pip install --no-cache-dir "pydantic>=2.6" "numpy>=1.26" "psycopg[binary]>=3.1" "pdfplumber>=0.11" \
        "beautifulsoup4>=4.12" "lxml>=5"

COPY app ./app
COPY eval ./eval
COPY scripts ./scripts
COPY corpus ./corpus
ENV PYTHONPATH=/srv/fra PYTHONUNBUFFERED=1

CMD ["python", "scripts/smoke.py"]
