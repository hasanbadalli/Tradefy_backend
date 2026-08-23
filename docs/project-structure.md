# Project structure — what every file does

A reference for "where does this belong?" and "what am I allowed to edit?".

---

## The map

```
Tradefy_Backend/
│
├── pyproject.toml          ← project manifest: dependencies + tool settings
├── uv.lock                 ← exact resolved versions (never edit by hand)
├── .python-version         ← pins Python 3.12 for uv
│
├── .env                    ← YOUR secrets and local config (never committed)
├── .env.example            ← template of .env, no real secrets (committed)
├── .gitignore
│
├── docker-compose.yml      ← defines the PostgreSQL + Redis containers
├── docker/
│   └── postgres/init.sql   ← runs ONCE when the database volume is created
│
├── alembic.ini             ← Alembic settings (where migrations live, logging)
├── alembic/
│   ├── env.py              ← how migrations connect + which models to compare
│   ├── script.py.mako      ← template for generated migration files
│   └── versions/           ← the migrations themselves, one file per change
│
├── app/                    ← THE APPLICATION
│   ├── main.py             ← app factory: wires middleware, errors, routers
│   ├── core/               ← cross-cutting; knows nothing about any domain
│   │   ├── config.py       ← every setting, typed and validated at boot
│   │   ├── database.py     ← engine, session factory, Base
│   │   └── exceptions.py   ← domain errors + their HTTP status mapping
│   ├── api/
│   │   ├── health.py       ← liveness + readiness probes
│   │   └── v1.py           ← mounts module routers under /api/v1
│   └── modules/            ← ONE FOLDER PER DOMAIN — where you'll work
│
├── tests/
│   ├── conftest.py         ← shared fixtures (auto-discovered by pytest)
│   └── test_health.py
│
└── docs/
    ├── architecture.md     ← why the structure is what it is
    └── project-structure.md ← this file
```

Everything else — `.venv/`, `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/`,
`__pycache__/` — is generated. It is gitignored and safe to delete; the tools
rebuild it.

---

## How often you touch each file

| File | You edit it |
| --- | --- |
| `app/modules/**` | **Constantly** — this is the actual work |
| `alembic/versions/*.py` | Read every generated one before applying |
| `app/core/config.py` | When adding a setting |
| `.env` / `.env.example` | Alongside `config.py` — always both |
| `app/api/v1.py` | Once per new module |
| `alembic/env.py` | Once per new module (import its models) |
| `pyproject.toml` | Via `uv add`, not by hand |
| `app/main.py` | Rarely — middleware, startup |
| `app/core/database.py` | Almost never |
| `docker-compose.yml` | When adding infrastructure |
| `uv.lock` | **Never by hand.** `uv` owns it |

---

## The files in detail

### `pyproject.toml`

The project manifest — the modern replacement for `requirements.txt` plus
`setup.py` plus `.flake8` plus `pytest.ini`. It holds:

* `dependencies` — what production needs
* `[dependency-groups] dev` — pytest, ruff, mypy. A production image installs
  with `--no-dev` and never ships a linter.
* `[tool.ruff]`, `[tool.mypy]`, `[tool.pytest.ini_options]` — tool config, so
  the repo has one config file instead of five dotfiles.

Add dependencies with `uv add fastapi-users`, not by editing the file — that
way the lockfile updates in the same step.

### `uv.lock`

Every package, its exact version, and a hash. `uv sync` installs precisely
this. **Commit it.** It's the difference between "works on my machine" and a
reproducible build. Never edit it.

### `.python-version`

Contains `3.12`. `uv` reads it and uses (downloading if needed) that exact
interpreter, ignoring whatever `python` means on your PATH.

### `.env` vs `.env.example`

`.env` holds real values including your `SECRET_KEY`, and is gitignored.
`.env.example` is the committed template with placeholders — it documents what
must be configured. **When you add a setting to `config.py`, add it to
`.env.example` in the same commit**, or the next person cannot start the app.

### `docker-compose.yml`

Declares two containers: PostgreSQL (with pgvector) and Redis. Key parts:

* `image:` — which prebuilt image to run
* `ports: "5433:5432"` — **host:container**. Only the host side is unusual,
  because 5432 was already taken on this machine.
* `volumes:` — `postgres_data` is where rows actually live; it survives
  container deletion.
* `healthcheck:` — how Docker decides the service is *ready*, not merely
  *started*. Without it, the first migration after `up` can race the database.

The application is deliberately **not** in here. Running it on the host gives
instant reload and a debugger that attaches normally.

### `docker/postgres/init.sql`

Runs **once**, the first time the Postgres volume is initialised, as superuser.
It enables `vector` (for RAG), `pg_trgm` (fuzzy search) and `uuid-ossp`.

Editing it later does nothing — the volume already exists. To re-run it:
`docker compose down -v && docker compose up -d` (destroys all data).

### `alembic.ini` and `alembic/`

Migrations: versioned, ordered changes to the database schema.

`alembic/env.py` is the part we customised. It pulls the database URL from
`app.core.config` instead of the ini file (so credentials live in one place),
and imports model metadata so `--autogenerate` can diff the ORM against the
live database.

`alembic/versions/` holds one file per change, each with `upgrade()` and
`downgrade()`. **Read every generated migration before applying it** —
autogenerate cannot detect a rename; it sees a drop plus an add, which silently
destroys data.

### `app/main.py`

Builds the app inside `create_app()` rather than at module level, so importing
the module has no side effects and tests can construct their own instance. It
adds CORS, registers exception handlers, and mounts routers. Health routes sit
*outside* the `/api/v1` prefix because they describe the process, not the API.

### `app/core/config.py`

Every environment value enters here. There is no `os.getenv()` anywhere else.
Settings are typed and validated at startup, so a missing key crashes on boot
with a precise message rather than at 3am on the first request that needs it.

### `app/core/database.py`

The engine (connection pool, one per process), the session factory, and `Base`.
`get_session()` is the FastAPI dependency giving one session per request — the
unit-of-work boundary. It does not commit; the service layer decides when work
is complete.

### `app/core/exceptions.py`

Domain errors (`NotFoundError`, `ConflictError`, …) and the single handler that
maps them to status codes. **Services raise these, never `HTTPException`** —
that is what keeps business logic callable from a worker, a CLI or an agent.

### `app/api/health.py`

`/health` is liveness: it must not touch the database, or a brief outage makes
an orchestrator restart every instance. `/health/ready` is readiness: it *does*
check, so a struggling instance leaves the load balancer without being killed.

### `app/api/v1.py`

The only file that knows how module routers compose into a URL space. Add one
line per module.

### `app/modules/`

One folder per domain, each containing all its layers:

```
modules/accounts/
├── models.py       SQLAlchemy tables
├── repository.py   database access — the only place that knows SQL
├── service.py      business rules — must NOT import fastapi
├── schemas.py      Pydantic request/response contracts
└── router.py       HTTP endpoints
```

This is where you will spend nearly all your time.

### `tests/conftest.py`

Fixtures defined here are available to every test with no import. The `client`
fixture calls the ASGI app in-process — no port, no server, no race — while
still exercising routing, middleware, dependencies and serialisation.
