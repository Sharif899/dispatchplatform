# Migration Plan

## Purpose

This plan moves legacy dispatch data into the new platform hub by hub over 11 years, with validation before every write, a dry run before every run, reconciliation after every hub, and a tested rollback for every run. The legacy system stays the source of truth for a hub until that hub reconciles and its dispatchers agree the new system is ready. There is no big bang cutover. The tooling for this plan lives in the migration module in this repo. The fixture file for this plan is test data for the migration tooling, with realistic carrier, driver and load names.

## Legacy Sources and Mapping

| Source | New record | Unique key |
| --- | --- | --- |
| Carrier list | Carrier | mc_number |
| Truck list | Truck | unit_number |
| Driver roster | Driver | phone |
| Load list | Load | reference |

Hubs are not created by migration. A truck row names a hub code. When that hub already exists in the new platform the truck is linked to it. When it does not exist the truck is created with no hub link, and the hub link is fixed before that hub migrates. Proof of delivery, EDI messages, invoices, assignments and audit history are not migrated by this tooling. They are handled by their own services after the core records land.

## Phases

### Phase 1 Assess

Year 1. List every legacy source, its owner, its quality issues and its mapping to the new model. Confirm the unique key for each record type. Confirm which hubs exist and which hub codes are in use. Record the quality issues found in the fixture file and in the first real extracts. Nothing is written to the new platform in this phase.

### Phase 2 Extract

Year 1. Export each legacy source to a CSV file with the header row the tooling expects. Keep the export read only. Keep the original export file unchanged so a later check can repeat from the same source. A CSV file holds one row per record, with legacy_id and record_type on every row, plus the columns for that record type.

### Phase 3 Validate

Year 1 and then before every run. Run validation on every extracted file. Validation checks every rule in the Validation Checks section below, plus the referential checks in the Dry Run section. A file with any invalid row is not run. The invalid rows are fixed at the source or removed from the file, and validation runs again.

### Phase 4 Dry Run

Year 2 and then before every run. A dry run validates the rows and checks referential integrity against the database without writing anything. It reports total, valid, invalid, errors, would create counts per record type, would skip counts per record type, and referential errors. A dispatcher or an admin may run a dry run. A dry run that reports any invalid row or any referential error stops the migration for that file until the file is fixed.

### Phase 5 Pilot Hub

Year 2. Migrate the Joliet hub first, as the pilot hub. Run the pilot on the fixture file, then on the real Joliet extract, then reconcile Joliet in full. Joliet dispatchers run the hub on the new platform for a full week and agree in writing that the new system is ready before any other hub migrates. The pilot proves the tooling, the reconciliation checks and the rollback procedure on real data at small scale.

### Phase 6 Hub By Hub

Years 3 to 10. Migrate one hub at a time, in the order the business agrees. Each hub repeats the same steps: extract, validate, dry run, run, reconcile, and a week of live running beside the legacy system. A hub that fails reconciliation stays on the legacy system while the failure is fixed. No hub is forced to cut over on a date. The next hub does not start until the current hub has reconciled.

### Phase 7 Reconcile

After every hub, and again in Year 11. Reconciliation is described in the Reconciliation section below. Counts and totals must match between legacy and new before a hub is called done. Any difference is investigated and explained in writing. An unexplained difference blocks cutover for that hub.

### Phase 8 Cutover

Per hub during Years 3 to 10, and final cutover in Year 11. A hub cuts over only when it meets every criterion in the Cutover Criteria section below. The legacy system is switched off only after the last hub has migrated, reconciled and met its criteria, and the business agrees in writing that the new platform is the system of record. The tested rollback plan is held until shutdown is complete.

## Validation Checks

Validation runs in the migration module before any write. The checks are:

* legacy_id is required on every row and must be unique in the file. A duplicate legacy_id is an error on the later row.
* record_type must be carrier, truck, driver or load. Any other value is an error.
* Required fields must be present and not blank. Truck needs unit_number, carrier_mc, hub_code and status. Carrier needs name, mc_number, lanes, capacity_trucks, rate_per_mile and compliance_status. Load needs reference, origin, destination, lane, weight_lbs, rate_usd and status. Driver needs name, phone, carrier_mc and truck_unit.
* weight_lbs must be a positive integer. Zero, a negative number, a decimal and a non numeric value are all errors.
* rate_usd and rate_per_mile must be numbers zero or more. A negative number or a non numeric value is an error.
* capacity_trucks must be a non negative integer. A negative number or a non numeric value is an error.
* status must be a known value for that record type. Truck status must be available, on_load, maintenance or offline. Load status must be posted, assigned, picked_up, in_transit, delivered or invoiced. Driver status must be available, on_load or off_duty. Carrier has no status column.
* lane must be two 3 letter codes joined by a dash. The tooling checks this with a regular expression and does not hardcode the lane list.
* mc_number must be present and not blank.
* Referential checks, run in the dry run: a truck references a carrier_mc that must exist in the database or be created in the same file. A driver references a carrier_mc and a truck_unit that must exist in the database or be created in the same file. A row that fails a referential check is invalid and is not counted in would create.

