"""A connection pool behind the `Database` interface.

Without it every HTTP request opens its own connection and keeps it until the reply is sent, and
most of that time is spent waiting for the model.  Fifty users then need fifty connections, and a
small managed PostgreSQL allows about that many in total.

`PooledDatabase` borrows a connection for one statement and gives it back, so nothing is held
during a model call and a few connections serve many users.  This is safe here because every
statement of the service commits on its own: what must be atomic is written as one statement
(app/service/uploads.py, app/service/jobs.py) or runs inside `run_script` / `copy_rows`, which use
one connection from start to end.  Code that needs a session (advisory locks, temporary tables)
must use `connect()` instead.
"""

from __future__ import annotations

import threading
from typing import Any, Iterable, Mapping, Sequence

from app.db.client import PsycopgDatabase


class Pool:
    """Opens on first use, so that the process can start while the database is down."""

    def __init__(self, url: str, size: int, *, wait_seconds: float = 2.0):
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        # check: a connection the server has closed is replaced instead of handed out.
        # reconnect_timeout: after an outage, stop backing off quickly; the next request tries again.
        self._pool = ConnectionPool(url, min_size=1, max_size=size, open=False, timeout=wait_seconds, reconnect_timeout=2.0,
                                    kwargs={"autocommit": True, "row_factory": dict_row, "connect_timeout": 5},
                                    check=ConnectionPool.check_connection)
        self._lock, self._opened = threading.Lock(), False

    def database(self) -> "PooledDatabase":
        if not self._opened:
            with self._lock:
                if not self._opened:
                    self._pool.open()
                    self._opened = True
        return PooledDatabase(self._pool)

    def stats(self) -> dict[str, int]:
        return dict(self._pool.get_stats())

    def close(self) -> None:
        self._pool.close()


class PooledDatabase:
    backend = "psycopg"

    def __init__(self, pool: Any):
        self._pool = pool

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        with self._pool.connection() as conn:
            return PsycopgDatabase.wrap(conn).query(sql, params)

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> None:
        with self._pool.connection() as conn:
            PsycopgDatabase.wrap(conn).execute(sql, params)

    def run_script(self, sql: str) -> None:
        with self._pool.connection() as conn:
            PsycopgDatabase.wrap(conn).run_script(sql)

    def copy_rows(self, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
        with self._pool.connection() as conn:
            return PsycopgDatabase.wrap(conn).copy_rows(table, columns, rows)

    def close(self) -> None:
        """Nothing is held between statements."""
