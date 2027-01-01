"""The public demo: what a visitor without a key may do, the limits, and the connection pool."""

import threading
import time

import pytest

from app.service.demo import RateLimiter, client_address

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("multipart")
pytest.importorskip("psycopg_pool")

from dataclasses import replace  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.api.main import create_app  # noqa: E402
from app.db.client import connect  # noqa: E402
from app.db.pool import Pool  # noqa: E402
from app.llm.client import PRICES  # noqa: E402
from app.llm.stub import ExtractiveStub  # noqa: E402
from app.service import tasks  # noqa: E402
from app.service.runtime import Settings, make_runtimes  # noqa: E402
from tests.pg import db, needs_db, schema, scoped_url  # noqa: E402,F401  (fixtures)

KEY = {"X-API-Key": "owner-key"}
Q = "How many states does Acme sell rocket skates in, according to its 2022 10-K?"


# ---------------------------------------------------------------- rules that need no database
def test_rate_limiter_slides_and_counts_each_visitor_alone():
    now = [100.0]
    limiter = RateLimiter(2, 60, clock=lambda: now[0])
    assert limiter.check("a") == 0 and limiter.check("a") == 0
    assert limiter.check("a") == pytest.approx(60) and limiter.check("b") == 0
    now[0] += 59
    assert limiter.check("a") == pytest.approx(1)
    now[0] += 1
    assert limiter.check("a") == 0


def test_rate_limiter_does_not_grow_without_bound():
    now = [0.0]
    limiter = RateLimiter(1, 60, clock=lambda: now[0], max_keys=3)
    assert [limiter.check(k) for k in "abc"] == [0, 0, 0] and limiter.check("d") > 0
    now[0] = 61
    assert limiter.check("d") == 0 and len(limiter._calls) == 1


@pytest.mark.parametrize("forwarded, proxies, expected", [
    (None, 0, "10.0.0.1"), ("1.2.3.4", 0, "10.0.0.1"), (None, 1, "10.0.0.1"), ("1.2.3.4", 1, "1.2.3.4"),
    ("9.9.9.9, 1.2.3.4", 1, "1.2.3.4"),           # the visitor sent 9.9.9.9 to look like somebody else
    ("9.9.9.9, 1.2.3.4, 10.1.1.1", 2, "1.2.3.4")])
def test_client_address_trusts_only_what_the_proxies_appended(forwarded, proxies, expected):
    assert client_address("10.0.0.1", forwarded, proxies) == expected


# ---------------------------------------------------------------- over HTTP
@pytest.fixture(scope="module")
def settings(schema, tmp_path_factory):
    web = tmp_path_factory.mktemp("web")
    (web / "index.html").write_text("<!doctype html><title>demo</title>")
    return Settings(database_url=scoped_url(schema), upload_dir=tmp_path_factory.mktemp("uploads"), web_dir=web,
                    api_keys={"owner-key": "owner"}, public_demo=True, public_rate=0, public_budget_usd=1.0, db_pool=3)


@pytest.fixture(scope="module")
def seeded(db, settings):
    with TestClient(create_app(settings, runtimes=make_runtimes(settings, llm=ExtractiveStub()))) as c:
        form = {"company": "Acme Corp", "ticker": "ACME", "form_type": "10-K", "fiscal_year": "2022", "report_date": "2022-12-31"}
        html = (b"<html><body><p>Item 1. Business</p><p>Acme sells anvils and rocket skates to coyotes in forty states "
                b"through a network of desert outlets.</p></body></html>")
        assert c.post("/v1/documents", data=form, files={"file": ("a.html", html, "text/html")}).status_code == 401
        assert c.post("/v1/documents", data=form, files={"file": ("a.html", html, "text/html")}, headers=KEY).status_code == 202
    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=2) == 1
    return db


def _client(settings, llm=None, **changes):
    s = replace(settings, **changes)
    return TestClient(create_app(s, runtimes=make_runtimes(s, llm=llm or ExtractiveStub())))


@needs_db
def test_visitor_can_read_search_and_ask_but_nothing_else(seeded, settings):
    with _client(settings) as c:
        cfg = c.get("/v1/config").json()
        assert cfg["public_demo"] is True and cfg["key_required"] is False and cfg["model"] == "stub-extractive"
        docs = c.get("/v1/documents").json()["documents"]
        assert [d["doc_key"] for d in docs] == ["ACME_2022_10K"] and docs[0]["passages"] >= 1
        found = c.post("/v1/search", json={"query": "Acme rocket skates", "limit": 3}).json()
        assert found["results"][0]["doc"] == "ACME_2022_10K" and "forty states" in found["results"][0]["text"]
        answer = c.post("/v1/questions", json={"question": Q}).json()
        cited = answer["claims"][0]["citations"][0]
        passage = c.get(f"/v1/passages/{cited}").json()
        assert answer["claims"][0]["quote"] in passage["text"] and passage["company"] == "Acme Corp"
        for path in ("/v1/jobs/1", f"/v1/answers/{answer['id']}", "/v1/eval-runs"):
            assert c.get(path).status_code == 401, path
        assert c.get("/v1/documents", headers={"X-API-Key": "wrong"}).status_code == 401
        assert c.get("/v1/passages/999999").json()["error"]["code"] == "passage_not_found"
        assert c.post("/v1/search", json={"query": "x", "limit": 500}).status_code == 422
        assert seeded.query("SELECT asked_by FROM answers ORDER BY id DESC LIMIT 1")[0]["asked_by"] == "public"


