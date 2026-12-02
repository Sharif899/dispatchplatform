# Pilot Launch, Joliet Hub

Deliverable 9. This is the runbook for the live pilot at Joliet, the first hub on the new platform. The pilot executes in Month 6. This document is the plan for that launch. It is not a record of a launch that has already happened.

## What the pilot proves

Joliet runs on the new platform for one full week: GPS ingestion, dispatcher dashboard, driver app, loads and matching, with the legacy system running beside it. The pilot proves the platform at small scale before any other hub migrates. It proves GPS under 5 seconds on live trucks, the dashboard replacing sheets for the loads it covers, the driver app working on the road, and the migration and rollback tooling on real Joliet data. If the pilot fails any go/no go criterion, it stops and rolls back. No other hub starts until Joliet dispatchers and the architecture owner sign off in writing.

## Scope

Joliet hub only. The other five hubs stay on the legacy system for the whole pilot. Joliet loads, trucks, drivers and carriers move to the new platform. EDI and billing for Joliet run through the new platform from cutover, with the legacy path held as a fallback for the pilot week.

## Pre launch checklist

Systems:

* Staging passes the full test suite with coverage at or above 90 percent, and CI is green on the release commit.
* The production database is provisioned, migrated with Alembic to head, and backed up, with a restore tested once before the pilot.
* The API, dashboard and queue are running in production, behind TLS, with the JWT secret set from the environment.
* GPS ingestion is load tested at 8,000 trucks reporting at once, plus margin, with per fix ingest p95 under 5 seconds.
* Alarms are on for GPS age, queue depth, error rate, latency and database load, and they page the on call engineer.
* The file outbox for EDI and the QuickBooks export are checked end to end on staging with a partner test message.

Data:

* The Joliet extract is exported from the legacy system, read only, and the original export file is kept unchanged.
* The extract validates with 0 invalid rows, and the dry run reports 0 referential errors.
* The migration run creates the expected counts, with skipped counts explained by records that already existed.
* Row counts, unique keys and totals reconcile exactly between legacy and new.
* Spot checks pass with 0 mismatches on at least 20 records.

People:

* Joliet dispatchers complete training and sign off that they can run the hub on the dashboard.
* The on call engineer, the migration owner and the architecture owner are named, reachable, and available for the whole pilot week.
* Support contacts at each carrier running Joliet lanes are confirmed, with a phone number that answers.
* The rollback owner is named before cutover. It is the same person who can approve a rollback without waiting for a meeting.

Comms:

* Every Joliet dispatcher, driver and carrier contact gets the pilot dates, the new dashboard link, and the support number in writing before cutover.
* The legacy fallback path is stated in writing: if the pilot rolls back, Joliet returns to the legacy system and no load is lost.

## Dispatcher training

Training runs in the week before cutover, on staging, with the simulated fleet and test loads.

* Session 1: dashboard, live map, load board, GPS age and alerts. Each dispatcher finds every Joliet truck, reads its GPS age, and works the load board for the loads it covers.
* Session 2: loads and matching, creating a load, reading a match score, overriding a match with a reason, and handling an unmatched load.
* Session 3: driver app and proof of delivery, what the driver sees, what proof looks like when it lands, and what to do when proof is missing.
* Session 4: failure drills, GPS age over 5 seconds, a truck with no fix, a failed EDI message, and the rollback call. Each dispatcher runs one drill end to end.
* Sign off: each dispatcher signs that they can run the hub on the dashboard. A dispatcher who does not sign off gets more training and does not work the pilot alone.

## Go/no go criteria

The go/no go meeting happens the day before cutover. Every criterion must pass. One fail means no go, and the pilot moves by a week.

* Pre launch checklist is complete, every item checked and signed.
* The Joliet extract validates with 0 invalid rows and 0 referential errors.
* GPS under 5 seconds measured on staging at full fleet size.
* The full test suite passes with coverage at or above 90 percent, and CI is green on the release commit.
* The rollback was tested on staging: a test run was rolled back and the created rows were gone afterwards.
* Alarms are on and paging is tested, with a test page answered by the on call engineer.
* Every Joliet dispatcher has signed the training sign off.
* The architecture owner and the Joliet dispatch lead both say go in writing.

The architecture owner chairs the meeting. The Joliet dispatch lead can call no go at any time before cutover, without needing a reason beyond safety of the loads.

## Cutover steps

Cutover runs in a low traffic window, agreed with Joliet dispatchers, with the legacy system still running beside the new platform.

