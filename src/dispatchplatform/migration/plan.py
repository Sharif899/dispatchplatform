"""Migration planning, dry run, run and rollback.

Dry run writes nothing. A run snapshots the affected tables
first, inserts in dependency order, skips records whose unique
key already exists, and writes an audit row. Rollback deletes
only the rows a run created, using the ids stored in its
snapshot, and writes an audit row. Run reports and snapshots
live as JSON files under migration_runs in the data directory.
"""

import json
import os
import re
from datetime import datetime

from sqlalchemy.orm import Session

from dispatchplatform.auth.audit import log_action
from dispatchplatform.config import get_settings
from dispatchplatform.migration.validate import RECORD_TYPES, validate_rows
from dispatchplatform.models import Carrier, Driver, Hub, Load, Truck

RUN_ID_RE = re.compile(r"^MIG-(\d+)$")
TABLE_MODELS = (
    ("hubs", Hub),
    ("carriers", Carrier),
    ("trucks", Truck),
    ("drivers", Driver),
    ("loads", Load),
)
MODEL_BY_TYPE = {
    "carrier": Carrier,
    "truck": Truck,
    "driver": Driver,
    "load": Load,
}


def _runs_dir(runs_dir=None):
    """Return the runs directory, creating it when it is missing."""
    if runs_dir is not None:
        path = str(runs_dir)
    else:
        settings = get_settings()
        path = os.path.join(os.path.dirname(settings.pod_dir), "migration_runs")
    os.makedirs(path, exist_ok=True)
    return path


def _report_path(runs_dir, run_id):
    """Return the report file path for a run id."""
    return os.path.join(runs_dir, run_id + ".json")


def _snapshot_path(runs_dir, run_id):
    """Return the snapshot file path for a run id."""
    return os.path.join(runs_dir, run_id + ".snapshot.json")


def _next_run_id(runs_dir):
    """Return the next run id, MIG plus a six digit sequence number."""
    highest = 0
    if os.path.isdir(runs_dir):
        for name in os.listdir(runs_dir):
            if name.endswith(".snapshot.json"):
                continue
            if not name.endswith(".json"):
                continue
            stem = name[: len(name) - len(".json")]
            match = RUN_ID_RE.match(stem)
            if match:
                highest = max(highest, int(match.group(1)))
    return "MIG-" + str(highest + 1).zfill(6)


def _row_dict(row):
    """Return a plain dict for one ORM row, safe for JSON."""
    result = {}
    for column in row.__table__.columns:
        value = getattr(row, column.name)
        if isinstance(value, datetime):
            result[column.name] = value.isoformat()
        else:
            result[column.name] = value
    return result


def _snapshot_tables(db):
    """Dump the current rows of the affected tables."""
    tables = {}
    for table_name, model in TABLE_MODELS:
        tables[table_name] = [
            _row_dict(row) for row in db.query(model).order_by(model.id).all()
        ]
    return tables


def _write_json(path, data):
    """Write a dict as JSON to the given path."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)


def _read_json(path):
    """Read a JSON file and return its dict."""
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _valid_rows(rows, report):
    """Return the rows that passed validation, in file order."""
    invalid = {error["row"] for error in report["errors"]}
    return [
        row for index, row in enumerate(rows, start=1) if index not in invalid
    ]


def _clean(value):
    """Return a stripped string, or an empty string for a blank value."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return value


