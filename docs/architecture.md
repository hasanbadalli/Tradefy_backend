# Tradefy Backend — Architecture

The reasoning behind the structure. Read this before adding a module.

---

## 1. What we are actually building

Not "a FastAPI app". A system that will eventually have **four entry points**
into the same business logic:

| Entry point | Example |
| --- | --- |
| HTTP API | `POST /api/v1/orders` |
| Background worker | nightly recommendation training |
| Data pipeline | embed product descriptions for RAG |
| LLM agent | a LangGraph tool that looks up an order |

Almost every FastAPI project that becomes unmaintainable does so the same way:
the logic lives inside the route handlers. Then a background job needs to
"create an order", discovers the function requires a `Request` and a
`Depends()`, and gets copy-pasted. Now there are two implementations, and they
drift.

Hence the rule that everything else follows from:

> **Business logic must not know that HTTP exists.**

---

## 2. The layers

```
   HTTP  ─────────►  router.py      FastAPI only. Parse, authorise, status codes.
                          │
                          ▼
                     schemas.py     Pydantic. The public API contract.
                          │
                          ▼
                     service.py     Business rules. NO fastapi import. Ever.
                          │
                          ▼
                   repository.py    The only place that knows SQL / the ORM.
                          │
                          ▼
                     models.py      SQLAlchemy. Persistence shape.
                          │
                          ▼
                     PostgreSQL
```

**Dependencies point downward only.** A service never imports a router. A
repository never imports a service.

### Why schemas are separate from models

Two reasons, both of which bite eventually:

1. **Security.** `User` has `password_hash` on it. Return the ORM object
   directly and one missing `response_model` leaks every hash you store.
2. **Rate of change.** The database schema and the public API contract change
   for different reasons. Renaming a column should not be a breaking API
   change. The schema layer is the seam that lets them move independently.

### Why a repository sits between service and ORM

The service says "give me products matching these filters". It does not know
whether that is a SQL query, a cached result, or later an Elasticsearch call.
When recommendations arrive, `ProductRepository` gains `get_by_ids()` and
nothing above it changes.

### Why services must not import FastAPI

Because the trainer, the ingestion pipeline, the CLI and the agent all need to
call them. This constraint is what makes the AI features possible later without
duplicating logic. It costs nothing now and is nearly impossible to retrofit.

---

## 3. Module structure

Organised **vertically by domain**, then **horizontally by layer** inside each:

```
app/
├── main.py                  app factory: middleware, handlers, router mounting
├── core/                    cross-cutting; no domain knowledge
│   ├── config.py            typed settings, validated at boot
│   ├── database.py          engine, session factory, Base
│   ├── security.py          hashing, JWT            (step 2)
│   ├── exceptions.py        domain errors + HTTP mapping
│   └── dependencies.py      get_db, get_current_user (step 2)
├── modules/
│   ├── accounts/            router · schemas · service · repository · models
│   ├── catalog/
│   ├── cart/
│   ├── orders/
│   ├── recommendations/     later
│   └── assistant/           later — RAG + agents
├── workers/                 background jobs
└── api/
    ├── health.py            liveness + readiness
    └── v1.py                assembles module routers under /api/v1
```

### Why by domain rather than by layer

The common tutorial layout puts `models/`, `routers/`, `schemas/` at the root.
It looks tidy and does not scale: one feature touches five distant directories,
and nothing marks where a domain begins or ends. Grouping by domain makes a
feature one folder, and makes the boundary visible.

### Why a modular monolith, not microservices

Microservices trade a compile-time problem (coupling) for a runtime one:
network partitions, eventual consistency, distributed tracing, deployment
orchestration. A modular monolith gives the **boundaries** without the
**operations**. A clean module can be extracted into a service in a day; a
distributed ball of mud never un-distributes.

---

## 4. Where the future pieces attach

**ML recommendations.** Separate the *training path* from the *serving path*.
Training is batch, slow and heavy; serving must answer in milliseconds. An
offline job computes recommendations and writes them to a table; the endpoint
is an indexed lookup and never invokes a model in the request path.

**RAG.** `pgvector` in the same PostgreSQL rather than a separate vector
database — one datastore, one backup story, and embeddings can be `JOIN`ed
against real product rows, which a standalone vector DB cannot do. Pinecone and
friends earn their keep at tens of millions of vectors. RAG itself is ~90% data
plumbing (chunk → embed → store → retrieve) and ~10% LLM call.

**LangGraph agents.** An agent is a loop that calls *tools*. The tools will be
`catalog_service.search()`, `orders_service.get_status()` — which works only
because services are framework-agnostic. This is the payoff of section 2.

**Background work.** Redis plus a task queue (ARQ, async-native, or Celery).
Rule: an HTTP request never does slow work.

---

## 5. Async, and its one trap

FastAPI + SQLAlchemy 2.0 async + asyncpg. The future workload is I/O-bound —
LLM APIs, vector search, external services — which is exactly what async is for.

