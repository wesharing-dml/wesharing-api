# PTC API (White-label Distribution)

**English** | [한국어](README.ko.md)

Backend API for a community sharing platform that connects people who own spaces and talents with people who want to use them,
and lets participants set and keep usage rules through **deliberation**.
Each partner **runs this distribution on its own infrastructure**. One deployment serves one partner, so there is no multi-tenancy.

- Installation, brand settings, terms replacement, updates: [`docs/whitelabel/README.md`](docs/whitelabel/README.md) (Korean)
- Environment variable template: [`docs/whitelabel/partner.env.example`](docs/whitelabel/partner.env.example)
- Feature flows and API integration docs: [`docs/README.md`](docs/README.md) (Korean)

## Features

| Area | Description |
|---|---|
| Accounts & auth | Email verification, Kakao/Naver/Google/Apple social login, JWT sessions, DID-based signup and usage proofs |
| Spaces | Space registration and rules, ownership/usage verification (OCR), calendar and operating hours, external space API sync, risk score calculation |
| Talents | Talent registration, credential verification (OCR) |
| Events | Event proposal → auto approval / light deliberation / full deliberation, participation and attendance (QR), booking, reviews and review summaries |
| Deliberation & rules | Opinions and evidence submission, peer groups, rule change proposals and applying current rules, change notifications |
| Payments & settlement | Event payments (external payment service), platform fee and community contribution, settlement evidence |
| Trust & proofs | Operating history, proof package PDF, trust receipts, badges and endorsements |
| Operations | Terms revisions and consent history, user manuals, CS inquiries, content moderation, provider management, push notifications |
| Conversational entry point | `/api/chats/` — sends the user message to the SLM server for intent classification and builds response cards for that intent |

## Architecture

```
            Mobile app / Web (FE)
                   │ HTTPS
                   ▼
┌─────────────────────────────────────────────┐
│ API server (FastAPI · uvicorn)               │
│  middlewares  request logging → auth (JWT)   │
│               → CORS → moderation context    │
│  routes       /api/*, /health_check,         │
│               /open/*, /.well-known/*        │
│  services     domain logic · integrations    │
│  models       SQLAlchemy                     │
│  startup      operating-history maintenance  │
└──────┬──────────────────────────┬───────────┘
       │                          │
       ▼                          ▼
┌──────────────┐         ┌──────────────────────┐
│ PostgreSQL   │◀────────│ Workers (app/workers) │
│ (Alembic)    │         │  push dispatch/expiry │
└──────────────┘         │  event open/close     │
                         │  rule change apply    │
                         │  space sync retry     │
                         └──────────────────────┘
       │
       ▼ External integrations
  DID · Payments · Search service · SLM service · Chat intent (SLM)
  AWS (S3·SES) · FCM · Kakao Map · Google Vision OCR · Social login
```

- The **API server** and **workers** share the same codebase, `.env`, and database, and run as separate processes.
- All business APIs live under `/api` and pass the common activity restriction check (`enforce_activity_access`).
- The API server accesses the DB asynchronously (asyncpg); Alembic uses a synchronous driver (psycopg2).
- Response format and error codes are unified in `app/utils/api_response.py` and `app/constants/response_codes.py`
  (list: `docs/error_codes.csv`).
- User-facing messages and API descriptions are in Korean (some notifications and terms also support English via `app/i18n`).

### Workers

| Module | Role |
|---|---|
| `continuous_service_worker` | Runs the push, event, and rule change workers below periodically in one long-running process |
| `push_dispatch_worker` | Sends pending pushes, moderation maintenance, expires stale space verification requests, retries talent OCR |
| `event_lifecycle_worker` | Applies scheduled event open/close |
| `rule_change_current_worker` | Processes the rule change outbox, purges expired data |
| `space_sync_retry_worker` | Retries failed external space syncs |

```bash
uv run python -m app.workers.continuous_service_worker
uv run python -m app.workers.space_sync_retry_worker
```

### External integrations

All endpoints and keys are configured through environment variables (`app/config/base_config.py`, `docs/whitelabel/partner.env.example`).

| Integration | Purpose | Main environment variables |
|---|---|---|
| DID | Issue and verify signup/usage/ownership proofs, payment rules | `DID_SERVICE_URL`, `DID_ISSUER_DID`, `DID_AUTH_TOKEN` |
| External payments | Event payments and refunds | `EXTERNAL_PAYMENT_*` |
| Search service | Space search and indexing (sync on space create/update/delete) | `SEARCH_API_URL`, `SEARCH_API_KEY`, `SEARCH_API_TIMEOUT_SEC` |
| SLM service | Event risk assessment, rule change proposals, review summaries, space image review, deliberation summary/review | `SLM_API_URL`, `SLM_API_KEY`, `INTEGRATION_TIMEOUT_SEC` (`DELIBERATION_*_API_URL` to override per endpoint) |
| Chat intent (SLM) | Conversation intent classification (`/api/chats/`) | `SLM_SERVICE_URL` |
| AWS | S3 file storage, SES email | `AWS_REGION`, `AWS_S3_BUCKET_NAME` |
| Firebase | FCM push | `FCM_*` |
| Kakao Map | Address search, coordinate conversion | `KAKAO_MAP_*` |
| Google Vision | OCR for space/talent verification documents | `GOOGLE_VISION_API_*`, `*_OCR_ENABLED` |
| Social login | Kakao, Naver, Google, Apple | `KAKAO_OAUTH_*`, `NAVER_OAUTH_*`, `GOOGLE_OAUTH_*`, `APPLE_OAUTH_*` |

## Directory structure

```
app/
  main.py          FastAPI app, middleware and exception handling, app links (/open, /.well-known)
  config/          environment (base_config), brand settings (brand), DB engine (db)
  middlewares/     auth, request logging
  routes/          API endpoints (grouped under /api in api.py)
  services/        domain logic and integration clients
  models/          SQLAlchemy models
  schemas/         request/response Pydantic schemas
  workers/         background workers
  static/          QR check-in landing page
  utils/ i18n/ constants/ assets/
alembic/           DB migrations (including fresh-DB install)
tests/             tests
openapi.json       OpenAPI spec (per-area specs in openapi/)
docs/              feature flow and integration docs, deployment guide in docs/whitelabel/
Dockerfile         API server image (port 80, /health_check)
```

## Running

Requirements: Python 3.11+ (Docker image uses 3.13), [uv](https://github.com/astral-sh/uv), PostgreSQL

```bash
# Install dependencies
uv sync

# Environment (see docs/whitelabel/README.md for each value)
cp docs/whitelabel/partner.env.example .env

# Install schema and seed data on an empty DB
uv run alembic upgrade head

# API server
uv run python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# Workers
uv run python -m app.workers.continuous_service_worker
```

Docker:

```bash
docker build -t ptc-api .
docker run --env-file .env -p 8000:80 ptc-api
```

With `WHITELABEL_DISTRIBUTION=true`, the API server refuses to start if required settings are missing or default secrets are used.

## Development

```bash
# Tests
uv run python -m unittest discover tests

# Lint
ruff check .

# Create a migration
uv run alembic revision --autogenerate -m "message"
```
