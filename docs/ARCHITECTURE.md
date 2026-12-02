# Architecture

## Purpose

This document describes how the dispatch and fleet tracking platform is built, how data flows through it, where it runs on AWS, and how it replaces the legacy monolith without a big bang cutover. It is the second deliverable. The foundation in this repo implements the shared core described here. Feature services arrive in later deliverables and follow this document.

## Goals

* Truck locations update in under 5 seconds from GPS fix to dispatcher screen.
* Loads are matched to carriers automatically, above the 70 percent floor in the brief, with no human involved.
* The platform stays up 99.9 percent of the time.
* Dispatchers stop using spreadsheets as a system of record.
* The platform passes a SOC 2 Type II audit.
* The legacy system keeps running until each hub is migrated. There is no single cutover day for the whole network.

## Services

The platform is a set of small services that share one data model and one API style. Each service owns its own work and can scale and fail on its own.

* GPS ingestion. Receives GPS fixes from trucks, validates them, stores the position history, and updates the latest known position for each truck. This service must handle the full fleet reporting at once, so it is kept fast and simple. It does no matching and no billing.
* Loads. Owns the load lifecycle from posted to delivered, including origin, destination, lane, weight, rate, pickup and delivery times, and assignment to a carrier, truck and driver.
* Matching. Scores carriers, trucks and drivers for a posted load on lane, rate, capacity, equipment, compliance and hours of service, and produces an assignment, either automatically or for dispatcher review. It records who matched the load, auto or manual, and the match score, so accuracy can be measured. Unmatched loads record the reason, so a dispatcher can see why.
* Drivers. Owns driver records, phone contact, assigned truck and availability status, and the link between a driver and a carrier.
* EDI and billing. Receives and sends EDI messages, tender as 204, status as 214 and invoice as 210, and owns invoices, amounts, status and the QuickBooks reference for each invoice.
* Dashboard. Serves the dispatcher view: live truck positions, load status, GPS age, queue depth and alerts. It reads from fast read models and never blocks on ingestion or matching.
* Migration. Owns the tooling that reads legacy data, validates it, loads it hub by hub, and reconciles counts and totals after each hub. It never writes directly to the new tables except through the same validation that the live services use.

## Architecture Diagram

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

## Data Model Summary

The foundation defines twelve tables. They are the shared model for every service.

* Hub: code, name, city, state, timezone, pilot flag, status. Joliet is the pilot hub.
* Carrier: name, MC number, lanes as a JSON list of lane strings, truck capacity, rate per mile, compliance status, active flag.
* Truck: unit number, carrier, hub, status, latest latitude and longitude, speed, heading, last update time.
* Position: one GPS fix, with truck, latitude, longitude, speed, heading and recorded time. Positions are the history. Truck holds only the latest fix.
* Driver: name, phone, carrier, assigned truck, status.
* Load: reference, origin, destination, lane, weight in pounds, rate in dollars, status, carrier, truck, driver, pickup and delivery times, created time.
* Assignment: load, carrier, truck, driver, matched by auto or manual, match score, matched time.
* ProofOfDelivery: load, driver, signed by, note, file path, delivered time.
* EDIMessage: message type 204, 214 or 210, direction inbound or outbound, payload, status, load, created time.
* Invoice: load, amount in dollars, status, QuickBooks reference, issued time.
* User: username, email, hashed password, role, active flag, created time, last login time. Passwords are stored only as bcrypt hashes, never in plain text.
* AuditLog: user, action, resource, resource id, IP address, details as JSON text, created time. System actions have no user, so the user field is empty for those rows.

Rules that every service must respect:

* A load reference is unique. A truck unit number is unique. A carrier MC number is unique. A hub code is unique.
* A position never rewrites history. A new fix adds a row and updates only the latest fields on the truck.
* An assignment is a record, not an overwrite. A load that is rematched keeps its earlier assignment rows.
* Money is stored with the load and the invoice together, so billing can always be traced back to the load that earned it.
* Proof of delivery is linked to a load and a driver, and a signed name is required.

## API Surface

The platform exposes one HTTP API built with FastAPI. The foundation ships only the health endpoint. Feature endpoints arrive with their services, and they follow these rules.

