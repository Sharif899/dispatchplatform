# Roadmap

## Purpose

This roadmap lists the 12 deliverables for the dispatch and fleet tracking platform, in order, with timing and acceptance criteria. It is the third deliverable. Deliverables 1 to 4 are the foundation in this repo. Deliverables 5 to 12 build the feature services on top of it. The roadmap is the scope control for the project: work arrives in this order, and new scope waits or replaces agreed work in writing.

## Security Workstream

Security runs through the whole build, not as a single deliverable. It starts in the engineering foundation and continues in every deliverable after it.

* Auth and RBAC: JWT authentication with roles admin, dispatcher and driver, least privilege for people and for services, and bcrypt password hashing. The auth module is built and tested, with JWT, RBAC, rate limiting, audit log and security headers; see docs/SECURITY.md. The foundation holds the User table, the JWT settings, and the PyJWT, bcrypt and slowapi dependencies it runs on.
* Audit log: every sensitive action is recorded in the AuditLog table with user, action, resource, time and IP address. Each deliverable that adds a sensitive action must also add its audit record in the same deliverable.
* Rate limiting: the default limit is 60 requests per minute per client, enforced with slowapi, with stricter limits on sign in and on matching in later deliverables.
* Security headers: every response carries the security headers defined in the architecture document, and no endpoint returns a stack trace to a client.
* Input validation and parameterized queries: every endpoint validates its input with Pydantic models, and all database access goes through SQLAlchemy with parameterized queries only.
* Secrets from environment only: the JWT secret, database credentials and partner keys come from the environment, never from code. The JWT secret must be set from the environment in production and never hardcoded.

Security acceptance for each deliverable: the new endpoints in that deliverable require a valid JWT, enforce the role for the caller, write audit rows for sensitive actions, apply rate limiting, and pass the security review for that deliverable before it is marked done.

## Quality Bar

The quality bar applies to every deliverable, and it rises with the foundation.

* Test coverage stays at or above 90 percent, enforced by pytest and by CI on Python 3.11 and 3.12.
* Documentation for every service: each service ships with a doc that states what it does, its endpoints, its data, its failure modes and its limits.
* Idempotency where it matters: GPS ingestion, EDI send, invoice issue and matching accept a retry without creating a duplicate position, message, invoice or assignment. A repeated request with the same key returns the original result.
* Real performance numbers in the README: every performance claim in the README is a measured number from a real run, with the fleet size, the load, and the result stated. GPS age, matching time and uptime are measured, not estimated.

## Deliverable 1: Legacy Assessment

Timing: Week 3

What it is: a written assessment of the 15 year old .NET monolith, the three failed rebuilds, the main risks, and what to keep or drop. See docs/LEGACY_ASSESSMENT.md in this repo.

Acceptance criteria:

* The assessment names the GPS lag of 4 to 9 minutes, the peak outages, and the spreadsheet workarounds, with the effect on dispatchers stated plainly.
* Each of the three failed rebuilds is explained, with the lesson that answers it in this build.
* Risks are listed with a mitigation for each.
* What to keep and what to drop are listed separately, so the migration team knows what to carry forward and what to leave behind.

Status: done, in this repo.

## Deliverable 2: Architecture Document

Timing: Day 45

What it is: the architecture for the new platform, covering services, data model, API surface, request flow, AWS mapping, security and SOC 2 notes, and the no big bang cutover strategy. See docs/ARCHITECTURE.md in this repo.

Acceptance criteria:

* Services are named and each one owns a clear part of the work.
* The data model is defined and shared by every service.
* The request flow from truck GPS fix to dispatcher dashboard is described step by step, with the under 5 seconds target stated.
* AWS services are named for compute, database, storage, queues and observability.
* Security controls cover authentication, audit log, encryption and least privilege.
* Security sections cover JWT auth and RBAC, audit logging, rate limiting, security headers, input validation, parameterized queries, secrets from environment only, and SOC 2 aligned controls, with an architecture diagram.
* The cutover strategy is hub by hub, with the legacy system running alongside until each hub migrates.

Status: done, in this repo.

## Deliverable 3: Project Roadmap

Timing: Day 45

What it is: this document. The 12 deliverables in order, with timing and acceptance criteria for each.

Acceptance criteria:

* All 12 deliverables are listed in order with timing.
* Each deliverable has acceptance criteria that can be checked, not just a title.
* The roadmap states the success measures: GPS under 5 seconds, auto matching above the 70 percent floor in the brief, 99.9 percent uptime, no spreadsheets as a system of record, and a SOC 2 Type II pass.
* The roadmap states the constraints: legacy runs until each hub migrates, budget 1.4M dollars in year one, cloud AWS.

Status: done, in this repo.

## Deliverable 4: Engineering Foundation

Timing: Day 60

What it is: the runnable foundation in this repo. FastAPI app, SQLAlchemy models and Alembic migration, settings, Docker and Docker Compose, GitHub Actions CI, and tests.

Acceptance criteria:

* The app starts locally and in Docker, and GET /health returns status ok.
* All twelve tables are defined in models and created by the Alembic migration on a fresh database.
* Tests pass and coverage stays at or above 90 percent.
* CI runs tests on Python 3.11 and 3.12 and builds the Docker image.
* The foundation holds the User and AuditLog tables, JWT settings, and the PyJWT, bcrypt and slowapi dependencies. The auth module is built and tested on top of it; see docs/SECURITY.md.
* The JWT secret must be set from the environment in production and never hardcoded. The default in settings is for local development only.
* Documentation for every service starts here: the architecture document, this roadmap, the legacy assessment and the README all describe the foundation as built, with real test counts and real migration results.
* No feature service is built here. GPS ingestion, loads, matching, drivers, EDI, billing, migration tooling and the dashboard arrive in later deliverables.

Status: done, in this repo.

## Deliverable 5: GPS Ingestion Service

Timing: Day 90

What it is: the service that receives GPS fixes from trucks, validates them, stores position history, updates the latest truck position, and publishes fixes to a queue for the dashboard.

Acceptance criteria:

* A fix reaches the dispatcher screen in under 5 seconds at full fleet size.
* Invalid fixes are rejected with a reason and counted, never silently dropped.
* Position history is kept, and the latest position for a truck is always the newest valid fix.
* Simulated GPS data used in testing is labelled as simulated.
* The service is load tested at 8000 trucks reporting at once, plus margin, before pilot.
* Security: GPS ingestion requires a valid JWT, applies rate limiting, validates every fix, and logs rejected fixes with a reason.

Status: done, in this repo.

## Deliverable 6: Data Migration Plan

Timing: Day 90

What it is: the plan and the tooling to move legacy data hub by hub, with validation and reconciliation after each hub.

Acceptance criteria:

* The plan lists every legacy source, its owner, its quality issues, and its mapping to the new model.
* Migration tooling validates every record and reports rejects with reasons.
* After each hub, counts and totals reconcile between legacy and new, and the legacy record stays the source of truth until reconciliation passes.
* Rollback for a hub is a return to the legacy path for that hub alone.
* Security: migration tooling requires the admin role, writes audit rows for every hub migration, and never logs a secret.

Status: done, in this repo.

## Deliverable 7: Dispatcher Dashboard MVP

Timing: Month 5

What it is: the first dispatcher dashboard, showing live truck positions, the load board, GPS age, queue depth and alerts, for the pilot hub.

Acceptance criteria:

* A dispatcher can see every truck in the hub, its position, its status and the age of its last fix, without calling the driver.
* The load board shows loads by status, with carrier, truck and driver where assigned.
* GPS age, queue depth and service health are visible on the dashboard, so a problem is seen before a phone call reports it.
* Dispatchers in the pilot hub agree the dashboard can replace their sheets for the loads it covers.
* Security: the dashboard requires the dispatcher or admin role, shows only the hubs the caller may see, and logs sign in and load changes.

Status: done, in this repo.

## Deliverable 8: Driver Mobile App MVP

Timing: Month 5

What it is: the first driver mobile app, covering assigned load, navigation to pickup and delivery, status updates, and proof of delivery capture.

Acceptance criteria:

* A driver can see the assigned load, origin, destination and times, without a phone call.
* A driver can update status and capture proof of delivery with a signed name, a note and a file.
* The app works with a poor signal and syncs when the signal returns, without losing a status update or a proof record.
* Proof captured in the app reaches billing without rekeying.
* Security: the driver app signs in with JWT as the driver role, can see only the assigned load, and captures proof only for that load.