**The trap:** async only helps if you never block the event loop. One
synchronous `requests.get()`, or a local model inference inside an `async def`,
freezes *every* concurrent request in that worker process. CPU-bound work goes
to a worker process or `run_in_executor`.

---

## 6. Decisions already made, and why

| Decision | Reason |
| --- | --- |
| Python 3.12 (not 3.14) | PyTorch, sentence-transformers and the LangChain ecosystem lag new releases by 6–12 months. A backend runtime is chosen for its dependency ecosystem, not its version number. |
| `uv` | One tool for Python versions, dependencies, lockfile and virtualenv. `uv.lock` is committed and makes builds reproducible. |
| PostgreSQL + pgvector from day one | Enabling the extension later is easy; discovering mid-project that the datastore cannot do vector search is not. |
| One database driver (asyncpg) | Many projects keep a second sync driver for Alembic. One driver means one URL and one place to get credentials wrong. `alembic/env.py` bridges the sync migration API onto the async connection with `run_sync`. |
| App factory (`create_app()`) | Tests build their own instance; importing the module has no side effects. |
| Alembic from the first commit | `Base.metadata.create_all()` cannot alter an existing table, so it is unusable the moment you have data you care about. |
| Domain errors, not `HTTPException` | See section 2. |
| Strict `mypy` from day one | Retrofitting types onto an untyped codebase is far more painful than never letting it become untyped. |
| Argon2id for passwords | Memory-hard, so GPU/ASIC cracking farms lose their advantage. bcrypt silently truncates at 72 bytes. |
| SHA-256 for refresh tokens | They are already 256 random bits, so slow hashing buys nothing — but lookup requires a *deterministic* hash, which salted Argon2 cannot provide. |
| Refresh token in an httpOnly cookie | XSS cannot read it. The short-lived access token stays in memory, so stealing it buys 30 minutes and no way to extend. |
| Refresh rotation + reuse detection | A stolen refresh token is usable at most once; replaying a spent one revokes every session for that user. |

---

## 7. Implementation notes

Things that look wrong, or invite a well-meaning "fix" that breaks something.
The code carries no comments, so they are recorded here.

| Where | Note |
| --- | --- |
| `core/database.py` — `expire_on_commit=False` | With the default, touching an attribute after `commit()` triggers a lazy refresh, which raises `MissingGreenlet` in async code. |
| `core/database.py` — `get_session` | Deliberately never commits. The service layer owns the unit of work, so a request that fails halfway cannot persist a partial write. |
| `core/security.py` — `verify_password_dummy` | Burns ~50ms when an email does not exist. Without it, unknown-email returns in ~1ms and wrong-password in ~50ms, and that gap makes login an account-enumeration oracle. |
| `core/security.py` — `algorithms=[ALGORITHM]` | An allow-list. Trusting the algorithm named *in the token* is the classic JWT flaw. |
| `core/security.py` — the `typ` claim | Both token kinds are signed with the same key. Without a type check, a 30-day refresh token is accepted anywhere an access token is. |
| `core/security.py` — SHA-256 for refresh tokens | Not an inconsistency with Argon2. The value is already 256 random bits, so slowness buys nothing, and lookup needs a *deterministic* hash that salted Argon2 cannot give. |
| `accounts/models.py` — `lazy="raise"` | Sessions must never load just because a user was loaded. In async SQLAlchemy a lazy load raises instead of quietly issuing a query. |
| `accounts/repository.py` — `get_by_hash` | Returns revoked and expired rows **on purpose**. The service must tell "never existed" from "already used"; the second is evidence of theft. Filtering here would destroy that signal. |
| `accounts/repository.py` — the `cast` | `execute()` is typed for SELECT, which has no row count; an UPDATE really does return a `CursorResult`. |
| `accounts/service.py` — `flush` before `_issue_tokens` | Sends the INSERT so the row exists for the refresh-token foreign key, while staying inside one rollback-able transaction. |
| `accounts/service.py` — `register` raises on duplicate email | Confirms to an anonymous caller that an address is registered. Accepted for now; the fix needs email delivery we do not have. |
| `accounts/service.py` — `get_user_from_access_token` | Hits the database every authenticated request. Correctness over statelessness: a deactivated user loses access immediately. At scale, cache it — do not skip it. |
| `pyproject.toml` — session-scoped event loop | `core/database` holds a module-level pool, and an asyncpg connection is bound to its creating loop. A loop per test makes test 2 check out test 1's dead connection: "Event loop is closed". |
| `alembic/env.py` — the unused model import | Its only job is the side effect of registering tables on `Base.metadata`. Without it, autogenerate produces an empty migration. |

---

## 8. Roadmap

1. ✅ **Foundation** — skeleton, config, database, Docker, Alembic, tooling, health
2. ✅ **Accounts** — users, registration, login, JWT, refresh rotation, auth dependencies
3. **Catalog** — products, categories, filtering, sorting, pagination
4. **Cart & orders**
5. **Workers** — background task infrastructure
6. **Recommendations** — offline training, online serving
7. **Assistant** — RAG over the catalogue, then agents
