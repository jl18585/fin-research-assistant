"""A PostgreSQL schema of its own for a test module (used as fixtures by the service tests)."""

from __future__ import annotations

import os
import uuid
from urllib.parse import quote

import pytest

from app.db.client import connect
from app.db.migrate import migrate

URL = os.environ.get("FRA_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="FRA_TEST_DATABASE_URL not set")


def scoped_url(schema: str) -> str:
    assert URL
    sep = "&" if "?" in URL else "?"
    return URL + sep + "options=" + quote(f"-csearch_path={schema},public")


@pytest.fixture(scope="module")
def schema():
    name = "t_" + uuid.uuid4().hex[:12]
    admin = connect(URL)
    admin.run_script(f"CREATE SCHEMA {name};")
    try:
        yield name
    finally:
        admin.run_script(f"DROP SCHEMA {name} CASCADE;")
        admin.close()


@pytest.fixture(scope="module")
def db(schema):
    scoped = connect(scoped_url(schema))
    migrate(scoped)
    try:
        yield scoped
    finally:
        scoped.close()
