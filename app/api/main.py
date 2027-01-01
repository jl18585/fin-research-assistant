"""The six endpoints of plan A6, four read-only ones for the web interface and the MCP server, and the
interface itself.

    POST /v1/documents     multipart: file + company, ticker, form_type, fiscal_year[, fiscal_period,
                           report_date, doc_key, source_url, aliases]; optional Idempotency-Key header -> 202 + job
    GET  /v1/jobs/{id}     ingest job status and error
    POST /v1/questions     {"question": ..., "orchestration": "fixed" | "agent"} -> answer, claims with
                           citations, calculations, status
    GET  /v1/answers/{id}  a stored answer
    GET  /v1/eval-runs     evaluation runs recorded in this database
    GET  /healthz          liveness, including the database
    GET  /v1/config        what this deployment allows (no key needed)
    GET  /v1/documents     the filings that can be asked about
    GET  /v1/passages/{id} the passage a citation points to
    POST /v1/search        {"query": ..., "limit": 1-20} -> passages; no model call
    GET  /                 the web interface, when it has been built (web/)

With FRA_PUBLIC_DEMO=1, asking, searching and reading filings work without a key, under the limits
of app/service/demo.py.  Uploads, jobs, stored answers and evaluation runs always need one.

Every response carries X-Request-ID (taken from the request when it sends one); the same id is
written to the log lines of the request, stored with the job or the answer it creates, and bound
again when a worker runs that job.  Errors have one shape:
{"error": {"code", "message"}, "request_id"}.

Handlers are plain functions (FastAPI runs them in its thread pool): the database driver and the
pipeline are blocking.  `connect` is injected so tests and the load test can swap it.
"""

from __future__ import annotations

import hmac
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Iterator

from fastapi import Depends, FastAPI, File, Form, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.db.client import Database, DatabaseError
from app.db.client import connect as default_connect
from app.service import demo, jobs, library, questions, uploads
from app.service.log import bind, current, log
from app.service.questions import ORCHESTRATIONS, QuestionRejected, Runtime
from app.service.runtime import Settings, make_runtimes
from app.service.uploads import MAX_UPLOAD_BYTES, UploadRejected


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)      # the service applies the real limit and the message
    orchestration: str = "fixed"


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=8, ge=1, le=20)


SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, headers=headers,
                        content={"error": {"code": code, "message": message}, "request_id": current("request_id")})


