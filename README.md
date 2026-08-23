# Tradefy Backend

FastAPI service for the Tradefy storefront. PostgreSQL + pgvector, async
SQLAlchemy, Alembic migrations.

Architecture and the reasoning behind it: **[docs/architecture.md](docs/architecture.md)**

---

## Requirements

- [uv](https://docs.astral.sh/uv/) — manages Python, dependencies and the venv
- Docker Desktop — runs PostgreSQL and Redis

Python itself is **not** a prerequisite: `uv` downloads and pins the version in
`.python-version` (3.12) per-project, without touching system installs.

---

## Setup

```bash
# 1. Install dependencies (creates .venv, installs from uv.lock)
uv sync

# 2. Create your local environment file
cp .env.example .env
#    then set SECRET_KEY:
#    python -c "import secrets; print(secrets.token_urlsafe(32))"

# 3. Start the database and Redis
docker compose up -d

# 4. Apply migrations
uv run alembic upgrade head

# 5. Run the API
uv run uvicorn app.main:app --reload
```

- API — <http://localhost:8000>
- Docs — <http://localhost:8000/docs>
- Liveness — <http://localhost:8000/health>
- Readiness — <http://localhost:8000/health/ready>

> **Ports.** PostgreSQL is published on **5433** and Redis on **6380**, not
> their defaults, because 5432 and 6379 were already taken on this machine.
> Inside the containers they still use standard ports; only the host mapping
> differs. See the comments in `docker-compose.yml`.

---

## API

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/auth/register` | — | Create an account, sign in |
| POST | `/api/v1/auth/login` | — | Sign in |
| POST | `/api/v1/auth/refresh` | refresh cookie | Rotate the session, new access token |
| POST | `/api/v1/auth/logout` | refresh cookie | End this session (idempotent) |
| POST | `/api/v1/auth/logout-all` | bearer | End every session |
| GET | `/api/v1/auth/me` | bearer | The signed-in user |

The **access token** is returned in the body — hold it in memory and send it as
`Authorization: Bearer <token>`. The **refresh token** is set as an httpOnly
cookie scoped to `/api/v1/auth`, so JavaScript cannot read it and it is not
attached to ordinary API calls.

Refresh tokens rotate on every use. Presenting one twice is treated as theft
and revokes every session for that user.

---

## Everyday commands

```bash
uv run uvicorn app.main:app --reload    # dev server
uv run pytest                           # tests
uv run ruff check --fix .               # lint
uv run ruff format .                    # format
uv run mypy app                         # type check

uv add <package>                        # add a dependency (updates uv.lock)
uv add --dev <package>                  # add a dev-only dependency
```

### Migrations

```bash
uv run alembic revision --autogenerate -m "add users table"
uv run alembic upgrade head             # apply
uv run alembic downgrade -1             # roll back one
uv run alembic current                  # what is applied
uv run alembic history                  # all revisions
```

**Always read a generated migration before applying it.** Autogenerate is a
first draft, not an authority: it cannot detect table or column *renames* — it
sees a drop and an add, which silently destroys data.

A new module's models must be imported in `alembic/env.py`, or autogenerate
will not see them and will produce an empty migration.

---

## Layout

```
app/
├── main.py            app factory
├── core/              config, database, exceptions — cross-cutting
├── modules/           one folder per domain, each with all its layers
└── api/               health checks and version assembly
alembic/               migrations
tests/
docs/architecture.md   why the structure is what it is
```

The one rule to keep in mind while working here:

> **Business logic lives in `service.py` and must never import FastAPI.**

Services raise domain errors from `app/core/exceptions.py`; a single handler
maps them to HTTP status codes. That is what lets a background worker, a data
pipeline and (later) an LLM agent call the same code as the API.

---

## Troubleshooting

**`docker compose up` fails to connect** — Docker Desktop is not running.

**Port already in use** — another project holds 5433/6380. Change the host side
of the mapping in `docker-compose.yml` and update `POSTGRES_PORT` in `.env`.

**Autogenerate produced an empty migration** — the model was not imported in
`alembic/env.py`, or it does not inherit from `app.core.database.Base`.

**`MissingGreenlet` at runtime** — a lazy-loaded relationship was touched
outside an async context. Load it eagerly with `selectinload()` in the
repository.

**Settings validation error on boot** — that is the design working. `.env` is
missing a required key or has a typo; the message names the field.
