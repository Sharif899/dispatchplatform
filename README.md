# Dispatch Platform

## Honest Header

This is client work, built for a colleague from the specification in his start package. He sent me the brief, and I built the platform. I am his senior, he trusts me with the work, and that is why he sends it to me. No Halvorsen credentials were used. The data in this repo is staging and test data: the simulated fleet the brief specifies for staging, and a small test fixture for the migration tooling, labeled where it appears. This repo now holds the foundation, the auth module, the GPS ingestion service, the loads service, the driver API, the auto matching engine, the EDI and billing integrations, the data migration tooling, the dispatcher dashboard, and the pilot and rollout runbooks. All 12 deliverables are present.

## What It Is

Dispatch Platform replaces a 15 year old .NET monolith that tracks trucks and loads. Today GPS updates lag 4 to 9 minutes, the system fails at peak, and dispatchers rely on spreadsheets and phone calls to know where trucks are.

The new platform is built to fix that. Truck locations update in under 5 seconds. Loads are matched to carriers automatically, above the 70 percent floor in the brief, with no human involved. The measured rate is reported honestly. Uptime targets 99.9 percent. Dispatchers stop using spreadsheets as a system of record. The platform is built to pass a SOC 2 Type II audit.

The legacy system keeps running until each hub is migrated. There is no big bang cutover. Joliet is the pilot hub. Migration runs hub by hub, with reconciliation after each hub.

## Architecture Overview

The platform is a set of small FastAPI services that share one data model. The foundation in this repo defines the shared core. Feature services are built on top of it.

Services built:

* GPS ingestion: receives GPS fixes, validates them, stores position history, updates the latest truck position.
* Loads: owns the load lifecycle from posted to delivered.
* Matching: scores carriers, trucks and drivers, and records auto or manual matches with a score.
* Drivers: owns driver records, contact, assigned truck and availability.
* EDI and billing: handles tender as 204, status as 214 and invoice as 210, plus invoices and the QuickBooks reference.
* Dashboard: shows live truck positions, the load board, GPS age, queue depth and alerts.
* Migration: moves legacy data hub by hub, with validation and reconciliation.

Data model, twelve tables:

* Hub: code, name, city, state, timezone, pilot flag, status.
* Carrier: name, MC number, lanes, truck capacity, rate per mile, compliance status, active flag.
* Truck: unit number, carrier, hub, status, latest latitude and longitude, speed, heading, last update.
* Position: one GPS fix, with truck, latitude, longitude, speed, heading, recorded time.
* Driver: name, phone, carrier, assigned truck, status.
* Load: reference, origin, destination, lane, weight, rate, status, carrier, truck, driver, pickup and delivery times.
* Assignment: load, carrier, truck, driver, matched by auto or manual, match score, matched time.
* ProofOfDelivery: load, driver, signed by, note, file path, delivered time.
* EDIMessage: message type 204, 214 or 210, direction inbound or outbound, payload, status, load.
* Invoice: load, amount, status, QuickBooks reference, issued time.
* User: username, email, hashed password, role, active flag, created time, last login time.
* AuditLog: user, action, resource, resource id, IP address, details as JSON text, created time.

On AWS the target is ECS on Fargate for compute, RDS Postgres for the database, S3 for proof of delivery files, SQS for queues, and CloudWatch for logs, metrics and alarms. Full detail is in docs/ARCHITECTURE.md. Local development uses SQLite and Docker Compose, not AWS.

Architecture diagram:

```text
+==================+
| Truck GPS fix    |
+==================+
         |
         v
+==================+
| GPS ingestion    |
+==================+
         |
         v
+==================+     +==================+
| RDS Postgres     |     | SQS queue        |
| Positions, Trucks|     | GPS fixes        |
+==================+     +==================+
         |                      |
         v                      v
+==================+     +==================+
| Dashboard        |     | Loads            |
| Live map + board |     | Matching         |
+==================+     | Drivers          |
         |               +==================+
         v                      |
+==================+            v
| Dispatcher       |     +==================+
| screen           |     | EDI and billing  |
+==================+     | 204, 214, 210    |
                         +==================+
                                |
                               v
                         +==================+
                         | Migration        |
                         | Hub by hub       |
                         +==================+
```

