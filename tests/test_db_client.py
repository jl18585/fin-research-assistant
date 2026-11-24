

def test_ctes_are_lifted_out_for_the_psql_wrapper():
    from app.db.client import _split_ctes
    assert _split_ctes("SELECT 1 AS n") == ("", "SELECT 1 AS n")
    ctes, main = _split_ctes("WITH up AS (INSERT INTO t (a) VALUES (')') RETURNING id), "
                             "job AS (INSERT INTO j SELECT id FROM up RETURNING id) "
                             "SELECT (SELECT id FROM up) AS u, (SELECT id FROM job) AS j")
    assert ctes == "up AS (INSERT INTO t (a) VALUES (')') RETURNING id), job AS (INSERT INTO j SELECT id FROM up RETURNING id)"
    assert main == "SELECT (SELECT id FROM up) AS u, (SELECT id FROM job) AS j"
