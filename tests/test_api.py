"""The HTTP layer, with FastAPI's test client against a real PostgreSQL.  Runs where fastapi,
httpx and python-multipart are installed (CI); skipped elsewhere."""

from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient  # noqa: E402

from app.api.main import create_app  # noqa: E402
from app.db.client import DatabaseError, connect  # noqa: E402
from app.llm.stub import ExtractiveStub  # noqa: E402
from app.service import tasks, uploads  # noqa: E402
from app.service.runtime import Settings, make_runtimes  # noqa: E402
from tests.pg import db, needs_db, schema, scoped_url  # noqa: E402,F401  (fixtures)

pytestmark = needs_db
KEY = {"Authorization": "Bearer test-key-123"}
FORM = {"company": "Acme Corp", "ticker": "ACME", "form_type": "10-K", "fiscal_year": "2022", "report_date": "2022-12-31"}
Q = "How many states does Acme sell rocket skates in, according to its 2022 10-K?"


def _filing(marker: str = "forty") -> bytes:
    return (f"<html><body><p>Item 1. Business</p><p>Acme sells anvils and rocket skates to coyotes in {marker} states "
            "through a network of desert outlets.</p></body></html>").encode()


@pytest.fixture(scope="module")
def settings(schema, tmp_path_factory):
    return Settings(database_url=scoped_url(schema), upload_dir=tmp_path_factory.mktemp("uploads"),
                    api_keys={"test-key-123": "tester"})


@pytest.fixture(scope="module")
def client(db, settings):
    app = create_app(settings, runtimes=make_runtimes(settings, llm=ExtractiveStub()))
    with TestClient(app) as c:
        yield c


def _upload(client, content, name="acme.html", form=FORM, headers=None):
    return client.post("/v1/documents", data=form, files={"file": (name, content, "text/html")},
                       headers={**KEY, **(headers or {})})


def test_healthz_needs_no_key_and_reports_the_database(client, settings):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok", "database": "ok"} and r.headers["x-request-id"]

    def refuse(url):
        raise OSError("connection refused")
    down = TestClient(create_app(settings, runtimes=make_runtimes(settings, llm=ExtractiveStub()), connect=refuse))
    assert down.get("/healthz").status_code == 503
    r = down.get("/v1/jobs/1", headers=KEY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
    r = down.post("/v1/questions", json={"question": Q}, headers=KEY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable" and "answer" not in r.json()


def test_api_key_is_required(client):
    for call in (lambda: client.get("/v1/jobs/1"), lambda: client.get("/v1/eval-runs"),
                 lambda: client.post("/v1/questions", json={"question": Q}),
                 lambda: client.get("/v1/jobs/1", headers={"Authorization": "Bearer wrong"})):
        r = call()
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized" and r.json()["request_id"]
    assert client.get("/v1/jobs/999999", headers={"X-API-Key": "test-key-123"}).status_code == 404


def test_upload_ingest_ask_and_request_id_follows_through(client, db):
    r = _upload(client, _filing(), headers={"X-Request-ID": "req-upload-1", "Idempotency-Key": "upload-key-0001"})
    assert r.status_code == 202 and r.headers["location"] == f"/v1/jobs/{r.json()['job_id']}"
    job_id = r.json()["job_id"]
    assert r.json()["created"] is True and r.json()["status"] == "queued" and r.headers["x-request-id"] == "req-upload-1"
    assert client.get(f"/v1/jobs/{job_id}", headers=KEY).json()["status"] == "queued"
    assert db.query("SELECT request_id FROM ingest_jobs WHERE id = %(id)s::bigint", {"id": job_id})[0]["request_id"] == "req-upload-1"

    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=3) == 1
    job = client.get(f"/v1/jobs/{job_id}", headers=KEY).json()
    assert job["status"] == "succeeded" and job["document_id"] and job["error"] is None

    r = client.post("/v1/questions", json={"question": Q}, headers={**KEY, "X-Request-ID": "req-ask-1"})
    body = r.json()
    assert r.status_code == 200 and body["status"] == "answered" and "forty states" in body["answer"]
    assert body["claims"][0]["citations"] and body["sources"][0]["doc"] == "ACME_2022_10K" and body["cached"] is False
    assert r.headers["x-answer-id"] == str(body["id"]) and "total;dur=" in r.headers["server-timing"]
    assert db.query("SELECT request_id FROM answers WHERE id = %(id)s::bigint", {"id": body["id"]})[0]["request_id"] == "req-ask-1"
    again = client.post("/v1/questions", json={"question": Q}, headers=KEY).json()
    assert again["cached"] is True and again["answer"] == body["answer"]
    stored = client.get(f"/v1/answers/{body['id']}", headers=KEY).json()
    assert stored["answer"] == body["answer"] and stored["status"] == "answered"
    assert client.get("/v1/answers/999999", headers=KEY).json()["error"]["code"] == "answer_not_found"
    assert client.get("/v1/eval-runs", headers=KEY).json() == {"eval_runs": []}
    agent = client.post("/v1/questions", json={"question": Q, "orchestration": "agent"}, headers=KEY)
    assert agent.status_code == 200 and agent.json()["status"] in ("answered", "abstained")


def test_same_file_ten_concurrent_uploads_one_document_one_job(client, db):
    content = _filing("ten concurrent")
    form = {**FORM, "doc_key": "ACME_TEN"}

    def send(i):
        headers = {"Idempotency-Key": "ten-concurrent-key"} if i % 2 == 0 else {}
        return _upload(client, content, name=f"copy{i}.html", form=form, headers=headers)
    with ThreadPoolExecutor(10) as pool:
        responses = list(pool.map(send, range(10)))
    assert [r.status_code for r in responses] == [202] * 10
    assert len({r.json()["job_id"] for r in responses}) == 1 and sum(r.json()["created"] for r in responses) == 1
    sha = responses[0].json()["sha256"]
    assert db.query("SELECT count(*) AS n FROM uploads WHERE sha256 = %(s)s::text", {"s": sha})[0]["n"] == 1
    assert db.query("SELECT count(*) AS n FROM ingest_jobs j JOIN uploads u ON u.id = j.upload_id WHERE u.sha256 = %(s)s::text",
                    {"s": sha})[0]["n"] == 1
    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=3) == 1
    assert db.query("SELECT count(*) AS n FROM documents WHERE doc_key = 'ACME_TEN'")[0]["n"] == 1


