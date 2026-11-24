"""Apply SQL migrations in filename order, once each.

    python -m app.db.migrate

A migration whose first line is `-- requires-extension: <name>` is skipped
(and reported) when the server does not offer that extension; it is applied on
a later run once the extension is available.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.db.client import Database, connect

MIGRATIONS = Path(__file__).parent / "migrations"
_REQUIRES = re.compile(r"^--\s*requires-extension:\s*(\w+)")


def migrate(db: Database) -> dict[str, list[str]]:
    db.run_script(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());")
    done = {r["name"] for r in db.query("SELECT name FROM schema_migrations")}
    available = {r["name"] for r in db.query("SELECT name FROM pg_available_extensions")}
    report: dict[str, list[str]] = {"applied": [], "skipped": [], "already": sorted(done)}
    for path in sorted(MIGRATIONS.glob("*.sql")):
        if path.name in done:
            continue
        sql = path.read_text(encoding="utf-8")
        m = _REQUIRES.match(sql)
        if m and m.group(1) not in available:
            report["skipped"].append(f"{path.name} (extension {m.group(1)} not available)")
            continue
        if not re.fullmatch(r"[\w.\-]+", path.name):
            raise ValueError(f"bad migration file name: {path.name}")
        db.run_script(sql + f"\nINSERT INTO schema_migrations (name) VALUES ('{path.name}');")
        report["applied"].append(path.name)
    return report


if __name__ == "__main__":
    database = connect()
    print(migrate(database))
    database.close()