* Base path is versioned, so a later change does not break a client that depends on the current shape.
* Every endpoint returns JSON and uses standard status codes. A missing route returns 404.
* Health is GET /health and returns status ok, the service name dispatchplatform, and the app version. Load balancers and monitors use it.
* GPS ingestion accepts a batch of fixes, validates each fix, and returns the count accepted and the count rejected, with a reason for each rejection. It never accepts a fix without a truck, a latitude, a longitude and a recorded time.
* Loads endpoints cover create, read, update status, list by lane and status, and assign. A load cannot be assigned to a carrier that is inactive or non compliant without an explicit manual override that is logged.
* Matching endpoints cover request a match, list scored candidates, accept a match, and record a manual override with a reason.
* Drivers endpoints cover create, read, update availability and assign a truck.
* EDI endpoints cover receive a message, list messages by load and type, and send a message through the outbox.
* Billing endpoints cover issue an invoice for a delivered load, read an invoice, and record the QuickBooks reference.
* Proof of delivery endpoints cover upload a file, record the signed name and note, and read proof for a load.
* Dashboard endpoints cover live positions by hub, load board by status, and service health including GPS age and queue depth.
* Every write that changes money, assignment or status writes an audit record with the actor, the time, the old value and the new value.

## Request Flow

This is the path from a truck GPS fix to a dispatcher dashboard.

1. A truck device sends a GPS fix with unit number, latitude, longitude, speed, heading and recorded time.
2. GPS ingestion receives the fix, checks that the unit exists and that the values are in range, and rejects the fix with a reason if they are not.
3. A valid fix is stored as a Position row and the matching Truck row is updated with the latest latitude, longitude, speed, heading and last update time.
4. The fix is also published to a queue, so the dashboard and any later consumer can react without waiting on the database write.
5. The dashboard read path picks up the latest position for each truck in the hub and shows it on the map, with the age of the fix beside it. The target is under 5 seconds from fix to screen.
6. When a load is posted, the matching service reads the load, the available trucks and drivers, carrier lanes, capacity, compliance and rate, and scores the candidates.
7. A high scoring match that passes the auto threshold is assigned automatically and recorded as matched by auto, with its score. A match below the threshold is shown to a dispatcher for review.
8. The dispatcher sees the load, the scored candidates, the truck position and the reason for the score, accepts or overrides the match, and the decision is logged.
9. As the truck moves, status updates flow as EDI 214 messages to the partner, and the dispatcher sees the same status on the dashboard.
10. At delivery the driver captures proof, with a signed name, a note and a file where one exists. Billing issues an invoice for the load, sends an EDI 210 message, and records the QuickBooks reference.

If any step fails, the failure is visible. A rejected fix is counted. A stuck queue is shown as queue depth. A slow dashboard read is shown as latency. No step fails silently.

## AWS Mapping

The platform runs on AWS. The mapping below is the target for production. Local development uses SQLite and Docker Compose, not AWS.

* Compute: ECS on Fargate. Each service runs as its own Fargate service, so ingestion can scale on truck count while the dashboard scales on dispatcher count. No servers to patch.
* Database: RDS Postgres. One database, with the twelve tables from the foundation, including the user table and the audit log table. Backups and point in time recovery are turned on from the start.
* Object storage: S3. Proof of delivery files live in S3, not in the database. The database holds only the file path. Access is through signed URLs with short expiry.
* Queues: SQS. GPS fixes, EDI outbox messages and billing events move through queues, so a slow consumer never blocks a producer and a failed message can be retried and inspected in a dead letter queue.
* API and routing: an application load balancer in front of the Fargate services, with health checks against GET /health.
* Observability: CloudWatch for logs, metrics and alarms. Alarms cover GPS age, queue depth, error rate, latency and database load. Dashboards show the same numbers the dispatcher dashboard shows, plus service health.
* Secrets: AWS Secrets Manager or the equivalent secret store for database credentials and partner keys. No secret lives in code or in the repo.
* Network: services run in private subnets. Only the load balancer is public. Database and queues are not reachable from the public internet.