def test_bad_requests_get_one_error_shape(client, monkeypatch):
    cases = [
        (_upload(client, b"MZ\x90", name="tool.exe"), 415, "unsupported_file_type"),
        (_upload(client, b"", name="empty.html"), 422, "empty_file"),
        (_upload(client, _filing(), name="report.pdf"), 415, "content_does_not_match_extension"),
        (_upload(client, _filing("x"), form={**FORM, "form_type": "8-K"}), 422, "invalid_form_type"),
        (_upload(client, _filing("another"), headers={"Idempotency-Key": "upload-key-0001"}), 409, "idempotency_key_reused"),
        (client.post("/v1/documents", data=FORM, headers=KEY), 422, "invalid_request"),
        (client.post("/v1/questions", json={"question": "   "}, headers=KEY), 422, "empty_question"),
        (client.post("/v1/questions", json={"question": "x" * 1500}, headers=KEY), 422, "question_too_long"),
        (client.post("/v1/questions", json={}, headers=KEY), 422, "invalid_request"),
        (client.post("/v1/questions", json={"question": Q, "orchestration": "magic"}, headers=KEY), 422, "invalid_orchestration"),
        (client.get("/v1/jobs/not-a-number", headers=KEY), 422, "invalid_request"),
        (client.get("/v1/nothing-here", headers=KEY), 404, "not_found"),
    ]
    for r, status, code in cases:
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), r.text
        assert r.json()["request_id"] == r.headers["x-request-id"]
    monkeypatch.setattr(uploads, "MAX_UPLOAD_BYTES", 20)
    monkeypatch.setattr("app.api.main.MAX_UPLOAD_BYTES", 20)
    r = _upload(client, _filing("too large"))
    assert (r.status_code, r.json()["error"]["code"]) == (413, "file_too_large")


@pytest.mark.parametrize("fail, status, code", [("timeout", 504, "model_timeout"), ("rate_limit", 503, "model_rate_limited"),
                                                 ("server", 502, "model_unavailable"), ("bad_json", 502, "output_not_json")])
def test_model_failures_are_errors_not_half_answers(db, settings, fail, status, code):
    app = create_app(settings, runtimes=make_runtimes(settings, llm=ExtractiveStub(fail=fail)))
    r = TestClient(app).post("/v1/questions", json={"question": Q + " " + fail}, headers=KEY)
    assert r.status_code == status and r.json()["status"] == "failed" and r.json()["error"]["code"] == code
    assert "answer" not in r.json() and "claims" not in r.json()
    stored = TestClient(app).get(f"/v1/answers/{r.json()['id']}", headers=KEY).json()
    assert stored["status"] == "failed" and stored["error"]["code"] == code and "answer" not in stored


def test_database_error_in_the_middle_of_a_request(settings):
    class Broken:
        def query(self, *a, **k):
            raise DatabaseError("server closed the connection unexpectedly")
        execute = query

        def close(self):
            pass
    app = create_app(settings, runtimes=make_runtimes(settings, llm=ExtractiveStub()), connect=lambda url: Broken())
    r = TestClient(app).post("/v1/questions", json={"question": Q}, headers=KEY)
    assert r.status_code == 503 and r.json()["error"]["code"] == "database_unavailable"
