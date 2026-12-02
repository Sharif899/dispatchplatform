# Full Rollout and Legacy Shutdown

Deliverable 12. This is the runbook for the hub by hub rollout to every remaining hub after Joliet, and for the shutdown of the legacy system once the last hub has migrated. The rollout executes in Month 12. This document is the plan for that work. It is not a record of a rollout that has already happened.

## Sequence

Joliet is the pilot hub and goes first, under docs/PILOT.md. The remaining hubs migrate in this order, agreed in writing by the business before rollout starts:

1. Chicago
2. Rockford
3. Gary
4. Peoria
5. Milwaukee

The order can change only in writing, signed by the business and the architecture owner. A hub that is ready sooner may migrate sooner, and a hub that fails reconciliation waits, without moving the final shutdown date unless the business agrees in writing.

One hub migrates at a time. The next hub does not start until the current hub has reconciled and cut over. Two hubs never migrate at once.

## Per hub playbook

Every hub repeats the same steps, in order:

1. Extract: export the hub data from the legacy system, read only, and keep the original export file unchanged.
2. Validate: run validation on the extract. A file with any invalid row is not run. Invalid rows are fixed at the source or removed, and validation runs again.
3. Dry run: run the dry run as dispatcher or admin. It must report 0 invalid rows and 0 referential errors before the run.
4. Run: run the migration as admin, keep the run id, and confirm the created counts match the dry run.
5. Reconcile: run the full reconciliation for the hub, as described below. A hub with any unexplained difference does not cut over.
6. Live week: the hub runs on the new platform for a full week beside the legacy system, with dispatchers on the dashboard and drivers on the app.
7. Cutover: the hub cuts over only when it meets every criterion in the Cutover Criteria section below, checked in writing and signed by the hub dispatchers and the architecture owner. Legacy access for that hub goes read only at cutover.
8. Sign off: the hub sign off is recorded in writing and filed with the run report and the snapshot.

The pilot hub runbook in docs/PILOT.md holds the full detail for cutover steps, training and rollback. This runbook adds the network wide gates and the shutdown.

## The 30 day 99.9 percent uptime gate

Before the legacy system is switched off, the platform must hold 99.9 percent uptime for 30 days across the full network, measured from the load balancer health check, not from a manual report.

* The gate opens when the last hub cuts over, and runs for 30 days.
* Uptime is measured per day and for the whole 30 days. A day below 99.9 percent does not fail the gate on its own, but the 30 day total must hold 99.9 percent.
* At 99.9 percent over 30 days, the downtime budget is about 43 minutes in total. Any downtime past that budget fails the gate.
* Downtime is counted from the load balancer health check: the platform is down when the health check fails, and up when it passes.
* Planned maintenance counts against the budget unless the business agrees in writing before it happens that the window does not count.
* If the gate fails, the 30 days start again from the day the platform is fixed and stable. The legacy system stays up until the gate passes.

## Reconciliation per hub

After each hub, reconcile legacy against new before the hub is called done, as described in docs/MIGRATION_PLAN.md:

* Row counts: carriers, trucks, drivers and loads in the legacy extract and in the new platform must match exactly after skipped duplicates are accounted for.
* Unique keys: every mc_number, unit_number, phone and reference in the legacy extract must exist exactly once in the new platform, unless it was counted as skipped because it already existed.
* Totals: sum weight_lbs and sum rate_usd for loads must match exactly.
* Spot checks: at least 20 records per hub at random, or 10 percent where the hub is small, compared field by field against the legacy record. Any mismatch is an error to fix, not a rounding note.
* GPS continuity: every truck in the hub reports GPS in under 5 seconds, measured over a full week of live running. A truck with no GPS fix after migration is listed as an exception and followed up before cutover.
* Status check: every load status is a legal status for that load, and no load moved to a status it could not have reached under the status flow.
* Audit check: an audit row exists for the run, with the run id and the counts, and the snapshot for the run is stored and readable.

A hub with any unexplained difference does not cut over. The difference is recorded, fixed at the source or in the file, and the hub is run again and reconciled again.

## Cutover criteria for each hub

A hub cuts over only when every criterion below is met. The criteria are checked in writing and signed by the hub dispatchers and the architecture owner.

* The hub extract validated with 0 invalid rows, and the dry run reported 0 referential errors.
* The hub run created the expected counts, with skipped counts explained by records that already existed.
* Row counts, unique keys and totals reconcile exactly between legacy and new.
* Spot checks pass with 0 mismatches.
* GPS continuity holds: every truck in the hub reports GPS in under 5 seconds, measured over a full week of live running.
* Dispatchers in the hub run the hub on the new platform for a full week without returning to sheets as a system of record, and agree in writing that the new system is ready.
* The rollback for the hub was tested on the pilot data and works: a test run was rolled back and the created rows were gone afterwards.
* Audit rows exist for the hub run and for any rollback, and the snapshot for the hub run is stored and readable.
* No open security review blocks the hub. Auth, role checks and audit logging were on for the whole migration.

When a hub meets all criteria, its legacy access is retired for that hub alone. Other hubs stay on the legacy system until they meet the same criteria.

## Network wide acceptance

Before shutdown, the whole network must meet the success measures from the brief, measured across the full network, not just the pilot:

* GPS under 5 seconds for every truck, measured over the 30 day gate.
* Auto matching above the 70 percent floor in the brief, with the measured rate reported honestly, whatever it is.
* Dispatchers in every hub have stopped using spreadsheets as a system of record.
* The platform passes a SOC 2 Type II audit, with access logging, least privilege, encryption in transit, and the audit log reviewed as part of the audit evidence.
* EDI and billing reconcile for every hub, with no unexplained difference between loads delivered and invoices issued.

## Legacy shutdown checklist

Shutdown happens only after every hub has migrated, reconciled and met its cutover criteria, the 30 day uptime gate has passed, and the business agrees in writing that the new platform is the system of record. The tested rollback plan is held until shutdown is complete.

Per hub, at that hub's cutover:

* Legacy access for the hub goes read only, so no new legacy writes can split the truth.
* Legacy reports for the hub are frozen and filed with the hub sign off.
* The hub dispatchers confirm in writing that they work only on the new platform.

At final shutdown:

* Every hub has signed off, and every sign off is filed.
* The 30 day uptime gate has passed.
* The SOC 2 Type II audit has passed.
* The business agrees in writing that the new platform is the system of record.
* The rollback plan is reviewed one last time and held until shutdown is complete, then retired in writing.

## Decommission steps

1. Stop the legacy services, in dependency order, and confirm each one is stopped.
2. Archive the legacy database and the legacy file exports to cold storage, with the archive verified by a test restore.
3. Keep the migration snapshots and run reports for the audit period agreed for SOC 2 evidence. Do not delete a snapshot for a hub that has not yet cut over, and do not delete audit evidence before the agreed period ends.
4. Revoke legacy access for every user, and remove legacy credentials from every store.
5. Cancel legacy vendor contracts and licences that serve only the legacy system, with the dates recorded.
6. Record the shutdown in writing: the date, the person who ran it, the archive location, and the sign off that the new platform is the system of record.

## Rollback held until shutdown

The tested rollback plan is held until shutdown is complete. A hub that has cut over can still be rolled back to the legacy path for that hub alone, with the approval of the architecture owner in writing, until the day the legacy system is switched off. After shutdown, there is no legacy path to return to, which is why the uptime gate, the reconciliation and the audit all come first.