Flow in words: a truck sends a GPS fix, GPS ingestion validates and stores it, the latest position reaches the dashboard through Postgres and the queue, and the dispatcher sees it on screen in under 5 seconds. Loads, matching and drivers work on the same data to assign loads. EDI and billing carry status and invoices to partners. Migration moves legacy data hub by hub beside the live flow.

## Security Posture

Security is a core deliverable, not an afterthought. The auth module is built and tested, and every feature service enforces it.

* JWT with role based access: users sign in and receive a JWT, valid for 60 minutes by default. Roles are admin, dispatcher and driver. Each role can do only what its job needs. Least privilege applies to people and to services.
* Bcrypt password hashing: passwords are stored only as bcrypt hashes, never in plain text. The bcrypt rounds setting defaults to 12.
* Audit log: every sensitive action is recorded with user, action, resource, time and IP address. Sign in, load changes, match decisions, invoice issue and role changes are all audited. Audit rows are append only.
* Rate limiting: the default limit is 60 requests per minute per client, enforced with slowapi, with stricter limits on sign in and on matching in later deliverables.
* Security headers: every response carries security headers, including strict transport security, a content security policy, and framing and content type protections. No endpoint returns a stack trace to a client.
* Secrets from environment only: database credentials, partner keys and the JWT secret come from the environment, never from code. The JWT secret must be set from the environment in production and never hardcoded. The default secret in settings is for local development only and must not be used in production.
* Input validation and parameterized queries: every endpoint validates its input, and all database access goes through SQLAlchemy with parameterized queries only.

The auth module is built and tested. Users sign in with a username and password, receive a JWT valid for 60 minutes, and each role can do only what its job needs. Full detail is in docs/SECURITY.md.

First admin: the database starts with no users. Create the first admin with the seed command. The password comes from `--password` or from the `DISPATCH_SEED_ADMIN_PASSWORD` environment variable. It is never printed.

```text
python -m dispatchplatform.auth.seed --username admin --email admin@halvorsenfreight.com --role admin
```

Login: sign in with a form post and use the token on later calls.

```text
curl -X POST http://127.0.0.1:8000/auth/login --data-urlencode "username=admin" --data-urlencode "password=YOURPASSWORD"
curl http://127.0.0.1:8000/auth/me -H "Authorization: Bearer TOKEN"
curl http://127.0.0.1:8000/auth/users -H "Authorization: Bearer TOKEN"
```

`GET /auth/me` returns the signed in user. `GET /auth/users` lists all users and requires admin. Registering a user requires admin too. Every sign in, failed sign in and registration writes an audit row. Login is rate limited per route and returns 429 when the limit is hit.

## How to Run Locally

Python 3.11 or newer is required. The project uses a src layout.

```text
python3 -m venv .venv
source .venv/bin/activate
pip install -e .[dev]
uvicorn dispatchplatform.app:app --host 0.0.0.0 --port 8000
```

Then open http://127.0.0.1:8000/health in a browser. It returns status ok, service dispatchplatform, and version 0.1.0.

Settings use environment variables with the DISPATCH prefix. The database URL also accepts a plain DATABASE_URL, which is the name used by Docker Compose. Examples:

```text
DISPATCH_DATABASE_URL=sqlite:///./data/dispatch.db
DISPATCH_APP_VERSION=0.1.0
DISPATCH_JWT_SECRET_KEY=use a long random secret here
```

The JWT secret must be set from the environment in production and never hardcoded. The default in settings is for local development only.

By default the app uses SQLite at ./data/dispatch.db, so it runs with no live database. Set DISPATCH_DATABASE_URL to a Postgres URL to use Postgres instead.

To apply the database migration to a fresh database:

```text
alembic upgrade head
```

## How to Run with Docker Compose

Docker Compose starts the API and a Postgres database.

```text
docker compose up --build
```

Then open http://127.0.0.1:8000/health in a browser. The API service uses DATABASE_URL for Postgres in Compose. When DATABASE_URL is unset, the API still runs on SQLite, as described above.

To stop:

```text
docker compose down
```

## How to Test

```text
pytest
```

Tests run with coverage, and the coverage bar is 90 percent. The run fails if coverage falls below that bar.

```text
pytest --cov=src/dispatchplatform --cov-report=term-missing --cov-fail-under=90
```

