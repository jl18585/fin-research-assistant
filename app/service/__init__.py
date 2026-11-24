"""The service layer (plan A6, A7): what the HTTP API and the worker process call.

Everything here takes a `Database` and plain values, and knows nothing about HTTP, so that it can
be tested against a real PostgreSQL without a web framework.  `app/api` is the thin layer on top.
"""
