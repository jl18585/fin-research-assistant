#!/usr/bin/env bash
# Local development database: start the PostgreSQL 16 cluster that ships with
# the machine and create role + database `fra` (password `fra`, local use only).
#   bash scripts/dev_db.sh          create if missing
#   bash scripts/dev_db.sh reset    drop and recreate the database
set -euo pipefail
pg_lsclusters -h | grep -q online || pg_ctlcluster 16 main start
for _ in $(seq 1 20); do su postgres -c "psql -Atc 'select 1'" >/dev/null 2>&1 && break; sleep 0.5; done
su postgres -c "psql -Atc \"SELECT 1 FROM pg_roles WHERE rolname='fra'\"" | grep -q 1 \
  || su postgres -c "psql -qc \"CREATE ROLE fra LOGIN PASSWORD 'fra'\""
if [ "${1:-}" = "reset" ]; then su postgres -c "psql -qc 'DROP DATABASE IF EXISTS fra'"; fi
su postgres -c "psql -Atc \"SELECT 1 FROM pg_database WHERE datname='fra'\"" | grep -q 1 \
  || su postgres -c "psql -qc 'CREATE DATABASE fra OWNER fra'"
echo "database ready: postgresql://fra:fra@127.0.0.1:5432/fra"