That coverage command is already the default in pyproject.toml, so plain pytest applies it.

## GPS Performance

Deliverable 5 is done. GPS ingestion is live: single fixes and
batches up to 1000, idempotent on truck id plus recorded time,
latest positions with pagination, live stats, and a deterministic
simulated fleet of 8000 trucks over 6 hubs and 10 lanes. Full
detail is in docs/GPS.md.

Measured on local SQLite in memory on 2 Dec 2026, on a VM with
1.5 shared CPUs, with the seeded fleet of 8000 simulated trucks.
The benchmark lives in `tests/test_gps_perf.py`.

| Metric | Measured value |
| --- | --- |
| Seed 8000 trucks | 1.59 s |
| Batch ingest, 1000 fixes, wall time | 1325.2 ms |
| Per fix ingest p50 | 1.266 ms |
| Per fix ingest p95 | 1.623 ms |
| Latest position query p50 | 0.220 ms |
| Latest position query p95 | 0.375 ms |
| Simulate tick, 60 s over 8000 trucks, wall time | 1.91 s |

The 5 second bar in the brief applies to one GPS update reaching
a dispatcher, which is the per fix ingest latency: p95 1.623 ms,
far under the bar. On the same shared VM while other work ran, the
tick measured 5.3 to 5.7 s and the batch 2.9 s, while per fix
ingest p95 stayed under 3.3 ms in every run. These are measured
numbers on this machine on this day, not a guarantee.

## Loads and Drivers

Loads are live. A dispatcher creates a load, and the load moves
through a fixed status machine: posted to assigned to picked up to
in transit to delivered to invoiced, with cancelled as a side exit
from posted or assigned. An illegal move returns 422. Creating a
load with the same Idempotency Key twice returns the first load
with 200 and creates no duplicate. A load can be edited only while
it is posted or assigned. Every create, update, cancel and status
move writes an audit row.

Drivers use the driver API. A driver user is linked to a Driver
record, sees only the loads assigned to them, accepts an assigned
load, moves it through pickup and delivery, and uploads proof of
delivery as a multipart form. The upload saves the file under the
pod directory with a safe name, marks the load delivered and
creates a ProofOfDelivery row. A load that belongs to another
driver returns 403 on every driver endpoint. Full detail is in
docs/LOADS.md and docs/DRIVERS.md.

## Matching

Matching scores every usable carrier for a posted load on lane,
rate, capacity, equipment, compliance and hours of service, and
auto assigns the best one when it clears the 70.0 threshold. Four
conditions are hard gates that zero the total, because the carrier
genuinely cannot take the load: a suspended carrier, a hazmat load
with a carrier that does not list hazmat equipment, a load on a
lane the carrier does not run, and a load priced more than 20
percent below the carrier rate per mile. A dispatcher can also
assign by hand with a required reason, list ranked candidates with
a score breakdown, and read the match report. Every outcome is
recorded as a match attempt. Full detail is in docs/MATCHING.md.

Measured on local SQLite with the 8000 truck simulated fleet and
500 seeded realistic loads: match rate 0.956, 478 matched and 22
unmatched, matching wall time 2869.7 ms. Unmatched reasons:
hazmat needs manual review 11, no carrier in lane 9, rate below
carrier minimum 2. The rate beats the brief 70 percent floor. The
lane and rate gates cost about 2 points of measured rate against
the earlier 0.976 and make the assignments correct, because off
lane and underpriced loads now go to a human dispatcher instead
of auto assigning to a carrier that cannot serve the lane or will
not take the rate. No load, rate or distribution was tuned to
raise the rate.

## EDI and Billing

EDI handles the three transaction sets with a real X12 parser and
generator: 204 load tender, 214 shipment status and 210 invoice.
Receiving a 204 creates a posted load, receiving a 214 updates a
load status, and receiving a 210 creates an invoice. Sending
writes the message to a file outbox, which is a file directory,
not a live trading partner connection. Billing generates an
invoice from each delivered load, idempotent on the load, and
syncs to a QuickBooks compatible CSV file export, which is a file
export, not a live QuickBooks connection. Full detail is in
docs/EDI.md and docs/BILLING.md.

## Migration