## Security and SOC 2 Notes

Security is part of the foundation, not a later addition. The platform must pass a SOC 2 Type II audit, so controls are designed in from the first service.

* Authentication. Every API call is authenticated. Service to service calls use short lived credentials with a named identity, not a shared secret. Human users sign in with single sign on and multi factor authentication. No endpoint is open without authentication except health, which returns no data.
* Authorisation and least privilege. A dispatcher, a carrier user, a driver and an admin have different permissions. A role can do only what its job needs. Database access is per service, with the smallest permission that lets the service do its work.
* Audit log. Every change to a load, an assignment, an invoice or a driver record writes an audit row with actor, time, old value and new value. Audit rows are append only. They are never edited in place.
* Encryption. Traffic is encrypted in transit with TLS. Data is encrypted at rest in RDS and in S3. Proof of delivery files are encrypted and accessed only through signed URLs.
* Data handling. Driver phone numbers and personal data are held only where needed, and access is logged. Development and tests use test records only, never production customer or driver data. Simulated GPS data used in testing is labelled as simulated.
* Change control. Code changes go through review and CI. Tests must pass and coverage must stay at or above 90 percent. Deploys are repeatable from the repo, and a failed deploy can be rolled back to the last known good image.
* Availability. Services run in more than one availability zone. The database is multi zone. Backups are tested by restore, not assumed. The 99.9 percent uptime target is measured, with downtime counted from the load balancer health check, not from a manual report.
* Incident response. Alarms page the on call engineer. A runbook covers the common failures: GPS ingestion lag, queue backup, database load, and a failed hub migration. Each incident ends with a written note on what happened and what changed.

## Authentication and Authorization

Authentication uses JWT. A user signs in with a username and a password, the password is checked against its bcrypt hash, and a signed JWT is issued for a limited time. The default token lifetime is 60 minutes, set by the JWT expire minutes setting. Every later request carries that token, and every service checks it before doing any work. The JWT secret must be set from the environment in production and never hardcoded. The default secret in the foundation settings is for local development only and must not be used in production.

Authorization is role based access control. There are three roles: admin, dispatcher and driver. A role can do only what its job needs, and no role can do everything except admin, and even admin actions are logged. Least privilege applies to people and to services: a service can read and write only the tables its job needs, with its own database credential.

Role permission matrix:

* Admin: can manage users and roles, can read and write all records, can change the auto matching threshold, can view the audit log, can manage hub pilot status.
* Dispatcher: can create and update loads, can accept or override a match, can view trucks, drivers and carriers, can view proof of delivery and invoices, cannot manage users, cannot change a role, cannot change an invoice amount after it is issued.
* Driver: can view only the assigned load, can update status for that load only, can capture proof of delivery for that load, cannot see other drivers loads, cannot create loads, cannot view billing, cannot view the audit log.

A request that lacks a valid token is rejected. A request with a valid token but the wrong role is rejected. Both rejections are logged with the user, the time and the IP address where known. Tokens expire, and a token for a user who has been deactivated stops working. The auth module that issues and checks these tokens is built by a dedicated security agent in the next step. This foundation prepares for it with the User table, the JWT settings, the bcrypt dependency, and the audit log table. It does not build the auth module itself.

## Audit Logging

Every sensitive action is recorded in the AuditLog table with user, action, resource, time and IP address. Sensitive actions include sign in, sign out, failed sign in, load create, load update, load assign, match accept, match override, invoice issue, proof of delivery capture, user create, role change, and user deactivate. Each row records the action name such as load.create or auth.login, the resource such as load or carrier, the resource id where there is one, the IP address where known, and details as JSON text with the old value and the new value for changes.

Audit rows are append only and are never edited in place. System actions that have no user, such as an automatic match run, record a null user and still record the action, the resource and the time. The audit log is the evidence for SOC 2. A billing dispute, a bad match, or a suspicious sign in can all be traced from the audit log back to the actor and the time.

## Rate Limiting

