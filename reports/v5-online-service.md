# V5: a service other people can use

2027-01-01. Branch `feature/online-service`, from `dev` at `1aabfae`. No model calls were made for this version.

## What was added

| Part | Where | How it was checked |
|---|---|---|
| Web interface: question, answer, claims linked to the marked source passage, calculations with their inputs | `web/` | 16 component and unit tests; real Chrome at 1280 and 390 px |
| MCP server with four read-only tools | `app/mcp_server.py` | 5 tests with the SDK's own client, one of them against the process over stdio |
| Public-demo mode: no key for asking and reading, rate limit per address, daily spending cap | `app/service/demo.py` | 16 tests, over HTTP with a real PostgreSQL |
| Connection pool that lends a connection per statement | `app/db/pool.py` | tests for concurrency and dropped connections; load comparison below |
| Azure: Bicep template, one-time setup script, deploy workflow | `infra/`, `.github/workflows/deploy.yml` | Bicep compiler only; **never run against Azure** |

## Connection pool

Stub model with a fixed 0.8 s delay, cache off, 21 filings, 30 questions, 20 s per level, one run each, on a development
machine with 4 vCPU that also ran the load generator and PostgreSQL. Data: `reports/evidence/v5-pool/`.

| Users | Variant | Peak connections (whole run) | Questions/s | p50 / p95 (s) | Errors |
|---|---|---|---|---|---|
| 10 | one per request | 50 | 11.7 | 0.88 / 0.93 | 0 |
| 10 | pool of 8 | 8 | 11.1 | 0.93 / 0.96 | 0 |
| 50 | one per request | 50 | 42.1 | 1.20 / 1.52 | 0 |
| 50 | pool of 8 | 8 | 41.6 | 1.23 / 1.50 | 0 |

These numbers are not comparable with V4a's, which came from a 2-vCPU CI runner. The difference in throughput is
within what one short run can show. With the database stopped for 8 s, requests answered 503 after about 2 s each (the pool's wait) and
the first request after the restart succeeded.

## Limits

- The interface was looked at with an answer recorded from the evaluated configuration, and runs against the stub in CI. The
  real model has not been used through it yet.
- The rate limit counts in one process. The spending cap can be passed by the cost of questions already running.
- `FRA_PROXY_HOPS=1` for Azure Container Apps follows from how X-Forwarded-For works; it has to be confirmed on the deployment.
