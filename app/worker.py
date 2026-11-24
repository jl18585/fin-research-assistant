"""python -m app.worker: run ingest jobs until told to stop (SIGTERM finishes the current job)."""

from __future__ import annotations

import os
import signal
import time

from app.db.client import connect
from app.service import jobs, tasks
from app.service.log import log
from app.service.runtime import Settings, make_embedder


def main() -> int:
    settings = Settings.from_env()
    stopping = {"now": False}

    def stop(signum, frame):  # type: ignore[no-untyped-def]
        stopping["now"] = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    embedder = make_embedder(settings.embedder)
    poll = float(os.environ.get("FRA_WORKER_POLL_SECONDS", "1"))
    name = tasks.worker_name()
    while not stopping["now"]:
        try:
            db = connect(settings.database_url)
        except Exception as exc:
            log("worker_waiting_for_database", error=f"{type(exc).__name__}: {exc}"[:200])
            time.sleep(2)
            continue
        try:
            # a job this worker was running when the connection dropped is nobody's now: put it back at once
            for put_back in jobs.release(db, name, "the worker lost its database connection during the job"):
                log("job_released", job_id=put_back["id"], status=put_back["status"])
            # work() returns when asked to stop; a lost connection raises out of a query and we reconnect
            tasks.work(db, embedder=embedder, worker=name, poll_seconds=poll, stop=lambda: stopping["now"],
                       reconnect_on_error=True)
        except tasks.ConnectionLost as exc:
            log("worker_reconnecting", error=str(exc)[:200])
            time.sleep(1)
        except Exception as exc:                      # release() itself failed: the connection is bad already
            log("worker_reconnecting", error=f"{type(exc).__name__}: {exc}"[:200])
            time.sleep(1)
        finally:
            try:
                db.close()
            except Exception:
                pass
    log("worker_stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
