"""python -m app.api [--host 0.0.0.0] [--port 8000]: apply migrations, then serve."""

from __future__ import annotations

import argparse
import os
import time

import uvicorn

from app.api.main import create_app
from app.db.client import connect
from app.db.migrate import migrate
from app.service.log import log
from app.service.runtime import Settings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("FRA_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("FRA_PORT", "8000")))
    ap.add_argument("--workers", type=int, default=int(os.environ.get("FRA_WEB_WORKERS", "1")))
    args = ap.parse_args()
    settings = Settings.from_env()
    for attempt in range(30):                         # the database container may still be starting
        try:
            db = connect(settings.database_url)
            report = migrate(db)
            db.close()
            log("migrations", applied=report["applied"], skipped=report.get("skipped"))
            break
        except Exception as exc:
            log("waiting_for_database", attempt=attempt + 1, error=f"{type(exc).__name__}: {exc}"[:200])
            time.sleep(2)
    else:
        return 1
    if args.workers > 1:
        uvicorn.run("app.api.asgi:app", host=args.host, port=args.port, workers=args.workers, access_log=False)
    else:
        uvicorn.run(create_app(settings), host=args.host, port=args.port, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