Status: done, in this repo.

## Deliverable 9: Pilot Launch, Joliet Hub

Timing: Month 6

What it is: the live pilot at Joliet, with the new GPS path, dashboard, driver app, loads and matching running for that hub, while other hubs stay on the legacy system. See docs/PILOT.md in this repo for the runbook.

Acceptance criteria:

* Joliet trucks report GPS in under 5 seconds, measured over a full week, not a single test.
* Joliet dispatchers run the hub on the new dashboard for a full week without returning to sheets as a system of record.
* Counts and totals for Joliet reconcile between legacy and new.
* The pilot criteria are signed off in writing by the Joliet dispatchers and the architecture owner before any other hub migrates.
* Security: the pilot runs with auth, RBAC, audit log and rate limiting on, and a security review of the pilot hub passes before any other hub migrates.

Status: runbook done, in this repo; pilot executes Month 6.

## Deliverable 10: Auto Matching Engine

Timing: Month 9

What it is: the matching engine that scores carriers, trucks and drivers for a posted load and assigns the best match automatically when it passes the auto threshold.

Acceptance criteria:

* The engine beats the brief's 70 percent floor. The measured auto match rate on simulated data is reported honestly, whatever it is.
* The matcher scores each carrier and load pair on lane, rate, capacity, equipment, compliance and hours of service, and auto assigns when the score clears the threshold.
* Simulated carrier coverage is designed realistically, not to force a high rate. The remaining unmatched loads are genuinely hard ones (no carrier in the lane, capacity full, special equipment, hazmat needing manual review) and each one records its reason so a dispatcher can see why.
* Every match records matched by auto or manual, the match score, and the reason, so accuracy can be measured.
* A match below the threshold is shown to a dispatcher for review, never assigned silently.
* A bad auto match can be traced to the score and the inputs that produced it, and the threshold can be changed without a code deploy.
* Security: matching endpoints require the dispatcher or admin role, auto matches are recorded in the audit log, and a manual override requires a reason that is logged.

Status: done, in this repo.

## Deliverable 11: EDI and Billing Integrations

Timing: Month 10

What it is: EDI handling for tender as 204, status as 214 and invoice as 210, plus billing, invoices and the QuickBooks link.

Acceptance criteria:

* Tender, status and invoice messages flow by EDI without manual rekeying.
* A delivered load produces an invoice with the correct amount, and the QuickBooks reference is recorded.
* A failed EDI message is retried, and after retries it lands in a dead letter queue with its reason, visible to support.
* Billing for a pilot hub reconciles to the loads delivered in that hub, with no unexplained difference.
* Security: EDI and billing endpoints require the correct role, invoice issue is idempotent, and every invoice issue and EDI send is written to the audit log.

Status: done, in this repo.

## Deliverable 12: Full Rollout and Legacy Shutdown

Timing: Month 12

What it is: hub by hub rollout to every remaining hub, then shutdown of the legacy system once the last hub has migrated. See docs/ROLLOUT.md in this repo for the runbook.

Acceptance criteria:

* Every hub has migrated, reconciled, and met its pilot criteria in writing.
* GPS under 5 seconds, auto matching above the 70 percent floor in the brief, and 99.9 percent uptime are measured across the full network, not just the pilot.
* Dispatchers in every hub have stopped using spreadsheets as a system of record.
* The platform passes a SOC 2 Type II audit.
* The legacy system is switched off only after the business agrees in writing that the new platform is the system of record, with a tested rollback plan held until shutdown is complete.
* Security: full rollout passes the SOC 2 Type II audit, with access logging, least privilege, encryption in transit, and the audit log reviewed as part of the audit evidence.

Status: runbook done, in this repo; rollout executes Month 12.

## Success Measures

The project is judged by these measures, taken from the specification:

* Truck locations update in under 5 seconds.
* Loads matched to carriers automatically, above the 70 percent floor in the brief, with no human involved. The measured rate is reported honestly.
* Uptime 99.9 percent.
* Dispatchers stop using spreadsheets.
* The platform passes a SOC 2 Type II audit.
* Budget 1.4M dollars in year one, on AWS.
* No big bang cutover. The legacy system keeps running until each hub is migrated.