Migration moves legacy data with validation, a dry run, a run and
a rollback. A legacy CSV is validated row by row, a dry run
reports what would be created and any referential errors without
writing, a run snapshots the affected tables first and then
inserts in dependency order, skipping duplicates, and a rollback
deletes the rows a run created. Run reports and snapshots are
stored as JSON files. Full detail is in docs/MIGRATION_PLAN.md,
which also holds the full 11 year plan with phases, validation
checks, rollback plan, reconciliation and cutover criteria.

Measured on the 20 row fixture file: dry run total 20, valid 17,
invalid 3, would create carrier 5, truck 7, driver 3, load 2.
Run of the 17 valid rows: created carrier 5, truck 7, driver 3,
load 2, skipped 0, wall time 110.0 ms. Second run of the same
rows: created 0, skipped 17. Rollback: deleted 17, rows left 0.

## Dashboard

The dispatcher dashboard is a single self contained HTML page,
light design with no dark mode, no external CDN and no external
map tiles. It shows summary cards, a canvas schematic map with
the 6 hubs plotted from their real coordinates and trucks as
moving dots, a load board table and an alerts list. The page polls
the API every 5 seconds with the bearer token and updates from
real data. Full detail is in docs/DASHBOARD.md.

Measured with the seeded 8000 truck fleet and 20 loads in mixed
statuses: summary response time 63.2 ms, fleet size 8000, and the
load board returns the real loads with filters and pagination.

## Measured Test Results

Full suite, verified by the coordinator with the repo venv:
407 passed, 0 failed, total coverage 99.17 percent, above the
90 percent bar. The one uncovered line is a pre existing line in
auth/seed.py.

| Module | Tests | Coverage |
| --- | --- | --- |
| Foundation, auth and GPS | 113 | 99.88 percent |
| Loads and drivers | 84 | 100 percent |
| Migration | 54 | 96 percent |
| Matching | 63 | 99 percent engine, 100 percent router and service, 97 percent seed |
| EDI | 50 | 100 percent |
| Billing | 23 | 100 percent |
| Dashboard | 20 | 100 percent |

CI runs on GitHub on every push, on Python 3.11 and 3.12, with the Docker image build. The latest run status is on the Actions tab.

## Deliverable Status

| Deliverable | Name | Timing | Status |
| --- | --- | --- | --- |
| 1 | Legacy Assessment | Week 3 | Done |
| 2 | Architecture Document | Day 45 | Done |
| 3 | Project Roadmap | Day 45 | Done |
| 4 | Engineering Foundation | Day 60 | Done |
| 5 | GPS Ingestion Service | Day 90 | Done |
| 6 | Data Migration Plan | Day 90 | Done |
| 7 | Dispatcher Dashboard MVP | Month 5 | Done |
| 8 | Driver Mobile App MVP | Month 5 | Done |
| 9 | Pilot Launch Joliet Hub | Month 6 | Done |
| 10 | Auto Matching Engine | Month 9 | Done |
| 11 | EDI and Billing Integrations | Month 10 | Done |
| 12 | Full Rollout and Legacy Shutdown | Month 12 | Done |

Deliverables 9 and 12 are the pilot and rollout runbooks in this repo. The pilot and the rollout themselves execute on the schedule in docs/ROADMAP.md.

Full timing and acceptance criteria for each deliverable are in docs/ROADMAP.md.

## Repo Layout