def dry_run(db: Session, rows, runs_dir=None):
    """Check rows against validation and referential rules.

    Writes nothing. Returns total, valid, invalid, errors,
    would_create counts per record type, would_skip counts per
    record type, and referential_errors. A row that fails
    validation or referential checks is invalid and is not
    counted in would_create.
    """
    report = validate_rows(rows)
    valid_rows = _valid_rows(rows, report)

    existing_carriers = {
        mc for (mc,) in db.query(Carrier.mc_number).all()
    }
    existing_trucks = {
        unit for (unit,) in db.query(Truck.unit_number).all()
    }
    existing_loads = {
        ref for (ref,) in db.query(Load.reference).all()
    }
    existing_phones = {
        phone for (phone,) in db.query(Driver.phone).all()
    }
    file_carriers = {
        _clean(row.get("mc_number"))
        for row in valid_rows
        if _clean(row.get("record_type")) == "carrier"
    }
    file_trucks = {
        _clean(row.get("unit_number"))
        for row in valid_rows
        if _clean(row.get("record_type")) == "truck"
    }

    referential_errors = []
    referential_rows = set()
    validation_invalid = {
        error["row"] for error in report["errors"]
    }
    for index, row in enumerate(rows, start=1):
        if index in validation_invalid:
            continue
        record_type = _clean(row.get("record_type"))
        legacy_id = _clean(row.get("legacy_id"))
        if record_type == "truck":
            carrier_mc = _clean(row.get("carrier_mc"))
            if carrier_mc not in existing_carriers and carrier_mc not in file_carriers:
                referential_errors.append(
                    {
                        "row": index,
                        "legacy_id": legacy_id,
                        "field": "carrier_mc",
                        "message": "Carrier does not exist in database or in file",
                    }
                )
                referential_rows.add(index)
        if record_type == "driver":
            carrier_mc = _clean(row.get("carrier_mc"))
            if carrier_mc not in existing_carriers and carrier_mc not in file_carriers:
                referential_errors.append(
                    {
                        "row": index,
                        "legacy_id": legacy_id,
                        "field": "carrier_mc",
                        "message": "Carrier does not exist in database or in file",
                    }
                )
                referential_rows.add(index)
            truck_unit = _clean(row.get("truck_unit"))
            if truck_unit not in existing_trucks and truck_unit not in file_trucks:
                referential_errors.append(
                    {
                        "row": index,
                        "legacy_id": legacy_id,
                        "field": "truck_unit",
                        "message": "Truck does not exist in database or in file",
                    }
                )
                referential_rows.add(index)

    errors = list(report["errors"]) + referential_errors
    invalid = report["invalid"] + len(referential_rows)
    valid = report["total"] - invalid
    passing = [
        row
        for index, row in enumerate(rows, start=1)
        if index not in referential_rows and index not in validation_invalid
    ]
    would_create = {record_type: 0 for record_type in RECORD_TYPES}
    would_skip = {record_type: 0 for record_type in RECORD_TYPES}
    for row in passing:
        record_type = _clean(row.get("record_type"))
        if record_type not in RECORD_TYPES:
            continue
        if record_type == "carrier" and _clean(row.get("mc_number")) in existing_carriers:
            would_skip[record_type] += 1
        elif record_type == "truck" and _clean(row.get("unit_number")) in existing_trucks:
            would_skip[record_type] += 1
        elif record_type == "load" and _clean(row.get("reference")) in existing_loads:
            would_skip[record_type] += 1
        elif record_type == "driver" and _clean(row.get("phone")) in existing_phones:
            would_skip[record_type] += 1
        else:
            would_create[record_type] += 1

    return {
        "total": report["total"],
        "valid": valid,
        "invalid": invalid,
        "errors": errors,
        "would_create": would_create,
        "would_skip": would_skip,
        "referential_errors": referential_errors,
    }


def run_migration(db: Session, rows, user_id=None, ip=None, runs_dir=None):
    """Run a migration, after validation and a snapshot.

    Raises ValueError with the error count when any row is
    invalid, and writes nothing in that case. Inserts in
    dependency order, carriers first, then trucks, then
    drivers, then loads, skipping records whose unique key
    already exists. Writes an audit row with action
    migration.run. Returns the run report.
    """
    check = dry_run(db, rows)
    if check["invalid"] > 0:
        raise ValueError(
            "Migration validation failed with "
            + str(len(check["errors"]))
            + " errors"
        )
    directory = _runs_dir(runs_dir)
    run_id = _next_run_id(directory)
    snapshot = {
        "run_id": run_id,
        "tables": _snapshot_tables(db),
        "created": {record_type: [] for record_type in RECORD_TYPES},
        "rolled_back": False,
    }
    _write_json(_snapshot_path(directory, run_id), snapshot)

    valid_rows = _valid_rows(rows, validate_rows(rows))
    created = {record_type: 0 for record_type in RECORD_TYPES}
    skipped = {record_type: 0 for record_type in RECORD_TYPES}
    created_ids = {record_type: [] for record_type in RECORD_TYPES}

    carriers = [row for row in valid_rows if _clean(row.get("record_type")) == "carrier"]
    for row in carriers:
        mc_number = _clean(row.get("mc_number"))
        if db.query(Carrier).filter_by(mc_number=mc_number).first() is not None:
            skipped["carrier"] += 1
            continue
        carrier = Carrier(
            name=_clean(row.get("name")),
            mc_number=mc_number,
            lanes=_clean(row.get("lanes")),
            capacity_trucks=int(_clean(row.get("capacity_trucks"))),
            rate_per_mile=float(_clean(row.get("rate_per_mile"))),
            compliance_status=_clean(row.get("compliance_status")),
        )
        db.add(carrier)
        db.flush()
        created["carrier"] += 1
        created_ids["carrier"].append(carrier.id)

    trucks = [row for row in valid_rows if _clean(row.get("record_type")) == "truck"]
    for row in trucks:
        unit_number = _clean(row.get("unit_number"))
        if db.query(Truck).filter_by(unit_number=unit_number).first() is not None:
            skipped["truck"] += 1
            continue
        carrier = (
            db.query(Carrier)
            .filter_by(mc_number=_clean(row.get("carrier_mc")))
            .first()
        )
        hub = (
            db.query(Hub).filter_by(code=_clean(row.get("hub_code"))).first()
        )
        truck = Truck(
            unit_number=unit_number,
            carrier_id=carrier.id,
            hub_id=hub.id if hub is not None else None,
            status=_clean(row.get("status")) or "available",
        )
        db.add(truck)
        db.flush()
        created["truck"] += 1
        created_ids["truck"].append(truck.id)

    drivers = [row for row in valid_rows if _clean(row.get("record_type")) == "driver"]
    for row in drivers:
        phone = _clean(row.get("phone"))
        if db.query(Driver).filter_by(phone=phone).first() is not None:
            skipped["driver"] += 1
            continue
        carrier = (
            db.query(Carrier)
            .filter_by(mc_number=_clean(row.get("carrier_mc")))
            .first()
        )
        truck = (
            db.query(Truck)
            .filter_by(unit_number=_clean(row.get("truck_unit")))
            .first()
        )
        driver = Driver(
            name=_clean(row.get("name")),
            phone=phone,
            carrier_id=carrier.id,
            truck_id=truck.id if truck is not None else None,
            status=_clean(row.get("status")) or "available",
        )
        db.add(driver)
        db.flush()
        created["driver"] += 1
        created_ids["driver"].append(driver.id)

    loads = [row for row in valid_rows if _clean(row.get("record_type")) == "load"]
    for row in loads:
        reference = _clean(row.get("reference"))
        if db.query(Load).filter_by(reference=reference).first() is not None:
            skipped["load"] += 1
            continue
        load = Load(
            reference=reference,
            origin=_clean(row.get("origin")),
            destination=_clean(row.get("destination")),
            lane=_clean(row.get("lane")),
            weight_lbs=int(_clean(row.get("weight_lbs"))),
            rate_usd=float(_clean(row.get("rate_usd"))),
            status=_clean(row.get("status")) or "posted",
        )
        db.add(load)
        db.flush()
        created["load"] += 1
        created_ids["load"].append(load.id)

    db.commit()
    snapshot["created"] = created_ids
    _write_json(_snapshot_path(directory, run_id), snapshot)
    report = {
        "run_id": run_id,
        "total": len(rows),
        "valid": check["valid"],
        "invalid": 0,
        "created": created,
        "skipped": skipped,
        "created_ids": created_ids,
        "errors": [],
        "rolled_back": False,
    }
    _write_json(_report_path(directory, run_id), report)
    log_action(
        db,
        user_id,
        "migration.run",
        "migration",
        None,
        ip,
        {"run_id": run_id, "created": created, "skipped": skipped},
    )
    return report