def create_app(settings: Settings | None = None, *, runtimes: dict[str, Runtime] | None = None,
               connect: Callable[[str], Database] = default_connect) -> FastAPI:
    settings = settings or Settings.from_env()
    runtimes = runtimes or make_runtimes(settings)
    pool = None
    if settings.db_pool > 0 and connect is default_connect:
        from app.db.pool import Pool
        pool = Pool(settings.database_url, settings.db_pool)
    limiter = demo.RateLimiter(settings.public_rate)
    if settings.public_demo:
        demo.require_price(getattr(runtimes["fixed"].llm, "model", ""))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if pool is not None:
            pool.close()

    app = FastAPI(title="Financial Research Assistant", version="0.5.0", lifespan=lifespan)
    app.state.settings, app.state.runtimes = settings, runtimes
    if not settings.api_keys:
        log("auth_disabled", note="FRA_API_KEYS is not set: every request is accepted")

    # ------------------------------------------------------------------ request id, access log
    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        rid = request.headers.get("x-request-id", "").strip()[:80] or uuid.uuid4().hex
        t0 = time.perf_counter()
        with bind(request_id=rid):
            try:
                response = await call_next(request)
            except Exception as exc:                  # never a bare 500 page; the detail goes to the log
                log("unhandled_error", error=f"{type(exc).__name__}: {exc}", path=request.url.path)
                response = _error(500, "internal_error", "the request could not be completed")
            response.headers["X-Request-ID"] = rid
            if not request.url.path.startswith(("/docs", "/redoc")):       # FastAPI's docs load scripts from a CDN
                response.headers.update(SECURITY_HEADERS)
            log("request", method=request.method, path=request.url.path, status=response.status_code,
                ms=int((time.perf_counter() - t0) * 1000), user=getattr(request.state, "user", None))
            return response

    # ------------------------------------------------------------------ errors, all in one shape
    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.headers)

    @app.exception_handler(UploadRejected)
    async def upload_rejected(_: Request, exc: UploadRejected) -> JSONResponse:
        return _error(exc.http_status, exc.code, exc.message)

    @app.exception_handler(QuestionRejected)
    async def question_rejected(_: Request, exc: QuestionRejected) -> JSONResponse:
        return _error(exc.http_status, exc.code, exc.message)

    @app.exception_handler(DatabaseError)
    async def database_error(_: Request, exc: DatabaseError) -> JSONResponse:
        log("database_error", error=str(exc)[:300])
        return _error(503, "database_unavailable", "the database cannot be reached; try again shortly")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()) if p not in ("body",))
        return _error(422, "invalid_request", f"{where}: {first.get('msg', 'invalid')}".strip(": "))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    # ------------------------------------------------------------------ dependencies
    def user(request: Request, authorization: str | None = Header(default=None),
             x_api_key: str | None = Header(default=None)) -> str:
        if not settings.api_keys:
            request.state.user = "anonymous"
            return "anonymous"
        sent = x_api_key or (authorization[7:] if authorization and authorization.lower().startswith("bearer ") else "")
        for key, name in settings.api_keys.items():
            if sent and hmac.compare_digest(sent.encode(), key.encode()):
                request.state.user = name
                return name
        raise ApiError(401, "unauthorized", "a valid API key is required (Authorization: Bearer ... or X-API-Key)")

    def visitor(request: Request, authorization: str | None = Header(default=None),
                x_api_key: str | None = Header(default=None)) -> str:
        """A key's user, or anyone when the demo is public.  A wrong key is refused, not downgraded."""
        if settings.public_demo and not authorization and not x_api_key:
            request.state.user = demo.PUBLIC
            return demo.PUBLIC
        return user(request, authorization, x_api_key)

    def limited(request: Request, who: str = Depends(visitor)) -> str:
        if who == demo.PUBLIC:
            address = demo.client_address(request.client.host if request.client else None,
                                          request.headers.get("x-forwarded-for"), settings.proxy_hops)
            wait = limiter.check(address)
            if wait:
                raise ApiError(429, "rate_limited", f"at most {settings.public_rate} requests a minute; "
                               f"try again in {int(wait) + 1} s", {"Retry-After": str(int(wait) + 1)})
        return who

    def open_db() -> Database:
        return pool.database() if pool is not None else connect(settings.database_url)

    def db() -> Iterator[Database]:
        try:
            conn = open_db()
        except Exception as exc:                      # the driver's own error types are not ours to import here
            raise DatabaseError(f"connect failed: {type(exc).__name__}: {exc}") from exc
        try:
            yield conn
        finally:
            conn.close()

    def guarded(fn: Callable[[], Any]) -> Any:
        """Driver errors raised mid-request become the same 503 as a failed connect."""
        try:
            return fn()
        except (ApiError, UploadRejected, QuestionRejected, DatabaseError):
            raise
        except Exception as exc:
            if type(exc).__module__.split(".")[0] in ("psycopg", "psycopg_pool"):
                raise DatabaseError(f"{type(exc).__name__}: {exc}") from exc
            raise

    # ------------------------------------------------------------------ endpoints
    @app.get("/healthz")
    def healthz() -> JSONResponse:
        try:
            conn = open_db()
            try:
                conn.query("SELECT 1 AS ok")
            finally:
                conn.close()
        except Exception as exc:
            log("healthz_failed", error=f"{type(exc).__name__}: {exc}"[:300])
            return JSONResponse(status_code=503, content={"status": "unavailable", "database": "unreachable"})
        return JSONResponse(content={"status": "ok", "database": "ok"})

    @app.post("/v1/documents", status_code=202)
    def post_document(
        file: UploadFile = File(...), company: str = Form(...), ticker: str = Form(...), form_type: str = Form(...),
        fiscal_year: str = Form(...), fiscal_period: str | None = Form(default=None),
        report_date: str | None = Form(default=None), doc_key: str | None = Form(default=None),
        source_url: str | None = Form(default=None), aliases: str | None = Form(default=None),
        idempotency_key: str | None = Header(default=None),
        who: str = Depends(user), conn: Database = Depends(db),
    ) -> JSONResponse:
        content = file.file.read(MAX_UPLOAD_BYTES + 1)          # never more than the limit plus one byte in memory
        meta = {"company": company, "ticker": ticker, "form_type": form_type, "fiscal_year": fiscal_year,
                "fiscal_period": fiscal_period, "report_date": report_date, "doc_key": doc_key, "source_url": source_url,
                "aliases": aliases}
        with bind(user=who):
            sub = guarded(lambda: uploads.submit(
                conn, content=content, filename=file.filename or "upload", meta=meta, upload_dir=settings.upload_dir,
                idempotency_key=idempotency_key, request_id=current("request_id"),
                max_attempts=settings.job_max_attempts, timeout_seconds=settings.job_timeout_seconds))
            log("document_submitted", job_id=sub.job.id, created=sub.created, sha256=sub.sha256, bytes=len(content))
        return JSONResponse(status_code=202, headers={"Location": f"/v1/jobs/{sub.job.id}"},
                            content={"job_id": sub.job.id, "status": sub.job.status, "created": sub.created,
                                     "sha256": sub.sha256})

    @app.get("/v1/jobs/{job_id}")
    def get_job(job_id: int, who: str = Depends(user), conn: Database = Depends(db)) -> dict[str, Any]:
        def load() -> Any:
            jobs.reap(conn)                                     # a job whose worker died is not shown as running for ever
            return jobs.get(conn, job_id)
        job = guarded(load)
        if job is None:
            raise ApiError(404, "job_not_found", f"there is no job {job_id}")
        return job.public()

    @app.post("/v1/questions")
    def post_question(body: QuestionIn, who: str = Depends(limited), conn: Database = Depends(db)) -> JSONResponse:
        if body.orchestration not in ORCHESTRATIONS:
            raise ApiError(422, "invalid_orchestration", f"orchestration must be one of {', '.join(ORCHESTRATIONS)}")
        budget = (lambda: demo.require_budget(conn, settings.public_budget_usd)) if who == demo.PUBLIC else None
        with bind(user=who):
            served = guarded(lambda: questions.ask(conn, runtimes[body.orchestration], body.question, asked_by=who,
                                                   before_model=budget))
        return JSONResponse(status_code=served.http_status, content=served.body,
                            headers={"X-Answer-ID": str(served.answer_id),
                                     "Server-Timing": ", ".join(f"{k};dur={v}" for k, v in served.timing.items())})

    @app.get("/v1/answers/{answer_id}")
    def get_answer(answer_id: int, who: str = Depends(user), conn: Database = Depends(db)) -> dict[str, Any]:
        found = guarded(lambda: questions.get_answer(conn, answer_id))
        if found is None:
            raise ApiError(404, "answer_not_found", f"there is no answer {answer_id}")
        return found

    @app.get("/v1/eval-runs")
    def get_eval_runs(limit: int = 50, who: str = Depends(user), conn: Database = Depends(db)) -> dict[str, Any]:
        return {"eval_runs": guarded(lambda: questions.list_eval_runs(conn, limit))}

    @app.get("/v1/config")
    def get_config() -> dict[str, Any]:
        fixed = runtimes["fixed"]
        return {"key_required": bool(settings.api_keys) and not settings.public_demo, "public_demo": settings.public_demo,
                "model": getattr(fixed.llm, "model", "unknown"), "retrieval": fixed.config.search.mode,
                "orchestrations": list(ORCHESTRATIONS), "max_question_chars": questions.MAX_QUESTION_CHARS,
                "requests_per_minute": settings.public_rate if settings.public_demo else None}

    @app.get("/v1/documents")
    def get_documents(who: str = Depends(visitor), conn: Database = Depends(db)) -> dict[str, Any]:
        return {"documents": guarded(lambda: library.list_documents(conn))}

    @app.get("/v1/passages/{chunk_id}")
    def get_passage(chunk_id: int, who: str = Depends(visitor), conn: Database = Depends(db)) -> dict[str, Any]:
        found = guarded(lambda: library.get_passage(conn, chunk_id))
        if found is None:
            raise ApiError(404, "passage_not_found", f"there is no passage {chunk_id}")
        return found

    @app.post("/v1/search")
    def post_search(body: SearchIn, who: str = Depends(limited), conn: Database = Depends(db)) -> dict[str, Any]:
        return guarded(lambda: library.search_passages(conn, runtimes["fixed"], body.query, body.limit))

    if settings.web_dir.is_dir():                   # last, so that it never hides an endpoint
        app.mount("/", StaticFiles(directory=settings.web_dir, html=True), name="web")

    return app
