#!/usr/bin/env bash
# Rebuild the Colab runtime from scratch.  STATUS: NOT YET RUN ON COLAB.
#
#   bash colab_bootstrap.sh <repo-url> <git-ref>
#
# - checks out an exact commit, so every result maps to one code version
# - PostgreSQL 16 + pgvector live on the VM's local disk (/content/pgdata),
#   never on the Drive mount: Drive's FUSE layer is not safe for a live database
# - prints the commit SHA and package versions for the run record
set -euo pipefail

REPO_URL="${1:?repo url}"
GIT_REF="${2:?git ref (commit SHA, tag or branch)}"
WORKDIR="${WORKDIR:-/content/fin-research-assistant}"
PGDATA="${PGDATA:-/content/pgdata}"
PGPORT="${PGPORT:-5432}"

if [ ! -d "$WORKDIR/.git" ]; then git clone "$REPO_URL" "$WORKDIR"; fi
cd "$WORKDIR"
git fetch --all --tags --quiet
git checkout --quiet "$GIT_REF"
echo "CODE_SHA=$(git rev-parse HEAD)"

python -m pip install --quiet -e ".[dev]"

if ! command -v /usr/lib/postgresql/16/bin/postgres >/dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get -qq update
  apt-get -qq install -y postgresql-common >/dev/null
  /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y >/dev/null
  apt-get -qq install -y postgresql-16 postgresql-16-pgvector >/dev/null
  service postgresql stop || true          # we run our own cluster on local disk
fi

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  mkdir -p "$PGDATA" && chown postgres:postgres "$PGDATA"
  su postgres -c "/usr/lib/postgresql/16/bin/initdb -D $PGDATA -E UTF8 --locale=C.UTF-8 >/dev/null"
fi
su postgres -c "/usr/lib/postgresql/16/bin/pg_ctl -D $PGDATA -o '-p $PGPORT' -l $PGDATA/server.log -w start" || true
su postgres -c "psql -p $PGPORT -tc \"SELECT 1 FROM pg_database WHERE datname='fra'\" | grep -q 1 \
  || psql -p $PGPORT -c 'CREATE DATABASE fra'"
su postgres -c "psql -p $PGPORT -d fra -c 'CREATE EXTENSION IF NOT EXISTS vector'"
su postgres -c "psql -p $PGPORT -d fra -Atc \"SELECT 'PG=' || version(); SELECT 'PGVECTOR=' || extversion FROM pg_extension WHERE extname='vector'\""
python -c "import sys, pydantic, numpy; print('PYTHON=' + sys.version.split()[0], 'PYDANTIC=' + pydantic.__version__, 'NUMPY=' + numpy.__version__)"
python -m pytest -q