## Tooling and Endpoints

The migration module lives in the source tree under the migration package, with validation, plan, router and package init files. The router is mounted by the coordinator at integration. The endpoints are:

```
POST /migration/dry-run
POST /migration/run
POST /migration/rollback/{run_id}
GET /migration/runs
```

Dry run and list runs need dispatcher or admin. Run and rollback need admin only. A driver gets 403 on every migration endpoint. A request with no token gets 401. A missing file, a file that is not a CSV file, or a file with no header row returns 422. A run with any invalid row returns 422 with the error count and the first 10 errors, and writes nothing.

Run reports and snapshots are JSON files under migration_runs in the data directory. The directory is derived from the existing pod_dir setting, as migration_runs under the parent of pod_dir. Run ids are assigned in sequence, starting at the first run, as shown in the code block below.

```
MIG-000001
```

A run snapshots the hubs, carriers, trucks, drivers and loads tables first, then inserts in dependency order: carriers first, then trucks, then drivers, then loads. A record whose unique key already exists is skipped and counted as skipped, not created. A run writes an audit row with action migration.run. A rollback writes an audit row with action migration.rollback.

## Migration Measured Results

These numbers are measured results from a test migration of the fixture file on 2 Dec 2026, in a fresh in memory SQLite test database. The fixture file is data/legacy_sample.csv. It holds test data for the migration tooling, with realistic carrier, driver and load names.

| Measure | Result |
| --- | --- |
| Rows total in fixture file | 20 |
| Valid rows | 17 |
| Invalid rows | 3 |
| Carriers created | 5 |
| Trucks created | 7 |
| Drivers created | 3 |
| Loads created | 2 |
| Skipped on first run | 0 |
| Wall time for first run | 110.0 ms |
| Skipped on second run of same valid rows | 17 |
| Wall time for second run | 9.0 ms |
| Rows deleted by rollback of first run | 17 |
| Rows left after rollback | 0 |

The 3 invalid rows in the fixture file are:

| Row | Legacy id | Field | Problem |
| --- | --- | --- | --- |
| 13 | L007 | legacy_id | Duplicate legacy id in file |
| 17 | L017 | phone | Field is required |
| 20 | L020 | weight_lbs | Weight must be a positive integer |

The dry run of the full fixture file reports total 20, valid 17, invalid 3, and would create carrier 5, truck 7, driver 3 and load 2. A run of the full fixture file returns 422 with error count 3 and writes nothing, because a run with any invalid row writes nothing. A run of the 17 valid rows only creates carrier 5, truck 7, driver 3 and load 2, with 0 skipped, in 110.0 ms wall time. A second run of the same 17 valid rows creates 0 and skips 17, in 9.0 ms wall time. A rollback of the first run deletes 17 rows and leaves 0 carriers, 0 trucks, 0 drivers and 0 loads from that run. Wall time varies with machine and load, so the wall time above is the measured time for that one run, not a guarantee for a later run.

The test suite for this tooling holds 54 migration tests. All 54 pass. Migration module coverage is 96 percent. The full test suite result is reported with the delivery, not in this plan, because the full suite changes as other deliverables land.

## Reconciliation

After each hub, reconcile legacy against new before the hub is called done:

* Row counts: count carriers, trucks, drivers and loads in the legacy extract and in the new platform, per hub where the legacy data names a hub. The counts must match exactly after skipped duplicates are accounted for.
* Unique keys: every mc_number, unit_number, phone and reference in the legacy extract must exist exactly once in the new platform, unless it was counted as skipped because it already existed.
* Totals: sum weight_lbs and sum rate_usd for loads in the legacy extract and in the new platform. The sums must match exactly.
* Spot checks: pick at least 20 records per hub at random, or 10 percent where the hub is small, and compare every field by hand against the legacy record. Any mismatch is an error to fix, not a rounding note.
* GPS continuity: for every truck migrated in a hub, confirm the latest GPS position in the new platform is the newest valid fix for that truck, and that the GPS age on the dashboard is under 5 seconds during live running. A truck with no GPS fix after migration is listed as an exception and followed up before cutover.
* Status check: confirm every load status in the new platform is a legal status for that load, and that no load moved to a status it could not have reached under the status flow.
* Audit check: confirm an audit row exists for the run, with the run id, the created counts and the skipped counts, and that the snapshot file for the run exists and can be read.

A hub with any unexplained difference does not cut over. The difference is recorded, fixed at the source or in the file, and the hub is re run and re reconciled.

## Rollback Plan