@needs_db
def test_everything_needs_a_key_when_the_demo_is_off(seeded, settings):
    with _client(settings, public_demo=False) as c:
        assert c.get("/v1/config").json()["key_required"] is True
        assert c.get("/v1/documents").status_code == c.get("/v1/passages/1").status_code == 401
        assert c.post("/v1/search", json={"query": "x"}).status_code == 401
        assert c.post("/v1/questions", json={"question": Q}).status_code == 401
        assert c.get("/v1/documents", headers=KEY).status_code == 200


@needs_db
def test_rate_limit_applies_to_visitors_not_to_key_holders(seeded, settings):
    with _client(settings, public_rate=2, proxy_hops=1) as c:
        one, other = {"X-Forwarded-For": "1.1.1.1"}, {"X-Forwarded-For": "2.2.2.2"}
        codes = [c.post("/v1/search", json={"query": "anvils"}, headers=one).status_code for _ in range(3)]
        assert codes == [200, 200, 429]
        r = c.post("/v1/questions", json={"question": Q}, headers=one)
        assert r.json()["error"]["code"] == "rate_limited" and 1 <= int(r.headers["retry-after"]) <= 60
        assert c.post("/v1/search", json={"query": "anvils"}, headers=other).status_code == 200
        assert all(c.post("/v1/search", json={"query": "anvils"}, headers={**KEY, **one}).status_code == 200 for _ in range(4))


@needs_db
def test_daily_budget_stops_new_questions_but_not_cached_ones_or_key_holders(seeded, settings, monkeypatch):
    llm = ExtractiveStub()
    monkeypatch.setitem(PRICES, llm.model, (100.0, 100.0))         # the stub with a price, so there is something to add up
    with _client(settings, llm, public_budget_usd=0.005) as c:
        first = "In how many states does Acme sell anvils, according to its 2022 10-K?"
        assert c.post("/v1/questions", json={"question": first}).json()["status"] == "answered"
        calls = llm.calls
        r = c.post("/v1/questions", json={"question": first + " Be brief."})
        assert r.status_code == 429 and r.json()["error"]["code"] == "demo_budget_used_up" and llm.calls == calls
        assert c.post("/v1/questions", json={"question": first}).json()["cached"] is True
        assert c.post("/v1/questions", json={"question": first + " Be brief."}, headers=KEY).status_code == 200
        seeded.execute("UPDATE answers SET created_at = created_at - interval '1 day' WHERE asked_by = 'public'")
        assert c.post("/v1/questions", json={"question": first + " In one line."}).status_code == 200


def test_a_public_demo_refuses_to_start_when_it_cannot_price_its_model(settings):
    class Unpriced(ExtractiveStub):
        model = "some-new-model"
    with pytest.raises(ValueError, match="some-new-model"):
        _client(settings, Unpriced())


@needs_db
def test_interface_is_served_without_hiding_the_api(seeded, settings):
    with _client(settings) as c:
        r = c.get("/")
        assert r.status_code == 200 and "<title>demo" in r.text and "default-src 'self'" in r.headers["content-security-policy"]
        assert c.get("/v1/nothing").json()["error"]["code"] == "not_found"
        assert c.get("/../app/api/main.py").status_code == 404


@needs_db
def test_pool_holds_no_connection_during_the_model_call(seeded, settings):
    """Eight slow questions at once through three connections: with a connection held for the whole
    request they would queue and take three rounds of the model's delay."""
    with _client(settings, ExtractiveStub(delay_seconds=0.5), cache=False) as c:
        codes = []
        threads = [threading.Thread(target=lambda: codes.append(c.post("/v1/questions", json={"question": Q}).status_code))
                   for _ in range(8)]
        t0 = time.perf_counter()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert codes == [200] * 8 and time.perf_counter() - t0 < 1.4


@needs_db
def test_pool_replaces_connections_the_server_closed(seeded, settings):
    pool = Pool(settings.database_url, 2)
    try:
        pid = pool.database().query("SELECT pg_backend_pid() AS pid")[0]["pid"]
        admin = connect(settings.database_url)
        admin.query("SELECT pg_terminate_backend(%(p)s::int) AS ok", {"p": pid})
        admin.close()
        assert pool.database().query("SELECT pg_backend_pid() AS pid")[0]["pid"] != pid
    finally:
        pool.close()