def rollback_run(db: Session, run_id, user_id=None, ip=None, runs_dir=None):
    """Roll back a migration run by deleting its created rows.

    Reads the snapshot for the run id. Raises LookupError when
    the run does not exist and ValueError when it was already
    rolled back. Writes an audit row with action
    migration.rollback. Returns the rollback report.
    """
    if not RUN_ID_RE.match(run_id or ""):
        raise LookupError("Migration run not found")
    directory = _runs_dir(runs_dir)
    report_file = _report_path(directory, run_id)
    snapshot_file = _snapshot_path(directory, run_id)
    if not os.path.isfile(report_file):
        raise LookupError("Migration run not found")
    report = _read_json(report_file)
    if report.get("rolled_back"):
        raise ValueError("Migration run already rolled back")
    if not os.path.isfile(snapshot_file):
        raise LookupError("Migration run not found")
    snapshot = _read_json(snapshot_file)
    created_ids = snapshot.get("created", {})
    deleted = {record_type: 0 for record_type in RECORD_TYPES}
    for record_type in ("load", "driver", "truck", "carrier"):
        model = MODEL_BY_TYPE[record_type]
        for row_id in created_ids.get(record_type, []):
            row = db.query(model).filter_by(id=row_id).first()
            if row is not None:
                db.delete(row)
                deleted[record_type] += 1
    db.commit()
    report["rolled_back"] = True
    _write_json(report_file, report)
    snapshot["rolled_back"] = True
    _write_json(snapshot_file, snapshot)
    log_action(
        db,
        user_id,
        "migration.rollback",
        "migration",
        None,
        ip,
        {"run_id": run_id, "deleted": deleted},
    )
    return {
        "run_id": run_id,
        "deleted": deleted,
        "total_deleted": sum(deleted.values()),
        "rolled_back": True,
    }


def list_runs(runs_dir=None):
    """Return past run reports, newest first."""
    directory = _runs_dir(runs_dir)
    reports = []
    if not os.path.isdir(directory):
        return reports
    for name in os.listdir(directory):
        if name.endswith(".snapshot.json") or not name.endswith(".json"):
            continue
        try:
            report = _read_json(os.path.join(directory, name))
        except (ValueError, OSError):
            continue
        if not isinstance(report, dict) or "run_id" not in report:
            continue
        reports.append(report)
    reports.sort(key=lambda item: item.get("run_id", ""), reverse=True)
    return reports