Rate limiting protects the API from abuse and from a faulty client that sends too many requests. The default limit is 60 requests per minute per client, set by the rate limit per minute setting, and it is enforced with slowapi. GPS ingestion, sign in, and matching have their own limits in later deliverables, because a burst of GPS fixes is normal traffic while a burst of sign in attempts is not. A client that exceeds its limit receives a clear rate limit response and a retry time, not a silent failure. Rate limit events are logged and counted, so a sustained burst is visible as an alert, not as a slow system.

## Security Headers

Every HTTP response carries security headers. The set includes a strict transport security header so browsers use TLS only, a content security policy that limits where content can load from, a header that stops the app being framed by another site, a header that stops content type guessing, and a header that limits referrer information. Health returns no sensitive data, and no endpoint returns a stack trace to a client. Error responses are short and safe, with the detail kept in server logs only.

## Input Validation

Input validation applies on every endpoint. Pydantic models define the shape, the type and the allowed range of every field, and a request that fails validation is rejected before any database work happens. A latitude must be in range. A weight must be positive. A role must be one of admin, dispatcher or driver. A message type must be one of 204, 214 or 210. A load reference, a unit number and an MC number are checked for uniqueness before a write. File uploads for proof of delivery are checked for type and size before they are stored. Validation errors return a clear message that names the field, without revealing server internals.

## Parameterized Queries

Parameterized queries only. All database access goes through SQLAlchemy, which parameterizes values. No query is ever built by joining user input into SQL text. That rule applies to every service, every search filter, and every migration script. A search by lane, by status, or by reference passes the value as a parameter, never as part of the query string. This removes SQL injection as a class of failure, rather than relying on each developer to remember to escape input.

## Secrets from Environment Only

Secrets come from the environment only. Database credentials, the JWT secret, partner keys and cloud credentials are set as environment variables or held in AWS Secrets Manager. No secret lives in code, in the repo, in a test, or in a doc. The JWT secret must be set from the environment in production and never hardcoded. A secret that appears in a log is treated as an incident: the secret is rotated and the log is purged. Local development uses a clearly marked development default, and production refuses to start without a real secret set.

## SOC 2 Aligned Controls

The controls below align the platform with SOC 2 Type II. They are built in from the foundation, not added before audit.

* Access logging: every sign in, every rejected request, every role change and every sensitive action is logged with user, time and IP address.
* Least privilege: roles and service credentials grant only the access the job needs, and access is reviewed when a role or a service changes.
* Encryption in transit: all traffic uses TLS, including service to service traffic inside the cloud.
* Encryption at rest: RDS and S3 data is encrypted, and proof of delivery files are accessed only through signed URLs with short expiry.
* Audit log: append only, never edited in place, retained for audit, and readable only by admin.
* Change control: code changes go through review and CI, tests must pass, coverage must stay at or above 90 percent, and deploys are repeatable and reversible.
* Availability and recovery: services run in more than one availability zone, backups are tested by restore, and downtime is measured from the load balancer health check.
* Incident response: alarms cover GPS age, queue depth, error rate, latency and failed sign in bursts, and each incident ends with a written note on what happened and what changed.

## No Big Bang Cutover

The legacy system is not switched off on one day. The replacement follows a strangler fig plan, hub by hub.

1. The new platform runs beside the legacy system. New services handle new work, while the legacy system keeps handling the work it already handles.
2. Joliet is the pilot hub. Its trucks, loads, carriers and drivers are migrated first, validated, and reconciled. Dispatchers in Joliet use the new dashboard and the new GPS path while other hubs stay on the legacy system.
3. Each later hub follows the same steps: migrate data, reconcile counts and totals, run both systems in parallel for a short period, confirm the pilot criteria for that hub, then retire legacy access for that hub only.
4. Shared services move first where they are safe to move, such as read only views and EDI outbox handling, because they can be tested without changing the dispatch decision for a live load.
5. The legacy system is retired only when the last hub has met its criteria and the business agrees in writing that the new platform is the system of record. Until then, the legacy database remains the fallback for any hub that has not yet migrated.
6. Rollback for a hub is a return to the legacy path for that hub, not a rollback of the whole platform. A problem in one hub does not stop the other hubs.

This plan is slower than a single cutover and far safer. It is the direct answer to the third failed rebuild, which tried to replace everything at once.