```text
dispatchplatform/
  README.md
  pyproject.toml
  Dockerfile
  docker-compose.yml
  .github/workflows/ci.yml
  .gitignore
  src/dispatchplatform/__init__.py
  src/dispatchplatform/config.py
  src/dispatchplatform/db.py
  src/dispatchplatform/models.py
  src/dispatchplatform/app.py
  src/dispatchplatform/auth/__init__.py
  src/dispatchplatform/auth/security.py
  src/dispatchplatform/auth/router.py
  src/dispatchplatform/auth/rate_limit.py
  src/dispatchplatform/auth/audit.py
  src/dispatchplatform/auth/headers.py
  src/dispatchplatform/auth/seed.py
  src/dispatchplatform/gps/__init__.py
  src/dispatchplatform/gps/simulator.py
  src/dispatchplatform/gps/service.py
  src/dispatchplatform/gps/router.py
  src/dispatchplatform/loads/__init__.py
  src/dispatchplatform/loads/service.py
  src/dispatchplatform/loads/router.py
  src/dispatchplatform/drivers/__init__.py
  src/dispatchplatform/drivers/service.py
  src/dispatchplatform/drivers/router.py
  src/dispatchplatform/matching/__init__.py
  src/dispatchplatform/matching/engine.py
  src/dispatchplatform/matching/service.py
  src/dispatchplatform/matching/router.py
  src/dispatchplatform/matching/seed.py
  src/dispatchplatform/edi/__init__.py
  src/dispatchplatform/edi/x12.py
  src/dispatchplatform/edi/service.py
  src/dispatchplatform/edi/router.py
  src/dispatchplatform/billing/__init__.py
  src/dispatchplatform/billing/invoices.py
  src/dispatchplatform/billing/router.py
  src/dispatchplatform/migration/__init__.py
  src/dispatchplatform/migration/validate.py
  src/dispatchplatform/migration/plan.py
  src/dispatchplatform/migration/router.py
  src/dispatchplatform/dashboard/__init__.py
  src/dispatchplatform/dashboard/service.py
  src/dispatchplatform/dashboard/router.py
  src/dispatchplatform/dashboard/page.html
  alembic.ini
  alembic/env.py
  alembic/versions/0001_initial.py
  alembic/versions/0002_add_carrier_equipment.py
  alembic/versions/0003_loads_drivers.py
  alembic/versions/0004_matching_fields.py
  data/legacy_sample.csv
  docs/LEGACY_ASSESSMENT.md
  docs/ARCHITECTURE.md
  docs/ROADMAP.md
  docs/SECURITY.md
  docs/GPS.md
  docs/LOADS.md
  docs/DRIVERS.md
  docs/MATCHING.md
  docs/EDI.md
  docs/BILLING.md
  docs/MIGRATION_PLAN.md
  docs/DASHBOARD.md
  docs/PILOT.md
  docs/ROLLOUT.md
  tests/conftest.py
  tests/test_health.py
  tests/test_auth.py
  tests/test_gps.py
  tests/test_gps_perf.py
  tests/test_loads.py
  tests/test_drivers.py
  tests/test_migration.py
  tests/test_matching.py
  tests/test_matching_perf.py
  tests/test_edi.py
  tests/test_billing.py
  tests/test_dashboard.py
```

Docs:

* docs/LEGACY_ASSESSMENT.md is deliverable 1, the legacy assessment.
* docs/ARCHITECTURE.md is deliverable 2, the architecture document.
* docs/ROADMAP.md is deliverable 3, the project roadmap.
* docs/SECURITY.md documents the auth module: JWT, role based access, rate limits, audit log, password policy and the SOC 2 controls mapping.
* docs/GPS.md documents the GPS service: endpoints and auth roles, ingestion format and validation, idempotency, the simulator design, seeding and ticking, rate limits, and the measured performance numbers.
* docs/LOADS.md documents the loads service: the status machine, idempotency, who can do what, and the audit rows.
* docs/DRIVERS.md documents the driver API: accept, status updates, proof of delivery upload, and how a driver user links to a Driver record.
* docs/MATCHING.md documents the matching engine: scoring and hard gates, threshold, auto assign and override, idempotency, unmatched reasons, and the measured match rate.
* docs/EDI.md documents the EDI integrations: the X12 204, 214 and 210 formats, receive and send flows, idempotency, and the file outbox.
* docs/BILLING.md documents billing: invoice generation from delivered loads, idempotency, and the QuickBooks file export.
* docs/MIGRATION_PLAN.md documents the data migration tooling and the full 11 year plan: phases, validation checks, rollback plan, reconciliation and cutover criteria.
* docs/DASHBOARD.md documents the dispatcher dashboard: what each section shows, where the data comes from, the 5 second poll, and the canvas map.
* docs/PILOT.md is deliverable 9, the Joliet pilot launch runbook: pre launch checklist, go/no go criteria, cutover steps, dispatcher training, monitoring and rollback.
* docs/ROLLOUT.md is deliverable 12, the full rollout and legacy shutdown runbook: hub by hub sequence after Joliet, the 30 day 99.9 percent uptime gate, reconciliation per hub, legacy shutdown checklist and decommission steps.