* Snapshot before each run: a run writes a snapshot JSON file before it inserts anything. The snapshot holds the current rows of the hubs, carriers, trucks, drivers and loads tables, plus the ids of the rows the run creates. The snapshot file name matches the run report file name, with snapshot in the name.
* Restore procedure: to roll back a run, call the rollback endpoint as admin with the run id. Rollback reads the snapshot, deletes the rows created by that run by id, in reverse dependency order: loads first, then drivers, then trucks, then carriers. Rows that were already in the database before the run are not touched, because duplicates are skipped on run and never overwritten. Rollback then marks the run as rolled back in its report file and writes an audit row.
* A second rollback of the same run is rejected with 422. A rollback of an unknown run id returns 404.
* Who approves: only an admin may run a migration or roll one back. A dispatcher may dry run and list runs, and may ask for a rollback, but may not run one. The architecture owner approves a rollback of a hub that has already cut over, in writing, before the rollback is run. A rollback of a pilot hub needs the pilot hub dispatchers to agree, so live work is not lost without a plan.
* Rollback window: a run can be rolled back at any time while its snapshot file exists. Snapshots are kept until the hub has cut over and reconciled, and then kept for the audit period agreed for SOC 2 evidence. Do not delete a snapshot for a hub that has not yet cut over.
* If rollback itself fails: stop, keep the snapshot and the report, record the error, and do not run a second migration for that hub until the failure is understood. The legacy system stays the source of truth for that hub while the failure is investigated.

## Cutover Criteria for Each Hub

A hub cuts over only when every criterion below is met. The criteria are checked in writing and signed by the hub dispatchers and the architecture owner.

* The hub extract validated with 0 invalid rows, and the dry run reported 0 referential errors.
* The hub run created the expected counts, with skipped counts explained by records that already existed.
* Row counts, unique keys and totals reconcile exactly between legacy and new, as described in the Reconciliation section.
* Spot checks pass with 0 mismatches.
* GPS continuity holds: every truck in the hub reports GPS in under 5 seconds, measured over a full week of live running, not a single test.
* Dispatchers in the hub run the hub on the new platform for a full week without returning to sheets as a system of record, and agree in writing that the new system is ready.
* The rollback for the hub was tested on the pilot data and works: a test run was rolled back and the created rows were gone afterwards.
* Audit rows exist for the hub run and for any rollback, and the snapshot for the hub run is stored and readable.
* No open security review blocks the hub. Auth, role checks and audit logging were on for the whole migration.

When a hub meets all criteria, its legacy access is retired for that hub alone. Other hubs stay on the legacy system until they meet the same criteria.

## Security and Audit

* Every migration endpoint requires a valid JWT. Dry run and list runs need dispatcher or admin. Run and rollback need admin only.
* Every run writes an audit row with action migration.run, and every rollback writes an audit row with action migration.rollback, with the run id and the counts in the details.
* All database access goes through the ORM with parameterized queries only. No raw SQL is built from file data.
* Secrets come from the environment only, never from code and never from a CSV file. No secret is logged.
* A CSV file is validated before any write, and a run with any invalid row writes nothing, so a bad file cannot corrupt the database in part.
* Uploaded files are read as text and parsed as CSV only. A file that is not a CSV file is rejected.

## Limits and Open Items

* The tooling migrates carriers, trucks, drivers and loads only. Hubs, proof of delivery, EDI messages, invoices, assignments and audit history are out of scope for this tooling.
* A truck whose hub code does not exist yet is created with no hub link. The hub link must be fixed before that hub migrates.
* The fixture file is small, 20 rows, and proves the tooling, not the scale of a real hub. Load testing at full fleet size is a separate step before pilot, under the GPS and matching deliverables.
* The 11 year timeline is the plan for the whole migration, not a promise that every hub takes the same time. A hub that is ready sooner may migrate sooner, and a hub that fails reconciliation waits, without moving the final shutdown date unless the business agrees in writing.
* The plan assumes the legacy system stays available and stays the source of truth for each hub until that hub cuts over. If legacy access for a hub is lost before cutover, that hub stops and waits for a decision by the architecture owner.

## How to Run a Migration

1. Export the legacy source to a CSV file with the header row the tooling expects.
2. Validate the file with a dry run as dispatcher or admin, and fix every invalid row.
3. Run the migration as admin, and keep the run id from the run report.
4. Reconcile the hub, as described in the Reconciliation section.
5. If reconciliation fails, roll back the run as admin with the run id, fix the file, and repeat from step 2.
6. When the hub meets the cutover criteria, record the sign off in writing and retire legacy access for that hub alone.

Run the migration tests with the repo venv:

```
cd ~/workspace/dispatchplatform
.venv/bin/python -m pytest tests/test_migration.py -q -o addopts="" --cov=src/dispatchplatform/migration --cov-report=term-missing
```