1. Freeze: no new legacy changes for Joliet loads after the freeze time. Loads in flight stay in flight and are tracked on both systems.
2. Final extract: export the Joliet data from the legacy system and validate it. Any invalid row stops cutover until it is fixed at the source.
3. Final dry run: run the dry run as admin and confirm 0 invalid rows, 0 referential errors, and the expected would create counts.
4. Run: run the migration as admin, keep the run id, and confirm the created counts match the dry run.
5. Reconcile: run the full reconciliation in docs/MIGRATION_PLAN.md for Joliet, counts, unique keys, totals and spot checks, and confirm 0 unexplained differences.
6. Switch the GPS path: Joliet trucks report to the new ingestion service. Confirm the first fixes arrive and the GPS age on the dashboard is under 5 seconds.
7. Dashboard live: Joliet dispatchers open the dashboard, confirm every Joliet truck is visible with a current fix, and confirm the load board shows every Joliet load.
8. Driver app live: Joliet drivers sign in, confirm they see only their assigned load, and confirm one status update flows from the app to the dashboard.
9. EDI live: send one test 214 status message and confirm it lands, and confirm the file outbox writes.
10. Legacy to read only for Joliet: legacy access for Joliet goes read only, so no new legacy writes can split the truth. The legacy system stays up as the fallback.

Each step is checked and signed by the person who ran it. A step that fails stops cutover at that step, and the rollback section decides the next move.

## First week live running

* Daily check, morning: GPS age for every Joliet truck, queue depth, error rate, and the load board against the legacy record for the loads still in flight.
* Daily check, evening: loads delivered, proof of delivery received, invoices issued, and any unmatched load with its reason.
* GPS under 5 seconds is measured over the full week, not a single test. The week counts only if every day meets the bar.
* Dispatchers run the hub on the dashboard for the full week without returning to sheets as a system of record. A sheet used as a workaround is logged, with the reason, and counts against the pilot.
* Any incident is logged with what happened, what changed, and the time to recover. The incident log is part of the sign off pack.

## Monitoring

* GPS age per truck, with an alarm when any truck passes 5 seconds and a page when the hub average passes 5 seconds.
* Queue depth for GPS fixes and for EDI messages, with an alarm on sustained growth.
* Error rate on ingestion, matching and EDI, with an alarm on any sustained rise.
* API latency p95, with an alarm when it passes the staging baseline by half again.
* Database load and connection count, with an alarm before saturation.
* The on call engineer watches these for the whole pilot week. The dashboard shows the same numbers, so dispatchers see a problem before a phone call reports it.

## Rollback

Rollback triggers, any one of these:

* GPS under 5 seconds fails on any day of the pilot week.
* The dashboard cannot show every Joliet truck or every Joliet load.
* A load is lost, duplicated, or assigned to the wrong carrier by an auto match.
* EDI stops flowing and cannot be restored within one hour.
* The Joliet dispatch lead calls it, for any safety reason.

Rollback steps:

1. The rollback owner calls the rollback and says so in writing to the pilot channel.
2. The migration run is rolled back as admin with the run id. Rollback deletes the rows that run created, in reverse dependency order: loads first, then drivers, then trucks, then carriers. Rows that existed before the run are not touched.
3. Joliet returns to the legacy system as the system of record. Legacy access for Joliet is restored to read and write.
4. The GPS path returns to the legacy feed, and dispatchers confirm every Joliet truck is visible there.
5. Every load in flight is checked against the legacy record, one by one, before the rollback is called done.
6. The rollback is recorded with the reason, the time, and the counts, and an audit row is written.

A rollback of the pilot is not a failure of the project. It is the pilot doing its job. The pilot is run again only after the cause is fixed and the go/no go criteria pass again.

## Sign off

The pilot passes only when every criterion below is met, checked in writing and signed by the Joliet dispatchers and the architecture owner:

* Joliet trucks report GPS in under 5 seconds, measured over the full week.
* Joliet dispatchers run the hub on the new dashboard for the full week without returning to sheets as a system of record.
* Counts and totals for Joliet reconcile between legacy and new, with 0 unexplained differences.
* The incident log is complete, with every incident explained and closed.
* The security review of the pilot hub passes, with auth, RBAC, audit log and rate limiting on for the whole week.

When the pilot passes, the next hub may start. When it does not pass, the pilot stays open until it does, and no other hub migrates.

## Risks

* A carrier GPS feed that reports late: Joliet trucks on that carrier show old positions. Mitigation: the dashboard flags GPS age per truck, dispatchers call the carrier, and the load is watched by hand until the feed recovers.
* A driver without signal: status updates and proof queue on the phone and sync when the signal returns. Mitigation: the app holds the update locally and never drops it, and the dispatcher sees the last known status with its age.
* A bad auto match on a live load: mitigation: the match score and the inputs are recorded, the dispatcher overrides with a reason, and the threshold is reviewed before the next hub.
* Legacy data that fails validation at the last extract: mitigation: cutover stops, the row is fixed at the source, and the extract is run again. No partial migration runs.
