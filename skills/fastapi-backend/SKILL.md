---
name: fastapi-backend
description: How to build a Python API with FastAPI, Pydantic, SQLAlchemy, PostgreSQL and Redis.
---

# fastapi-backend

Applies when the project's Python backend uses FastAPI or SQLAlchemy. Otherwise ignore this skill.

- Pydantic models for every request and response (`response_model`); never return ORM objects or internal fields directly.
- Settings from environment variables through one settings object (for example `pydantic-settings`); no secret in code, defaults or examples.
- Database sessions through a dependency; SQLAlchemy 2.0 style (`select()`); no string-built SQL. Keep sync and async code consistent with what the project already uses.
- Schema changes only through migrations (Alembic): one migration per change, reversible, never edit a migration that may already have been applied, and add indexes for the queries you introduce.
- PostgreSQL holds the truth. Redis is a cache, queue or rate limiter: every key has a TTL and the app must survive Redis being empty.
- Errors: the correct HTTP status with a stable error body; never leak stack traces, SQL or internal paths to clients. Log with context but without secrets or personal data.
- Authentication and authorisation checked in dependencies on every protected route; test that a user cannot reach another user's data.
- Limit upload sizes and validate content types; paginate list endpoints.
- Tests with pytest and FastAPI's test client against a disposable database (the project's fixture or a container), never a shared or production one. Report the exact commands and results.
