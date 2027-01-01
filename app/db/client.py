"""Thin PostgreSQL access layer with two interchangeable backends.

* `PsycopgDatabase` - psycopg 3; what the service and CI use.
* `PsqlDatabase`    - drives the `psql` command-line client.  For machines
  where no Python driver can be installed.  Values are never spliced into SQL
  text: they are handed to psql as variables and interpolated with psql's own
  literal quoting (`:'name'`).

SQL is written once, with psycopg named placeholders (`%(name)s`) and an
explicit cast on every placeholder (`%(year)s::int`), because the psql backend
sends every value as a text literal.  Do not put a literal `%` in SQL.
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Iterable, Mapping, Protocol, Sequence

DEFAULT_URL = "postgresql://fra:fra@127.0.0.1:5432/fra"
_PLACEHOLDER = re.compile(r"%\((\w+)\)s")


class DatabaseError(RuntimeError):
    pass


class Database(Protocol):
    backend: str

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]: ...
    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> None: ...
    def run_script(self, sql: str) -> None: ...
    def copy_rows(self, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> int: ...
    def close(self) -> None: ...


def _split_ctes(sql: str) -> tuple[str, str]:
    """Split "WITH a AS (...), b AS (...) SELECT ..." into its CTE list and its main statement.

    The psql backend wraps a query in a CTE of its own to get the rows back as JSON, and PostgreSQL
    only allows a data-modifying CTE at the top level, so the query's own CTEs have to be lifted
    next to the wrapper instead of being nested inside it.  A statement without a leading WITH is
    returned whole."""
    if not re.match(r"\s*WITH\s", sql, re.IGNORECASE):
        return "", sql
    start = re.match(r"\s*WITH\s+", sql, re.IGNORECASE).end()        # type: ignore[union-attr]
    depth, quote, i = 0, None, start
    while i < len(sql):
        ch = sql[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                rest = sql[i + 1:]
                if not re.match(r"\s*,", rest):                      # the CTE list ends here
                    return sql[start:i + 1].strip(), rest.strip()
        i += 1
    raise DatabaseError("could not find the main statement after the WITH clause")


def _array_literal(items: Sequence[Any]) -> str:
    out = []
    for x in items:
        if x is None:
            out.append("NULL")
        else:
            out.append('"' + str(x).replace("\\", "\\\\").replace('"', '\\"') + '"')
    return "{" + ",".join(out) + "}"


def _to_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return _array_literal(value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


class PsqlDatabase:
    backend = "psql"

    def __init__(self, url: str):
        if shutil.which("psql") is None:
            raise DatabaseError("psql not found")
        self.url = url

    def _run(self, script: str, variables: Mapping[str, str] | None = None) -> str:
        cmd = ["psql", self.url, "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1"]
        for k, v in (variables or {}).items():
            cmd += ["-v", f"{k}={v}"]
        cmd += ["-f", "-"]
        proc = subprocess.run(cmd, input=script, capture_output=True, text=True)
        if proc.returncode != 0:
            raise DatabaseError(proc.stderr.strip() or f"psql exited with {proc.returncode}")
        return proc.stdout

    @staticmethod
    def _bind(sql: str, params: Mapping[str, Any] | None) -> tuple[str, dict[str, str]]:
        params = params or {}
        variables: dict[str, str] = {}

        def repl(m: re.Match[str]) -> str:
            name = m.group(1)
            if name not in params:
                raise DatabaseError(f"missing parameter {name!r}")
            value = params[name]
            if value is None:
                return "NULL"
            variables[f"p_{name}"] = _to_text(value)
            return f":'p_{name}'"

        return _PLACEHOLDER.sub(repl, sql), variables

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        bound, variables = self._bind(sql.strip().rstrip(";"), params)
        ctes, main = _split_ctes(bound)
        script = (f"WITH {ctes + ', ' if ctes else ''}_q AS (\n{main}\n) "
                  "SELECT coalesce(json_agg(row_to_json(_q)), '[]'::json) FROM _q;\n")
        out = self._run(script, variables)
        return json.loads(out) if out.strip() else []

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> None:
        bound, variables = self._bind(sql.strip().rstrip(";"), params)
        self._run(bound + ";\n", variables)

    def run_script(self, sql: str) -> None:
        self._run("BEGIN;\n" + sql + "\nCOMMIT;\n")

    def copy_rows(self, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
        if not re.fullmatch(r"\w+", table) or not all(re.fullmatch(r"\w+", c) for c in columns):
            raise DatabaseError("bad identifier")
        n = 0
        with tempfile.NamedTemporaryFile("w", suffix=".csv", newline="", delete=False, encoding="utf-8") as f:
            w = csv.writer(f, quoting=csv.QUOTE_ALL)
            for row in rows:
                # QUOTE_ALL makes every field a quoted string; NULL travels as an
                # explicit marker so that "" stays an empty string.
                w.writerow(["\\N" if v is None else _to_text(v) for v in row])
                n += 1
            path = f.name
        try:
            self._run(f"\\copy {table} ({', '.join(columns)}) FROM '{path}' "
                      "WITH (FORMAT csv, NULL '\\N', FORCE_NULL (" + ", ".join(columns) + "))\n")
        finally:
            os.unlink(path)
        return n

    def close(self) -> None:
        pass


class PsycopgDatabase:
    backend = "psycopg"

    def __init__(self, url: str):
        import psycopg
        from psycopg.rows import dict_row

        self._conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)

    @classmethod
    def wrap(cls, conn: Any) -> "PsycopgDatabase":
        """Use an open connection (autocommit, dict rows) that somebody else owns and closes."""
        db = cls.__new__(cls)
        db._conn = conn
        return db

    def query(self, sql: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        with self._conn.cursor() as cur:
            cur.execute(sql, self._adapt(params))
            return [dict(r) for r in cur.fetchall()]

    def execute(self, sql: str, params: Mapping[str, Any] | None = None) -> None:
        with self._conn.cursor() as cur:
            cur.execute(sql, self._adapt(params))

    def run_script(self, sql: str) -> None:
        with self._conn.transaction():
            with self._conn.cursor() as cur:
                cur.execute(sql)                # no params -> simple protocol, many statements

    def copy_rows(self, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
        if not re.fullmatch(r"\w+", table) or not all(re.fullmatch(r"\w+", c) for c in columns):
            raise DatabaseError("bad identifier")
        n = 0
        with self._conn.cursor() as cur:
            with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as cp:
                for row in rows:
                    cp.write_row([_to_text(v) if isinstance(v, (dict, list, tuple)) else v for v in row])
                    n += 1
        return n

    @staticmethod
    def _adapt(params: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if params is None:
            return None
        # same wire form as the psql backend: the SQL casts every placeholder
        return {k: (_to_text(v) if isinstance(v, (dict, list, tuple, bool)) else v) for k, v in params.items()}

    def close(self) -> None:
        self._conn.close()


def connect(url: str | None = None, backend: str | None = None) -> Database:
    """backend: "psycopg", "psql" or None (psycopg if importable, else psql).
    Also settable through FRA_DB_BACKEND."""
    url = url or os.environ.get("FRA_DATABASE_URL", DEFAULT_URL)
    backend = backend or os.environ.get("FRA_DB_BACKEND")
    if backend is None:
        try:
            import psycopg  # noqa: F401
            backend = "psycopg"
        except ImportError:
            backend = "psql"
    if backend == "psycopg":
        return PsycopgDatabase(url)
    if backend == "psql":
        return PsqlDatabase(url)
    raise DatabaseError(f"unknown backend {backend!r}")
